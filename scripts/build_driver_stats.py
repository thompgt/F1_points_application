#!/usr/bin/env python3
"""Build or refresh the Drivers-section stats cache in the app database.

The app does this by itself on the first Drivers request after a restart, but
the first build covers every season under every points system, so running it
ahead of time (after ``scripts/import_jolpica.py``, or in a deploy step) keeps
that first request fast. Only seasons whose data or rules changed since the
last build are recomputed; a second run in a row does nothing.

Usage::

    python scripts/build_driver_stats.py
"""

from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)  # load_data reads the seed CSVs relative to the repo root


def main() -> int:
    import db
    import driver_stats_store
    from f1_data import load_data

    started = time.perf_counter()
    recomputed = driver_stats_store.ensure_fresh(load_data())
    elapsed = time.perf_counter() - started

    print(f"Driver stats in {db.engine.url.render_as_string(hide_password=True)}:")
    if not recomputed:
        print("  up to date, nothing recomputed")
    for block, years in recomputed.items():
        span = f"{years[0]}-{years[-1]}" if len(years) > 1 else (str(years[0]) if years else "-")
        print(f"  {block:<14} {len(years):>3} season(s)  {span}")
    print(f"done in {elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
