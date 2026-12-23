"""Build the lake and the DuckDB warehouse.

    python -m lake.build                     # ingest changed CSVs, transform, load data/warehouse.duckdb
    python -m lake.build --rollback <id>     # make an earlier data version current again
    python -m lake.build --list              # the data versions on disk
    python -m lake.build --publish-bigquery --project <id>   # then load it into BigQuery (lake/bigquery.py)

Steps:

1. raw      land each changed CSV in data/lake/raw/ (lake/raw.py)
2. version  hash the source batches and the lake code (lake/versioning.py)
3. staging  typed, de-duplicated tables -> data/lake/staging/v=<version>/ (lake/staging.py)
   marts    the lake/sql/marts/*.sql models -> data/lake/marts/v=<version>/
   (skipped when that version was already built: same inputs, same code)
4. load     assemble data/warehouse.duckdb with schemas raw (views over every
            batch), staging and marts (tables of the current version) and
            meta.data_version, written to a temp file and swapped in.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import duckdb

import lake
import safe_io
from lake import lineage, raw, staging, versioning
from lake.raw import _sql_path
from lake.schema import BY_NAME, TABLES

MARTS_SQL_DIR = Path(__file__).resolve().parent / "sql" / "marts"
DONE_MARKER = "_SUCCESS"

# Columns of an optional table the marts read, so they still build without its CSV.
EMPTY_FALLBACKS = {
    "qualifying": "raceId INTEGER, driverId INTEGER, constructorId INTEGER, position INTEGER, "
                  "q1 VARCHAR, q2 VARCHAR, q3 VARCHAR",
}


@dataclass(frozen=True)
class Paths:
    source_dir: Path
    lake_dir: Path
    warehouse: Path

    @classmethod
    def default(cls) -> "Paths":
        from config import DATA_DIR
        return cls(DATA_DIR, lake.LAKE_DIR, lake.WAREHOUSE_PATH)

    @property
    def raw(self) -> Path:
        return self.lake_dir / "raw"

    @property
    def versions(self) -> Path:
        return self.lake_dir / "versions.json"

    def staging(self, version: str) -> Path:
        return self.lake_dir / "staging" / f"v={version}"

    def marts(self, version: str) -> Path:
        return self.lake_dir / "marts" / f"v={version}"

    @property
    def lineage(self) -> Path:
        return self.lake_dir / "lineage"


def mart_files() -> list[tuple[str, Path]]:
    """(mart name, sql file) in build order; ``01_race_results.sql`` -> ``race_results``."""
    return [(p.stem.split("_", 1)[1], p) for p in sorted(MARTS_SQL_DIR.glob("*.sql"))]


def _sources(raw_dir: Path) -> dict[str, dict]:
    out = {}
    for table in TABLES:
        latest = raw.latest_batch(raw_dir, table.name)
        if latest:
            out[table.name] = {"sha256": latest["source_sha256"], "batch": latest["batch"], "rows": latest["rows"]}
    return out


def transform(paths: Paths, version: str) -> dict[str, int]:
    """Build staging and marts for ``version`` as Parquet. Returns mart row counts."""
    con = duckdb.connect()
    try:
        staging_counts = staging.build(con, paths.raw, paths.staging(version))
        for name, columns in EMPTY_FALLBACKS.items():
            con.execute(f"CREATE TABLE IF NOT EXISTS staging.{name} ({columns})")
        con.execute("CREATE SCHEMA marts")
        out_dir = paths.marts(version)
        out_dir.mkdir(parents=True, exist_ok=True)
        counts = {}
        for name, sql_file in mart_files():
            con.execute(f"CREATE TABLE marts.{name} AS {sql_file.read_text()}")
            con.execute(f"COPY marts.{name} TO '{_sql_path(out_dir / f'{name}.parquet')}' (FORMAT parquet)")
            counts[name] = con.execute(f"SELECT count(*) FROM marts.{name}").fetchone()[0]
    finally:
        con.close()
    (paths.marts(version) / DONE_MARKER).write_text(json.dumps(counts))
    (paths.staging(version) / DONE_MARKER).write_text(json.dumps(staging_counts))
    return counts


def _staging_counts(paths: Paths, version: str) -> dict[str, int]:
    """Row counts staging recorded for ``version`` (empty for builds made before lineage)."""
    try:
        return json.loads((paths.staging(version) / DONE_MARKER).read_text() or "{}")
    except (OSError, ValueError):
        return {}


def is_built(paths: Paths, version: str) -> bool:
    return (paths.marts(version) / DONE_MARKER).is_file() and (paths.staging(version) / DONE_MARKER).is_file()


def assemble(paths: Paths, version: str) -> None:
    """Write the warehouse for ``version`` to a temp file, then swap it in."""
    tmp = paths.warehouse.with_name(paths.warehouse.name + ".tmp")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    try:
        for schema in ("raw", "staging", "marts", "meta"):
            con.execute(f"CREATE SCHEMA {schema}")
        for table in TABLES:
            if raw.batches(paths.raw, table.name):
                glob = _sql_path(paths.raw / table.name / "batch=*" / f"{table.name}.parquet")
                con.execute(f"CREATE VIEW raw.{table.name} AS SELECT * FROM "
                            f"read_parquet('{glob}', hive_partitioning = true, union_by_name = true)")
        for layer, folder in (("staging", paths.staging(version)), ("marts", paths.marts(version))):
            for parquet in sorted(folder.glob("*.parquet")):
                con.execute(f"CREATE TABLE {layer}.{parquet.stem} AS "
                            f"SELECT * FROM read_parquet('{_sql_path(parquet)}', hive_partitioning = false)")
        con.execute("CREATE TABLE meta.data_version AS SELECT ? AS version, now() AS loaded_at", [version])
        graph = lineage.read(paths.lineage, version)
        if graph is not None:
            lineage.load_into(con, graph)
    finally:
        con.close()
    # Retried: on Windows the swap fails while the app has the old file open.
    safe_io.replace(tmp, paths.warehouse)


def build(paths: Optional[Paths] = None, batch: Optional[str] = None, force: bool = False) -> dict:
    paths = paths or Paths.default()
    con = duckdb.connect()
    try:
        report = raw.ingest(con, paths.source_dir, paths.raw, batch)
    finally:
        con.close()
    sources = _sources(paths.raw)
    version = versioning.compute_version(sources)
    rebuilt = force or not is_built(paths, version)
    marts = transform(paths, version) if rebuilt else json.loads((paths.marts(version) / DONE_MARKER).read_text())
    graph = lineage.build_graph(version, report, sources, _staging_counts(paths, version), marts,
                                mart_files(), git_sha=versioning._git_sha())
    lineage.write(paths.lineage, graph)
    assemble(paths, version)
    versioning.record(paths.versions, version, sources, marts)
    for layer in ("staging", "marts"):
        versioning.prune(paths.versions, paths.lake_dir / layer)
    return {"version": version, "rebuilt": rebuilt, "raw": report, "marts": marts,
            "lineage": str(lineage.path_for(paths.lineage, version))}


def rollback(version: str, paths: Optional[Paths] = None) -> None:
    paths = paths or Paths.default()
    if not is_built(paths, version):
        raise SystemExit(f"data version {version} is not on disk (see --list)")
    versioning.set_current(paths.versions, version)
    assemble(paths, version)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rollback", metavar="VERSION")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--force", action="store_true", help="rebuild staging and marts even if the version exists")
    parser.add_argument("--publish-bigquery", action="store_true",
                        help="after building, load the current version into BigQuery (lake/bigquery.py)")
    from lake import bigquery as bq
    bq.add_arguments(parser)
    args = parser.parse_args(argv)
    paths = Paths.default()
    if args.list:
        state = versioning.read(paths.versions)
        for h in state["history"]:
            mark = "*" if h["version"] == state["current"] else " "
            print(f"{mark} {h['version']}  {h['created_at']}  git {h.get('git_sha')}  {h['marts']}")
        return 0
    if args.rollback:
        rollback(args.rollback, paths)
        print(f"data version {args.rollback} is current; {paths.warehouse} reloaded")
        return 0
    result = build(paths, force=args.force)
    for name, r in result["raw"].items():
        print(f"raw      {name:<22} {r['status']}")
    print(f"version  {result['version']} ({'built' if result['rebuilt'] else 'already built, reused'})")
    for name, n in result["marts"].items():
        print(f"mart     {name:<22} {n} rows")
    print(f"warehouse {paths.warehouse}")
    if args.publish_bigquery:
        return bq.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())

__all__ = ["Paths", "build", "rollback", "assemble", "transform", "BY_NAME"]
