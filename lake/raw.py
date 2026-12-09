"""Raw layer: every ingest of a source CSV, kept untouched as Parquet.

Each table gets one batch directory per ingest that changed it:

    raw/<table>/batch=<YYYYmmddTHHMMSSZ>/<table>.parquet
    raw/<table>/batch=<...>/_batch.json     source file, its sha256, row count

Every column stays VARCHAR, ``\\N`` included, so the raw layer is the CSV as it
was received. Three lineage columns are added: ``_ingested_at``,
``_source_file`` and ``_source_row``. A CSV whose sha256 matches the table's
latest batch is skipped, so ingesting twice in a row writes nothing.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import duckdb

from lake.schema import TABLES


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def batch_id(now: Optional[datetime] = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")


def batches(raw_dir: Path, table: str) -> list[Path]:
    """The table's batch directories, oldest first."""
    root = raw_dir / table
    return sorted(p for p in root.glob("batch=*") if (p / "_batch.json").is_file()) if root.is_dir() else []


def latest_batch(raw_dir: Path, table: str) -> Optional[dict]:
    found = batches(raw_dir, table)
    if not found:
        return None
    meta = json.loads((found[-1] / "_batch.json").read_text())
    return {**meta, "dir": found[-1], "parquet": found[-1] / f"{table}.parquet"}


def _sql_path(path: Path) -> str:
    return str(path).replace("\\", "/").replace("'", "''")


def ingest(con: duckdb.DuckDBPyConnection, source_dir: Path, raw_dir: Path,
           batch: Optional[str] = None) -> dict[str, dict]:
    """Land each source CSV in the raw layer. Returns, per table, what happened."""
    batch = batch or batch_id()
    report: dict[str, dict] = {}
    for table in TABLES:
        csv = source_dir / f"{table.name}.csv"
        if not csv.is_file():
            if table.required:
                raise FileNotFoundError(f"required source {csv} is missing")
            report[table.name] = {"status": "absent"}
            continue
        digest = sha256(csv)
        latest = latest_batch(raw_dir, table.name)
        if latest and latest["source_sha256"] == digest:
            report[table.name] = {"status": "unchanged", "batch": latest["batch"], "rows": latest["rows"]}
            continue

        target = raw_dir / table.name / f"batch={batch}"
        target.mkdir(parents=True, exist_ok=True)
        out = target / f"{table.name}.parquet"
        ingested_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        con.execute(f"""
            COPY (
                SELECT *, '{ingested_at}' AS _ingested_at, '{csv.name}' AS _source_file,
                       row_number() OVER () AS _source_row
                FROM read_csv('{_sql_path(csv)}', all_varchar = true, header = true)
            ) TO '{_sql_path(out)}' (FORMAT parquet)
        """)
        rows = con.execute(f"SELECT count(*) FROM read_parquet('{_sql_path(out)}')").fetchone()[0]
        meta = {"batch": batch, "source_file": csv.name, "source_sha256": digest,
                "rows": int(rows), "ingested_at": ingested_at}
        (target / "_batch.json").write_text(json.dumps(meta, indent=2))
        report[table.name] = {"status": "ingested", **meta}
    return report
