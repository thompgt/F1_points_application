"""Lineage graph built alongside the lake (lake/lineage.py)."""

import importlib

import duckdb
import pytest

from lake import lineage
from lake.build import build
from test_lake import paths  # noqa: F401  (fixture)


def test_sql_dependencies_reads_refs_and_ignores_comments():
    sql = "-- staging.ignored\nSELECT * FROM staging.results r JOIN marts.race_results USING (x) JOIN staging.results"
    assert lineage.sql_dependencies(sql) == ["staging:results", "marts:race_results"]


def test_build_writes_a_graph_from_csv_to_app(paths):  # noqa: F811
    result = build(paths, batch="20240101T000000Z")
    graph = lineage.read(paths.lineage, result["version"])
    ids = {n["id"] for n in graph["nodes"]}
    assert {"source:results.csv", "raw:results", "staging:results", "marts:race_results",
            "warehouse:marts.driver_sessions", "app:f1_data.load_driver_sessions"} <= ids

    up = lineage.upstream(graph, "app:f1_data.load_driver_sessions")
    assert "marts:race_results" in up and "staging:qualifying" in up and "source:results.csv" in up

    src = next(n for n in graph["nodes"] if n["id"] == "source:results.csv")
    assert len(src["sha256"]) == 64
    assert next(n for n in graph["nodes"] if n["id"] == "staging:results")["rows"] == 2


def test_graph_is_loaded_into_the_warehouse(paths):  # noqa: F811
    result = build(paths, batch="20240101T000000Z")
    con = duckdb.connect(str(paths.warehouse), read_only=True)
    try:
        edges = con.execute("SELECT src, dst FROM meta.lineage_edges WHERE version = ?",
                            [result["version"]]).fetchall()
    finally:
        con.close()
    assert ("staging:results", "marts:race_results") in edges


def test_add_appends_without_duplicating(paths):  # noqa: F811
    version = build(paths, batch="20240101T000000Z")["version"]
    e = {"from": "warehouse:staging.results", "to": "bigquery:p.d.results", "transform": "publish"}
    lineage.add(paths.lineage, version, [{"id": "bigquery:p.d.results", "rows": 2}], [e])
    graph = lineage.add(paths.lineage, version, [], [e])
    assert sum(1 for x in graph["edges"] if x["to"] == "bigquery:p.d.results") == 1


@pytest.mark.parametrize("consumer", list(lineage.CONSUMERS))
def test_every_registered_consumer_exists(consumer):
    module, func = consumer.removeprefix("app:").rsplit(".", 1)
    assert callable(getattr(importlib.import_module(module), func))
