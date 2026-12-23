"""The data lake: raw -> staging -> marts, persisted as Parquet and loaded into DuckDB.

The medallion layers: raw is bronze, staging is silver, marts is gold.

    data/lake/raw/<table>/batch=<ts>/<table>.parquet   every ingest, untouched (all VARCHAR)
    data/lake/staging/v=<version>/<table>.parquet      typed, NULLs fixed, de-duplicated on the key
    data/lake/marts/v=<version>/<table>.parquet        what the app and the models read
    data/lake/versions.json                            the data versions and which one is current
    data/lake/lineage/<version>.json                   source -> raw -> staging -> marts -> app graph
    data/warehouse.duckdb                              schemas raw, staging, marts over the current version

Build it with ``python -m lake.build``. See lake/build.py.
"""

from pathlib import Path

from config import DATA_DIR

LAKE_DIR: Path = DATA_DIR / "lake"
RAW_DIR = LAKE_DIR / "raw"
STAGING_DIR = LAKE_DIR / "staging"
MARTS_DIR = LAKE_DIR / "marts"
VERSIONS_PATH = LAKE_DIR / "versions.json"
WAREHOUSE_PATH: Path = DATA_DIR / "warehouse.duckdb"
