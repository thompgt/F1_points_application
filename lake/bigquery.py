"""Publish the lake's current data version to BigQuery for analytics.

    python -m lake.bigquery --project my-proj                 # dataset f1_points (+ f1_points_marts)
    python -m lake.bigquery --project my-proj --dry-run       # print what would load
    python -m lake.build --publish-bigquery --project my-proj # build, then publish

The flow is CSV -> Parquet lake -> DuckDB warehouse -> BigQuery. BigQuery gets
exactly the Parquet files the warehouse was assembled from, so the two never
disagree for a given data version:

    <dataset>.<table>          staging tables (what f1_data reads when BIGQUERY_DATASET is set)
    <dataset>_marts.<mart>     the gold marts, for dashboards and ad-hoc SQL
    <dataset>._data_versions   one row per published (version, table), append-only

Each table is loaded with WRITE_TRUNCATE from Parquet (types come from the file,
not a hand-kept schema) and labelled ``data_version=<id>``. A table already at
the current version is skipped, so re-running a publish is free. Every
published table is added to that version's lineage graph.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from lake import lineage, versioning

VERSIONS_TABLE = "_data_versions"


def _layers(paths, version: str, dataset: str) -> list[tuple[str, str, Path]]:
    """(layer, dataset, parquet file) for every table of ``version``."""
    out = []
    for layer, folder, ds in (("staging", paths.staging(version), dataset),
                              ("marts", paths.marts(version), f"{dataset}_marts")):
        for parquet in sorted(folder.glob("*.parquet")):
            out.append((layer, ds, parquet))
    return out


def plan(paths, dataset: str, version: Optional[str] = None) -> dict:
    version = version or versioning.current(paths.versions)
    if not version:
        raise SystemExit("no data version: run python -m lake.build first")
    return {"version": version,
            "tables": [{"layer": layer, "dataset": ds, "table": p.stem, "parquet": str(p)}
                       for layer, ds, p in _layers(paths, version, dataset)]}


def _client(project: Optional[str]):
    from google.cloud import bigquery
    return bigquery.Client(project=project)


def publish(paths=None, project: Optional[str] = None, dataset: str = "f1_points",
            location: str = "EU", client=None, dry_run: bool = False, force: bool = False) -> dict:
    """Load the current version's Parquet into BigQuery. Returns a per-table report."""
    from lake.build import Paths
    paths = paths or Paths.default()
    p = plan(paths, dataset)
    version = p["version"]
    if dry_run:
        return {**p, "dry_run": True}

    from google.cloud import bigquery
    client = client or _client(project)
    project = project or client.project

    for ds in {t["dataset"] for t in p["tables"]}:
        ref = bigquery.Dataset(f"{project}.{ds}")
        ref.location = location
        client.create_dataset(ref, exists_ok=True)

    report, nodes, edges, rows_out = [], [], [], []
    for t in p["tables"]:
        table_id = f"{project}.{t['dataset']}.{t['table']}"
        status = "loaded"
        existing = None
        try:
            existing = client.get_table(table_id)
        except Exception:
            existing = None
        if not force and existing is not None and (existing.labels or {}).get("data_version") == version:
            status, rows = "unchanged", existing.num_rows
        else:
            job_config = bigquery.LoadJobConfig(
                source_format=bigquery.SourceFormat.PARQUET,
                write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
                labels={"data_version": version},
            )
            with open(t["parquet"], "rb") as fh:
                client.load_table_from_file(fh, table_id, job_config=job_config).result()
            table = client.get_table(table_id)
            table.labels = {**(table.labels or {}), "data_version": version, "layer": t["layer"]}
            table.description = (f"{t['layer']}.{t['table']} from the F1 lake, data version {version}. "
                                 f"Lineage: GET /api/lineage?version={version}&node={t['layer']}:{t['table']}")
            client.update_table(table, ["labels", "description"])
            rows = table.num_rows
        report.append({**t, "table_id": table_id, "status": status, "rows": rows})
        node_id = f"bigquery:{table_id}"
        nodes.append({"id": node_id, "rows": rows, "location": location})
        edges.append({"from": f"warehouse:{t['layer']}.{t['table']}", "to": node_id,
                      "transform": "lake.bigquery.publish (Parquet load, WRITE_TRUNCATE)"})
        rows_out.append({"version": version, "layer": t["layer"], "table_id": table_id, "rows": rows,
                         "status": status, "published_at": datetime.now(timezone.utc).isoformat()})

    _record_versions(client, f"{project}.{dataset}.{VERSIONS_TABLE}", rows_out)
    lineage.add(paths.lineage, version, nodes, edges)
    return {"version": version, "tables": report}


def _record_versions(client, table_id: str, rows: list[dict]) -> None:
    from google.cloud import bigquery
    schema = [bigquery.SchemaField(n, t) for n, t in (
        ("version", "STRING"), ("layer", "STRING"), ("table_id", "STRING"), ("rows", "INTEGER"),
        ("status", "STRING"), ("published_at", "TIMESTAMP"))]
    client.create_table(bigquery.Table(table_id, schema=schema), exists_ok=True)
    errors = client.insert_rows_json(table_id, rows)
    if errors:
        raise RuntimeError(f"recording publish in {table_id} failed: {errors}")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--project", default=os.getenv("GCP_PROJECT_ID"))
    parser.add_argument("--dataset", default=os.getenv("BIGQUERY_DATASET", "f1_points"))
    parser.add_argument("--location", default=os.getenv("BIGQUERY_LOCATION", "EU"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force-publish", action="store_true", help="reload tables already at this version")


def run(args) -> int:
    result = publish(project=args.project, dataset=args.dataset, location=args.location,
                     dry_run=args.dry_run, force=args.force_publish)
    print(f"version  {result['version']}{'  (dry run)' if result.get('dry_run') else ''}")
    for t in result["tables"]:
        print(f"{t.get('status', 'would load'):<10} {t['dataset']}.{t['table']}  {t.get('rows', '')}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_arguments(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
