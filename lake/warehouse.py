"""Read side of the lake: what the app uses to query data/warehouse.duckdb."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Optional

import pandas as pd

import lake


def available(path: Optional[Path] = None) -> bool:
    return (path or lake.WAREHOUSE_PATH).is_file()


def data_version(versions_path: Optional[Path] = None) -> Optional[str]:
    """The current data version, or None when the lake has not been built."""
    path = versions_path or lake.VERSIONS_PATH
    try:
        return json.loads(path.read_text()).get("current")
    except (OSError, ValueError):
        return None


def csv_like(df: pd.DataFrame) -> pd.DataFrame:
    """Match the dtypes pandas gives the same table read from the CSV.

    The app was written against ``pd.read_csv``: whole-number columns are int64,
    or float64 when they hold a NULL, and dates are 'YYYY-MM-DD' strings.
    """
    out = df.copy()
    for col in out.columns:
        s = out[col]
        if pd.api.types.is_datetime64_any_dtype(s):
            out[col] = s.dt.strftime("%Y-%m-%d").where(s.notna(), None)
        elif pd.api.types.is_integer_dtype(s):
            out[col] = s.astype("float64") if s.isna().any() else s.astype("int64")
        elif pd.api.types.is_bool_dtype(s) and s.isna().any():
            out[col] = s.astype(object)
    return out


def read_tables(names: Iterable[str], schema: str = "staging", path: Optional[Path] = None) -> list[pd.DataFrame]:
    """Each named table of ``schema``, as CSV-shaped frames. Raises if any is missing."""
    import duckdb
    con = duckdb.connect(str(path or lake.WAREHOUSE_PATH), read_only=True)
    try:
        return [csv_like(con.execute(f'SELECT * FROM {schema}."{name}"').df()) for name in names]
    finally:
        con.close()


def query(sql: str, params: Optional[list] = None, path: Optional[Path] = None) -> pd.DataFrame:
    import duckdb
    con = duckdb.connect(str(path or lake.WAREHOUSE_PATH), read_only=True)
    try:
        return con.execute(sql, params or []).df()
    finally:
        con.close()
