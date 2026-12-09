"""Staging layer: the latest raw batch of each table, typed and de-duplicated.

``\\N`` becomes NULL, columns are cast to the types in lake/schema.py (TRY_CAST,
so a bad value becomes NULL rather than failing the build), and rows are
de-duplicated on the table's key, the last row of the file winning. Column names
and order stay exactly as in the source, so the app can read a staging table
where it used to read the CSV.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from lake.raw import _sql_path, latest_batch
from lake.schema import TABLES, Table

LINEAGE = ("_ingested_at", "_source_file", "_source_row")


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def select_sql(table: Table, columns: list[str], parquet: Path) -> str:
    exprs = []
    for col in columns:
        value = f"NULLIF({_quote(col)}, '\\N')"
        typ = table.types.get(col)
        exprs.append(f"TRY_CAST({value} AS {typ}) AS {_quote(col)}" if typ else f"{value} AS {_quote(col)}")
    key = ", ".join(_quote(k) for k in table.key)
    return (f"SELECT {', '.join(exprs)} FROM read_parquet('{_sql_path(parquet)}', hive_partitioning = false) "
            f"QUALIFY row_number() OVER (PARTITION BY {key} ORDER BY _source_row DESC) = 1 "
            f"ORDER BY {key}")


def build(con: duckdb.DuckDBPyConnection, raw_dir: Path, staging_dir: Path) -> dict[str, int]:
    """Create schema ``staging`` in ``con`` and write each table to staging/<table>.parquet."""
    con.execute("CREATE SCHEMA IF NOT EXISTS staging")
    staging_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for table in TABLES:
        batch = latest_batch(raw_dir, table.name)
        if batch is None:
            con.execute(f"DROP TABLE IF EXISTS staging.{table.name}")
            (staging_dir / f"{table.name}.parquet").unlink(missing_ok=True)
            continue
        columns = [c for c in con.execute(
            f"SELECT * FROM read_parquet('{_sql_path(batch['parquet'])}', hive_partitioning = false) LIMIT 0").df().columns
            if c not in LINEAGE]
        con.execute(f"CREATE OR REPLACE TABLE staging.{table.name} AS "
                    f"{select_sql(table, columns, batch['parquet'])}")
        out = staging_dir / f"{table.name}.parquet"
        con.execute(f"COPY staging.{table.name} TO '{_sql_path(out)}' (FORMAT parquet)")
        counts[table.name] = con.execute(f"SELECT count(*) FROM staging.{table.name}").fetchone()[0]
    return counts
