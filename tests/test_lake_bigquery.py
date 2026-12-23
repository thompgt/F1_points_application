"""Publishing the lake to BigQuery (lake/bigquery.py) against a fake client."""

import pytest

pytest.importorskip("google.cloud.bigquery")

from lake import bigquery as bq, lineage  # noqa: E402
from lake.build import build  # noqa: E402
from test_lake import paths  # noqa: E402,F401  (fixture)


class _Table:
    def __init__(self, table_id, rows):
        self.table_id, self.num_rows, self.labels, self.description = table_id, rows, {}, None


class FakeClient:
    project = "proj"

    def __init__(self):
        self.tables, self.loads, self.inserted = {}, [], []

    def create_dataset(self, ds, exists_ok=False):
        pass

    def get_table(self, table_id):
        if table_id not in self.tables:
            raise KeyError(table_id)
        return self.tables[table_id]

    def load_table_from_file(self, fh, table_id, job_config=None):
        import pyarrow.parquet as pq
        rows = pq.read_table(fh).num_rows
        self.loads.append((table_id, job_config.source_format))
        self.tables[table_id] = _Table(table_id, rows)

        class _Job:
            def result(self_inner):
                return None
        return _Job()

    def update_table(self, table, fields):
        self.tables[table.table_id] = table

    def create_table(self, table, exists_ok=False):
        pass

    def insert_rows_json(self, table_id, rows):
        self.inserted += rows
        return []


def test_publish_loads_staging_and_marts_and_records_lineage(paths):  # noqa: F811
    version = build(paths, batch="20240101T000000Z")["version"]
    client = FakeClient()
    result = bq.publish(paths, dataset="f1", client=client)

    ids = {t["table_id"] for t in result["tables"]}
    assert "proj.f1.results" in ids and "proj.f1_marts.race_results" in ids
    assert client.tables["proj.f1.results"].num_rows == 2
    assert client.tables["proj.f1.results"].labels["data_version"] == version
    assert all(fmt == "PARQUET" for _, fmt in client.loads)
    assert {r["version"] for r in client.inserted} == {version}

    graph = lineage.read(paths.lineage, version)
    up = lineage.upstream(graph, "bigquery:proj.f1_marts.race_results")
    assert "marts:race_results" in up and "source:results.csv" in up


def test_republishing_the_same_version_loads_nothing(paths):  # noqa: F811
    build(paths, batch="20240101T000000Z")
    client = FakeClient()
    bq.publish(paths, dataset="f1", client=client)
    first = len(client.loads)
    again = bq.publish(paths, dataset="f1", client=client)
    assert len(client.loads) == first
    assert {t["status"] for t in again["tables"]} == {"unchanged"}


def test_dry_run_needs_no_client(paths):  # noqa: F811
    build(paths, batch="20240101T000000Z")
    result = bq.publish(paths, dataset="f1", dry_run=True)
    assert result["dry_run"] and any(t["table"] == "driver_sessions" for t in result["tables"])
