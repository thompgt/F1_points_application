#!/usr/bin/env python3
"""Fetch qualifying times from Jolpica into data/qualifying.csv.

The file follows the Kaggle/Ergast ``qualifying`` table:
``qualifyId,raceId,driverId,constructorId,number,position,q1,q2,q3``, with lap
times kept as text (``1:29.708``) and ``\\N`` for a session not run. Jolpica has
qualifying from 1994 on; before 2006 there was one session, stored as ``q1``.

Rows are keyed onto the ids already in races.csv, drivers.csv and
constructors.csv, so run scripts/import_jolpica.py first for a new season.
Re-running a season replaces its rows; other seasons are left as they are.
No account is needed.

    python scripts/import_qualifying.py              # 1994 to the current year
    python scripts/import_qualifying.py 2025 2026    # specific seasons
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import import_jolpica as jol  # noqa: E402
from config import DATA_DIR  # noqa: E402

FIRST_SEASON = 1994
FILE = "qualifying.csv"
HEADER = '"qualifyId","raceId","driverId","constructorId","number","position","q1","q2","q3"'


def _open() -> jol.CsvFile:
    path = os.path.join(DATA_DIR, FILE)
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(HEADER + "\n")
    return jol.CsvFile(FILE)


class QualifyingImporter:
    def __init__(self):
        self.out = _open()
        races = jol.CsvFile("races.csv").parsed()
        self.race_ids = {(int(r["year"]), int(r["round"])): int(r["raceId"]) for r in races}
        self.driver_ids = {r["driverRef"]: int(r["driverId"]) for r in jol.CsvFile("drivers.csv").parsed()}
        self.constructor_ids = {
            r["constructorRef"]: int(r["constructorId"]) for r in jol.CsvFile("constructors.csv").parsed()}
        self.skipped: set[str] = set()

    def import_season(self, year: int) -> int:
        races = jol._get_all(f"{year}/qualifying", "RaceTable", "QualifyingResults")
        season_ids = {str(rid) for (y, _), rid in self.race_ids.items() if y == year}
        self.out.remove_where(lambda row: self.out.field(row, "raceId") in season_ids)
        next_id = self.out.max_id("qualifyId") + 1
        rows = 0
        for race in races:
            race_id = self.race_ids.get((year, int(race["round"])))
            if race_id is None:
                self.skipped.add(f"{year} R{race['round']} (not in races.csv)")
                continue
            for entry in race["QualifyingResults"]:
                driver = self.driver_ids.get(entry["Driver"]["driverId"])
                team = self.constructor_ids.get(entry["Constructor"]["constructorId"])
                if driver is None or team is None:
                    self.skipped.add(f"{entry['Driver']['driverId']} (no driverId/constructorId yet)")
                    continue
                self.out.add([next_id, race_id, driver, team, jol._int(entry.get("number")),
                              jol._int(entry.get("position")), entry.get("Q1"), entry.get("Q2"), entry.get("Q3")])
                next_id += 1
                rows += 1
        print(f"  {year}: {len(races)} sessions, {rows} rows", flush=True)
        return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("seasons", nargs="*", type=int,
                        help=f"seasons to import (default {FIRST_SEASON} to now)")
    args = parser.parse_args(argv)
    seasons = sorted(set(args.seasons)) or list(range(FIRST_SEASON, dt.date.today().year + 1))

    importer = QualifyingImporter()
    total = 0
    try:
        for year in seasons:
            total += importer.import_season(year)
    finally:
        # Write what was fetched even if a later season fails (rate limit, network).
        importer.out.write()
    if importer.skipped:
        print(f"Skipped (import the season with import_jolpica.py first): {sorted(importer.skipped)[:10]}")
    print(f"Done: {total} rows across {len(seasons)} season(s) in {importer.out.path}")
    return 0 if total else 1


if __name__ == "__main__":
    raise SystemExit(main())
