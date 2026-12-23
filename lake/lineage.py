"""Data lineage: which inputs, code and transforms produced each table.

Every build writes one lineage graph per data version:

    data/lake/lineage/<version>.json

and loads it into the warehouse as ``meta.lineage_nodes`` / ``meta.lineage_edges``.

Nodes are namespaced ids, read left to right along the flow:

    source:results.csv          the CSV as received (sha256, path)
    raw:results                 the raw batch it landed in (batch id, row count)
    staging:results             typed, de-duplicated table (rows)
    marts:race_results          a SQL model (rows, sql file, sql sha256)
    warehouse:marts.race_results  the table in data/warehouse.duckdb
    bigquery:proj.ds.results    a published BigQuery table (lake/bigquery.py)
    app:f1_data.load_data       code in the app that reads the table

Mart dependencies are read from the model SQL itself (``staging.x`` /
``marts.y`` references), so adding a model or a join updates the graph with no
hand-maintained list. Edges carry the transform that produced them. The shape
is deliberately close to OpenLineage's dataset/job split so the file can be
forwarded to Marquez or Dataplex later without reshaping.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

import safe_io

_REF = re.compile(r"\b(staging|marts)\.\"?([A-Za-z_][A-Za-z0-9_]*)\"?", re.IGNORECASE)
_COMMENT = re.compile(r"--[^\n]*")

# Code that reads warehouse tables. Kept next to the lineage builder so a new
# consumer is one line here; tests/test_lineage.py checks each one exists.
CONSUMERS: dict[str, tuple[str, ...]] = {
    "app:f1_data.load_data": ("staging:results", "staging:races", "staging:drivers",
                              "staging:seasons", "staging:constructors", "staging:driver_standings"),
    "app:f1_data.load_constructor_standings": ("staging:constructor_standings",),
    "app:f1_data.load_qualifying": ("staging:qualifying",),
    "app:f1_data.load_driver_sessions": ("marts:driver_sessions",),
}


def sql_dependencies(sql: str) -> list[str]:
    """``staging:x`` / ``marts:y`` node ids a model's SQL reads, in first-seen order."""
    seen: list[str] = []
    for layer, name in _REF.findall(_COMMENT.sub("", sql)):
        node = f"{layer.lower()}:{name}"
        if node not in seen:
            seen.append(node)
    return seen


def _sha(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode()).hexdigest()


def build_graph(
    version: str,
    raw_report: dict[str, dict],
    sources: dict[str, dict],
    staging_counts: dict[str, int],
    mart_counts: dict[str, int],
    mart_sql: Iterable[tuple[str, Path]],
    git_sha: Optional[str] = None,
) -> dict:
    """The lineage graph of one build. Pure: takes what the build already knows."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    def node(nid: str, **attrs):
        nodes.setdefault(nid, {"id": nid, "layer": nid.split(":", 1)[0]}).update(
            {k: v for k, v in attrs.items() if v is not None})

    def edge(src: str, dst: str, transform: str):
        edges.append({"from": src, "to": dst, "transform": transform})

    for table, meta in sorted(sources.items()):
        report = raw_report.get(table, {})
        src = f"source:{table}.csv"
        node(src, sha256=meta.get("sha256"), path=report.get("source_file"))
        node(f"raw:{table}", batch=meta.get("batch"), rows=meta.get("rows"))
        edge(src, f"raw:{table}", "lake.raw.ingest (VARCHAR copy + _ingested_at/_source_file/_source_row)")
        if table in staging_counts:
            node(f"staging:{table}", rows=staging_counts[table])
            edge(f"raw:{table}", f"staging:{table}",
                 "lake.staging (NULLIF \\N, TRY_CAST to lake/schema.py types, dedupe on key)")

    for name, sql_file in mart_sql:
        sql = Path(sql_file).read_text()
        mart = f"marts:{name}"
        node(mart, rows=mart_counts.get(name), sql_file=f"lake/sql/marts/{Path(sql_file).name}", sql_sha256=_sha(sql))
        for dep in sql_dependencies(sql):
            node(dep)
            edge(dep, mart, f"sql:{Path(sql_file).name}")

    for nid in [n for n in nodes if n.split(":", 1)[0] in ("staging", "marts")]:
        layer, name = nid.split(":", 1)
        wh = f"warehouse:{layer}.{name}"
        node(wh)
        edge(nid, wh, "lake.build.assemble")

    for consumer, inputs in CONSUMERS.items():
        present = [i for i in inputs if i in nodes]
        if present:
            node(consumer)
            for i in present:
                edge(f"warehouse:{i.replace(':', '.', 1)}", consumer, "read")

    return {
        "version": version,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_sha": git_sha,
        "nodes": sorted(nodes.values(), key=lambda n: n["id"]),
        "edges": edges,
    }


def path_for(lineage_dir: Path, version: str) -> Path:
    return lineage_dir / f"{version}.json"


def write(lineage_dir: Path, graph: dict) -> Path:
    lineage_dir.mkdir(parents=True, exist_ok=True)
    out = path_for(lineage_dir, graph["version"])
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(graph, indent=2))
    safe_io.replace(tmp, out)
    return out


def read(lineage_dir: Path, version: str) -> Optional[dict]:
    try:
        return json.loads(path_for(lineage_dir, version).read_text())
    except (OSError, ValueError):
        return None


def add(lineage_dir: Path, version: str, nodes: list[dict], edges: list[dict]) -> Optional[dict]:
    """Append nodes and edges (e.g. a BigQuery publish) to a version's graph."""
    graph = read(lineage_dir, version)
    if graph is None:
        return None
    by_id = {n["id"]: n for n in graph["nodes"]}
    for n in nodes:
        by_id.setdefault(n["id"], {"id": n["id"], "layer": n["id"].split(":", 1)[0]}).update(n)
    existing = {(e["from"], e["to"]) for e in graph["edges"]}
    graph["edges"] += [e for e in edges if (e["from"], e["to"]) not in existing]
    graph["nodes"] = sorted(by_id.values(), key=lambda n: n["id"])
    write(lineage_dir, graph)
    return graph


def upstream(graph: dict, node_id: str) -> list[str]:
    """Every node ``node_id`` was derived from, nearest first."""
    parents: dict[str, list[str]] = {}
    for e in graph["edges"]:
        parents.setdefault(e["to"], []).append(e["from"])
    out, frontier = [], [node_id]
    while frontier:
        nxt = []
        for n in frontier:
            for p in parents.get(n, []):
                if p not in out:
                    out.append(p)
                    nxt.append(p)
        frontier = nxt
    return out


def load_into(con, graph: dict) -> None:
    """Write the graph into ``meta.lineage_nodes`` / ``meta.lineage_edges`` of a DuckDB connection."""
    con.execute("CREATE SCHEMA IF NOT EXISTS meta")
    con.execute("CREATE OR REPLACE TABLE meta.lineage_nodes (version VARCHAR, id VARCHAR, layer VARCHAR, attrs JSON)")
    con.execute("CREATE OR REPLACE TABLE meta.lineage_edges (version VARCHAR, src VARCHAR, dst VARCHAR, transform VARCHAR)")
    v = graph["version"]
    if graph["nodes"]:
        con.executemany("INSERT INTO meta.lineage_nodes VALUES (?, ?, ?, ?)",
                        [[v, n["id"], n["layer"], json.dumps({k: x for k, x in n.items() if k not in ("id", "layer")})]
                         for n in graph["nodes"]])
    if graph["edges"]:
        con.executemany("INSERT INTO meta.lineage_edges VALUES (?, ?, ?, ?)",
                        [[v, e["from"], e["to"], e["transform"]] for e in graph["edges"]])
