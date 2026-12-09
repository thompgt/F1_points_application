"""Model manifest, promotion gate and reload-on-change loading.

Every trained artifact (the two models and the RAG index) gets an entry in
``data/models/manifest.json``: when it was trained, from which data (a
fingerprint of its input files), with which code (git SHA) and library
versions, and its holdout metric next to its baseline.

A retrained model replaces the live one only if it passes :func:`gate`:

* it beats its own naive baseline on the holdout, and
* its holdout error is no more than ``TOLERANCE`` worse than the live model's.

The holdout moves as seasons are added, so the two errors are not measured on
the same rows; the tolerance absorbs that. A model that fails is kept next to
the live one as ``<name>.candidate.joblib`` with its metrics, for a look.

The app loads artifacts through :class:`Artifact`, which reloads a file when
its modification time changes, so a refresh is served without a restart.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

import safe_io
from config import DATA_DIR, ROOT

MODEL_DIR = DATA_DIR / "models"
MANIFEST_PATH = MODEL_DIR / "manifest.json"
TOLERANCE = 0.05


# --- fingerprints -----------------------------------------------------------

def fingerprint(paths: Iterable[Path]) -> str:
    """SHA-256 over the names and contents of the files that exist in ``paths``."""
    digest = hashlib.sha256()
    for path in sorted(Path(p) for p in paths):
        if not path.is_file():
            continue
        digest.update(path.name.encode())
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    return digest.hexdigest()[:16]


def _git_sha() -> Optional[str]:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None
    except Exception:
        return None


def pinned_sklearn(requirements: Path = ROOT / "requirements.txt") -> Optional[str]:
    """The scikit-learn version pinned in requirements.txt, if any."""
    if not requirements.is_file():
        return None
    for line in requirements.read_text(encoding="utf-8").splitlines():
        if line.lower().startswith("scikit-learn=="):
            return line.split("==", 1)[1].split()[0]
    return None


def _data_version() -> Optional[str]:
    """The lake's current data version (lake/versioning.py), None before the first lake build."""
    from lake import warehouse
    return warehouse.data_version()


def _versions() -> dict:
    import sklearn
    return {"python": platform.python_version(), "sklearn": sklearn.__version__}


# --- manifest ---------------------------------------------------------------

def read_manifest(path: Path = MANIFEST_PATH) -> dict:
    return json.loads(path.read_text()) if path.is_file() else {}


def write_entry(name: str, entry: dict, path: Path = MANIFEST_PATH) -> None:
    manifest = read_manifest(path)
    manifest[name] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True))
    safe_io.replace(tmp, path)


def make_entry(data_fingerprint: str, metrics: Optional[dict] = None,
               metric: Optional[str] = None, baseline: Optional[str] = None) -> dict:
    entry = {
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_sha": _git_sha(),
        "data_fingerprint": data_fingerprint,
        "data_version": _data_version(),
        **_versions(),
    }
    if metrics and metric:
        entry.update(metric=metric, value=metrics.get(metric),
                     baseline=baseline, baseline_value=metrics.get(baseline) if baseline else None)
    return entry


def is_current(name: str, data_fingerprint: str, path: Path = MANIFEST_PATH) -> bool:
    """True if ``name`` was last trained on exactly this data."""
    return read_manifest(path).get(name, {}).get("data_fingerprint") == data_fingerprint


# --- promotion gate ---------------------------------------------------------

def gate(new: dict, live: Optional[dict], metric: str, baseline: str,
         tolerance: float = TOLERANCE) -> tuple[bool, str]:
    """Whether metrics ``new`` may replace the live model's (lower is better)."""
    value, base = new.get(metric), new.get(baseline)
    if value is None or base is None:
        return False, f"metrics lack {metric} or {baseline}"
    if value >= base:
        return False, f"{metric} {value} does not beat the {baseline} {base}"
    old = (live or {}).get(metric)
    if old is not None and value > old * (1 + tolerance):
        return False, f"{metric} {value} is more than {tolerance:.0%} worse than the live {old}"
    return True, f"{metric} {value} (baseline {base}, live {old})"


# --- reload-on-change loading -----------------------------------------------

class Artifact:
    """A file loaded once and reloaded whenever its modification time changes."""

    def __init__(self, path: Callable[[], Path], loader: Callable[[Path], object]):
        self._path, self._loader = path, loader
        self._value, self._stamp = None, None
        self._lock = threading.Lock()

    @property
    def version(self) -> Optional[int]:
        """The loaded file's mtime: changes whenever a new artifact is loaded."""
        return self._stamp

    def get(self):
        path = Path(self._path())
        try:
            stamp = path.stat().st_mtime_ns
        except FileNotFoundError:
            return None
        if stamp != self._stamp:
            with self._lock:
                if stamp != self._stamp:
                    self._value, self._stamp = self._loader(path), stamp
        return self._value

    def clear(self) -> None:
        self._value, self._stamp = None, None
