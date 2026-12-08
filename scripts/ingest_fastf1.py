"""Fetch lap-by-lap tyre data into data/tyre.db.

    python scripts/ingest_fastf1.py --years 2023 2024                  # free: Ergast laps + Jolpica pit stops
    python scripts/ingest_fastf1.py --years 2024 --source fastf1       # compounds; needs F1_USERNAME/F1_PASSWORD
    python scripts/ingest_fastf1.py --years 2024 --rounds 1 2 3
    python scripts/ingest_fastf1.py --years 2024 --force     # re-fetch stored races

Each race takes a few seconds the first time; FastF1's own HTTP cache lives in
data/fastf1_cache so a re-run is quick. Races already in tyre.db are skipped.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import DATA_DIR  # noqa: E402
from ml import tyre_store  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--years", type=int, nargs="+", required=True)
    parser.add_argument("--rounds", type=int, nargs="*", help="default: every round already raced")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--source", choices=["ergast", "fastf1"], default="ergast")
    args = parser.parse_args(argv)

    races = pd.read_csv(DATA_DIR / "races.csv", na_values=["\\N"])
    results = pd.read_csv(DATA_DIR / "results.csv", na_values=["\\N"])
    drivers = pd.read_csv(DATA_DIR / "drivers.csv", na_values=["\\N"])
    lap_times = pd.read_csv(DATA_DIR / "lap_times.csv") if args.source == "ergast" else None
    first = tyre_store.FIRST_SEASON if args.source == "fastf1" else tyre_store.FIRST_PITSTOP_SEASON
    today = date.today().isoformat()

    failures = 0
    for year in args.years:
        if year < first:
            print(f"skip {year}: {args.source} tyre data starts in {first}")
            continue
        season = races[(races["year"] == year) & (races["date"] < today)]
        rounds = args.rounds or sorted(season["round"].astype(int))
        for rnd in rounds:
            try:
                if args.source == "fastf1":
                    n = tyre_store.ingest_race(year, rnd, races, results, drivers, force=args.force)
                else:
                    n = tyre_store.ingest_race_ergast(year, rnd, races, drivers, lap_times, force=args.force)
                print(f"{year} R{rnd:02d}: {'stored ' + str(n) + ' laps' if n else 'already stored'}")
            except Exception as exc:  # one bad race should not stop the season
                failures += 1
                print(f"{year} R{rnd:02d}: FAILED ({exc})")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
