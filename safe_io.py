"""Crash-safe file writes: write a temp file beside the target, flush it to disk, then swap it in.

``os.replace`` is atomic on one filesystem, so a reader sees either the old file
or the new one, never half of each, and a crash mid-write leaves the old file
intact. On Windows the swap fails with PermissionError while another process
has the target open (the app reading a model, DuckDB holding the warehouse), so
it is retried briefly before giving up.

    with atomic_path(path) as tmp:     # anything that writes to a path
        df.to_parquet(tmp)
    write_text(path, text)             # the common cases
    write_json(path, obj)
    dump_joblib(obj, path)
    to_csv(df, path, index=False)
    copy_file(src, path)
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional, Union

PathLike = Union[str, os.PathLike]

REPLACE_ATTEMPTS = 20
REPLACE_DELAY_S = 0.25


def _fsync(path: Path) -> None:
    with open(path, "rb+") as fh:
        os.fsync(fh.fileno())


def replace(tmp: PathLike, target: PathLike, attempts: int = REPLACE_ATTEMPTS,
            delay: float = REPLACE_DELAY_S) -> None:
    """``os.replace`` that waits out a reader briefly holding ``target`` open (Windows)."""
    for attempt in range(attempts):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)


@contextmanager
def atomic_path(target: PathLike) -> Iterator[Path]:
    """Yield a temp path beside ``target``; on success it replaces ``target``, on error it is removed."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    os.close(fd)
    tmp = Path(name)
    try:
        yield tmp
        _fsync(tmp)
        replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_text(target: PathLike, text: str, encoding: str = "utf-8", newline: Optional[str] = None) -> None:
    with atomic_path(target) as tmp:
        with open(tmp, "w", encoding=encoding, newline=newline) as fh:
            fh.write(text)


def write_json(target: PathLike, obj, indent: int = 2, sort_keys: bool = False) -> None:
    write_text(target, json.dumps(obj, indent=indent, sort_keys=sort_keys))


def dump_joblib(obj, target: PathLike) -> None:
    import joblib
    with atomic_path(target) as tmp:
        joblib.dump(obj, tmp)


def to_csv(df, target: PathLike, **kwargs) -> None:
    with atomic_path(target) as tmp:
        df.to_csv(tmp, **kwargs)


def copy_file(src: PathLike, target: PathLike) -> None:
    with atomic_path(target) as tmp:
        shutil.copy2(src, tmp)
