"""Data versions: one id per distinct (source data, transformation code) pair.

The version is a hash of the sha256 of every source table's latest raw batch
plus the lake's own code (lake/*.py and the marts SQL). The same inputs built
by the same code always get the same id, and changing either gives a new one,
so the id can key caches and be recorded next to every trained model.

versions.json keeps the current version and the history:

    {"current": "<12 hex chars>",
     "history": [{"version": ..., "created_at": ..., "git_sha": ...,
                  "sources": {"results": {"sha256": ..., "batch": ..., "rows": ...}, ...},
                  "marts": {"race_results": 27744, ...}}]}

Marts are written once per version under marts/v=<version>/, so a previous
version can be made current again with ``python -m lake.build --rollback <id>``.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import safe_io

LAKE_CODE_DIR = Path(__file__).resolve().parent
KEEP_VERSIONS = 5


def code_hash() -> str:
    h = hashlib.sha256()
    for path in sorted(LAKE_CODE_DIR.rglob("*")):
        if path.suffix in (".py", ".sql") and "__pycache__" not in path.parts:
            h.update(path.relative_to(LAKE_CODE_DIR).as_posix().encode())
            h.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def compute_version(sources: dict[str, dict], code: Optional[str] = None) -> str:
    payload = {"sources": {name: meta["sha256"] for name, meta in sorted(sources.items())},
               "code": code or code_hash()}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:12]


def read(path: Path) -> dict:
    return json.loads(path.read_text()) if path.is_file() else {"current": None, "history": []}


def current(path: Path) -> Optional[str]:
    return read(path).get("current")


def _git_sha() -> Optional[str]:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              cwd=LAKE_CODE_DIR, timeout=5).stdout.strip() or None
    except Exception:
        return None


def record(path: Path, version: str, sources: dict[str, dict], marts: dict[str, int]) -> dict:
    """Make ``version`` current, adding it to the history if it is new."""
    state = read(path)
    if not any(h["version"] == version for h in state["history"]):
        state["history"].append({
            "version": version,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "git_sha": _git_sha(),
            "sources": sources,
            "marts": marts,
        })
    state["current"] = version
    _write(path, state)
    return state


def set_current(path: Path, version: str) -> None:
    state = read(path)
    if not any(h["version"] == version for h in state["history"]):
        raise KeyError(f"unknown data version {version}")
    state["current"] = version
    _write(path, state)


def prune(path: Path, marts_dir: Path, keep: int = KEEP_VERSIONS) -> list[str]:
    """Delete the marts of all but the newest ``keep`` versions (never the current one)."""
    import shutil
    state = read(path)
    keep_ids = {h["version"] for h in state["history"][-keep:]} | {state["current"]}
    removed = []
    for d in marts_dir.glob("v=*"):
        vid = d.name[2:]
        if vid not in keep_ids:
            shutil.rmtree(d)
            removed.append(vid)
    state["history"] = [h for h in state["history"] if h["version"] in keep_ids]
    _write(path, state)
    return removed


def _write(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    safe_io.replace(tmp, path)
