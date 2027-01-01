#!/usr/bin/env python3
"""Bring the seed CSVs up to date with seasons the Kaggle snapshot predates.

The tracked CSVs are the Kaggle mirror of the Ergast database, and Ergast
stopped at the end of 2024. Jolpica (https://api.jolpi.ca/ergast/f1/) is the
community continuation of the Ergast API: same endpoints, same JSON shape, same
string ids. This script pulls whole seasons from it and appends them to
``races``, ``results``, ``driver_standings``, ``constructor_standings``,
``drivers``, ``constructors``, ``seasons`` (and ``circuits`` if that optional file is present), in the same
quoting and ``\\N`` convention as the Kaggle files, so every loader keeps working.

Ergast's string ids (``max_verstappen``, ``red_bull``) are mapped onto the
numeric ids the CSVs already use via ``driverRef`` / ``constructorRef``; a
driver or team the CSVs have never seen gets the next free id.

Re-running is safe: the requested seasons are removed and rebuilt, keeping the
raceIds they already had, so it can be run again during a season to pick up
new rounds. Only rounds that have results are imported.

Usage::

    python scripts/import_jolpica.py                 # 2025 to the current year
    python scripts/import_jolpica.py 2025 2026       # specific seasons
    python scripts/import_jolpica.py --dry-run 2026  # fetch and report, write nothing
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import safe_io  # noqa: E402
from config import DATA_DIR  # noqa: E402
API = "https://api.jolpi.ca/ergast/f1"
# Jolpica's published limits are 4 requests a second and 500 an hour, but it
# throttles short bursts well below that. A season is ~55 calls, so one a second
# costs about a minute and avoids the 429s.
REQUEST_GAP_SECONDS = 1.0
FIRST_SEASON = 2025  # first season missing from the Kaggle snapshot

NULL = "\\N"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

_last_request = 0.0


def _get(path: str, **params) -> dict:
    global _last_request
    query = "&".join(f"{k}={v}" for k, v in params.items())
    url = f"{API}/{path}.json" + (f"?{query}" if query else "")
    for attempt in range(6):
        wait = REQUEST_GAP_SECONDS - (time.monotonic() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()
        request = urllib.request.Request(url, headers={"User-Agent": "f1-adjusted-importer"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)["MRData"]
        except urllib.error.HTTPError as exc:
            if exc.code != 429 and exc.code < 500:
                raise
            retry_after = _int(exc.headers.get("Retry-After")) or 5 * 2 ** attempt
            print(f"    HTTP {exc.code} from Jolpica, retrying in {retry_after}s", file=sys.stderr)
            time.sleep(retry_after)
    raise RuntimeError(f"gave up on {url} after repeated rate-limit/server errors")


def _get_all(path: str, table: str, rows_key: str) -> list[dict]:
    """Follow Jolpica's limit/offset paging and merge races split across pages."""
    races: dict[str, dict] = {}
    offset, limit = 0, 100
    while True:
        data = _get(path, limit=limit, offset=offset)
        for race in data[table]["Races"] if table == "RaceTable" else data[table]["StandingsLists"]:
            key = race["round"]
            if key in races:
                races[key][rows_key].extend(race[rows_key])
            else:
                races[key] = race
        offset += limit
        if offset >= int(data["total"]):
            return [races[k] for k in sorted(races, key=int)]


# ---------------------------------------------------------------------------
# CSV text in the Kaggle convention: strings quoted, numbers bare, \N for null
# ---------------------------------------------------------------------------


def _fmt(value) -> str:
    if value is None or value == "":
        return NULL
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return '"' + str(value).replace('"', '""') + '"'


def _line(values) -> str:
    return ",".join(_fmt(v) for v in values)


class CsvFile:
    """A seed CSV handled as text, so untouched rows stay byte-for-byte as they were."""

    def __init__(self, name: str):
        self.name = name
        self.path = os.path.join(DATA_DIR, name)
        with open(self.path, "r", encoding="utf-8", newline="") as handle:
            text = handle.read()
        self.newline = "\r\n" if "\r\n" in text[:2000] else "\n"
        lines = text.splitlines()
        self.header = lines[0]
        self.columns = [c.strip().strip('"').lstrip("﻿") for c in self.header.split(",")]
        self.rows = [line for line in lines[1:] if line]
        self.added: list[str] = []
        self.removed = 0

    def field(self, row: str, column: str) -> str:
        """Read one leading column without a full CSV parse (ids come first)."""
        index = self.columns.index(column)
        return row.split(",", index + 1)[index].strip('"')

    def parsed(self):
        import csv

        return list(csv.DictReader([self.header] + self.rows))

    def max_id(self, column: str) -> int:
        # Rows added earlier in this run count too, or a second season would
        # hand out the first season's ids again.
        return max((int(self.field(row, column)) for row in self.rows + self.added), default=0)

    def remove_where(self, predicate) -> None:
        kept = [row for row in self.rows if not predicate(row)]
        self.removed += len(self.rows) - len(kept)
        self.rows = kept
        self.added = [row for row in self.added if not predicate(row)]

    def add(self, values) -> None:
        if len(values) != len(self.columns):
            raise ValueError(f"{self.name}: {len(values)} values for {len(self.columns)} columns")
        self.added.append(_line(values))

    def ensure_column(self, column: str) -> None:
        """Append ``column`` to the header, null in the rows already there."""
        if column not in self.columns:
            self.header += f",{column}"
            self.columns.append(column)
            self.rows = [f"{row},{NULL}" for row in self.rows]

    def write(self) -> None:
        body = self.rows + self.added
        # Temp file + rename: a crash mid-write must not truncate a source-of-truth CSV.
        safe_io.write_text(self.path, self.newline.join([self.header] + body) + self.newline, newline="")


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def _time(value):
    return value.rstrip("Z") if value else None


class Importer:
    def __init__(self):
        self.races = CsvFile("races.csv")
        self.results = CsvFile("results.csv")
        self.standings = CsvFile("driver_standings.csv")
        self.constructor_standings = CsvFile("constructor_standings.csv")
        self.drivers = CsvFile("drivers.csv")
        self.constructors = CsvFile("constructors.csv")
        self.seasons = CsvFile("seasons.csv")
        circuits_path = os.path.join(DATA_DIR, "circuits.csv")
        self.circuits = CsvFile("circuits.csv") if os.path.isfile(circuits_path) else None

        self.driver_ids = {r["driverRef"]: int(r["driverId"]) for r in self.drivers.parsed()}
        self.constructor_ids = {r["constructorRef"]: int(r["constructorId"]) for r in self.constructors.parsed()}
        self.circuit_ids = (
            {r["circuitRef"]: int(r["circuitId"]) for r in self.circuits.parsed()} if self.circuits else {}
        )
        # Without circuits.csv, fall back to the id last used for a race of the same name.
        self.circuit_by_race_name = {}
        for race in sorted(self.races.parsed(), key=lambda r: int(r["year"])):
            self.circuit_by_race_name[race["name"]] = int(race["circuitId"])
        self.max_circuit_id = max(
            [int(r["circuitId"]) for r in self.races.parsed()] + list(self.circuit_ids.values())
        )

        self.status_ids = {
            s["status"]: int(s["statusId"]) for s in _get("status", limit=500)["StatusTable"]["Status"]
        }

    # -- id mapping ----------------------------------------------------------

    def driver_id(self, driver: dict) -> int:
        ref = driver["driverId"]
        if ref not in self.driver_ids:
            new_id = max(self.driver_ids.values()) + 1
            self.driver_ids[ref] = new_id
            self.drivers.add([
                new_id, ref, _int(driver.get("permanentNumber")), driver.get("code"),
                driver.get("givenName"), driver.get("familyName"), driver.get("dateOfBirth"),
                driver.get("nationality"), driver.get("url"),
            ])
        return self.driver_ids[ref]

    def constructor_id(self, constructor: dict) -> int:
        ref = constructor["constructorId"]
        if ref not in self.constructor_ids:
            new_id = max(self.constructor_ids.values()) + 1
            self.constructor_ids[ref] = new_id
            self.constructors.add([
                new_id, ref, constructor.get("name"), constructor.get("nationality"), constructor.get("url"),
            ])
        return self.constructor_ids[ref]

    def circuit_id(self, race: dict) -> int:
        circuit = race["Circuit"]
        ref = circuit["circuitId"]
        if ref in self.circuit_ids:
            return self.circuit_ids[ref]
        if self.circuits is None and race["raceName"] in self.circuit_by_race_name:
            return self.circuit_by_race_name[race["raceName"]]
        self.max_circuit_id += 1
        self.circuit_ids[ref] = self.max_circuit_id
        if self.circuits is not None:
            location = circuit.get("Location", {})
            self.circuits.add([
                self.max_circuit_id, ref, circuit.get("circuitName"), location.get("locality"),
                location.get("country"), _num(location.get("lat")), _num(location.get("long")), None,
                circuit.get("url"),
            ])
        return self.max_circuit_id

    def status_id(self, status: str):
        return self.status_ids.get(status)

    # -- one season ----------------------------------------------------------

    def import_season(self, year: int) -> int:
        schedule = {r["round"]: r for r in _get(str(year), limit=100)["RaceTable"]["Races"]}
        results = _get_all(f"{year}/results", "RaceTable", "Results")
        if not results:
            print(f"  {year}: no results published yet, skipped")
            return 0

        # Keep the raceIds this season already had, so links into the app stay put.
        existing = {
            int(r["round"]): int(r["raceId"]) for r in self.races.parsed() if int(r["year"]) == year
        }
        old_race_ids = {str(race_id) for race_id in existing.values()}
        self.races.remove_where(lambda row: self.races.field(row, "year") == str(year))
        self.results.remove_where(lambda row: self.results.field(row, "raceId") in old_race_ids)
        self.standings.remove_where(lambda row: self.standings.field(row, "raceId") in old_race_ids)
        self.constructor_standings.remove_where(
            lambda row: self.constructor_standings.field(row, "raceId") in old_race_ids)
        self.seasons.remove_where(lambda row: self.seasons.field(row, "year") == str(year))

        next_race_id = max(self.races.max_id("raceId"), max(existing.values(), default=0)) + 1
        next_result_id = self.results.max_id("resultId") + 1
        next_standing_id = self.standings.max_id("driverStandingsId") + 1
        next_team_standing_id = self.constructor_standings.max_id("constructorStandingsId") + 1
        # Only rounds with results are imported, so record how long the calendar is:
        # without it a season under way looks finished (driver_stats.complete_seasons).
        self.seasons.ensure_column("rounds")
        self.seasons.add([year, f"https://en.wikipedia.org/wiki/{year}_Formula_One_World_Championship", len(schedule)])

        unknown_statuses = set()
        for race in results:
            round_no = int(race["round"])
            race_id = existing.get(round_no)
            if race_id is None:
                race_id, next_race_id = next_race_id, next_race_id + 1
            race["_raceId"] = race_id

            info = schedule.get(race["round"], race)
            second = info.get("SecondPractice") or info.get("SprintQualifying") or info.get("SprintShootout") or {}
            sessions = [info.get("FirstPractice") or {}, second, info.get("ThirdPractice") or {},
                        info.get("Qualifying") or {}, info.get("Sprint") or {}]
            self.races.add(
                [race_id, year, round_no, self.circuit_id(race), race["raceName"], race["date"],
                 _time(race.get("time")), race.get("url")]
                + [part for s in sessions for part in (s.get("date"), _time(s.get("time")))]
            )

            for entry in race["Results"]:
                classified = entry["positionText"].isdigit()
                fastest = entry.get("FastestLap") or {}
                status = entry.get("status")
                status_id = self.status_id(status)
                if status_id is None:
                    unknown_statuses.add(status)
                self.results.add([
                    next_result_id, race_id, self.driver_id(entry["Driver"]),
                    self.constructor_id(entry["Constructor"]), _int(entry.get("number")),
                    _int(entry.get("grid")), _int(entry["position"]) if classified else None,
                    entry["positionText"], _int(entry["position"]), _num(entry.get("points")),
                    _int(entry.get("laps")), (entry.get("Time") or {}).get("time"),
                    _int((entry.get("Time") or {}).get("millis")), _int(fastest.get("lap")),
                    _int(fastest.get("rank")), (fastest.get("Time") or {}).get("time"),
                    (fastest.get("AverageSpeed") or {}).get("speed"), status_id,
                ])
                next_result_id += 1

        # Standings after every round, which is how the Kaggle table is laid out.
        for race in results:
            standings = _get(f"{year}/{race['round']}/driverStandings", limit=100)
            lists = standings["StandingsTable"]["StandingsLists"]
            for entry in lists[0]["DriverStandings"] if lists else []:
                self.standings.add([
                    next_standing_id, race["_raceId"], self.driver_id(entry["Driver"]),
                    _num(entry.get("points")), _int(entry.get("position")),
                    entry.get("positionText"), _int(entry.get("wins")),
                ])
                next_standing_id += 1

            team_standings = _get(f"{year}/{race['round']}/constructorStandings", limit=100)
            lists = team_standings["StandingsTable"]["StandingsLists"]
            for entry in lists[0]["ConstructorStandings"] if lists else []:
                self.constructor_standings.add([
                    next_team_standing_id, race["_raceId"], self.constructor_id(entry["Constructor"]),
                    _num(entry.get("points")), _int(entry.get("position")),
                    entry.get("positionText"), _int(entry.get("wins")),
                ])
                next_team_standing_id += 1

        if unknown_statuses:
            print(f"  {year}: statuses with no Ergast statusId, left null: {sorted(unknown_statuses)}")
        print(f"  {year}: {len(results)} rounds, last {results[-1]['raceName']} ({results[-1]['date']})")
        return len(results)

    def files(self):
        return [f for f in (self.races, self.results, self.standings, self.constructor_standings, self.drivers,
                            self.constructors, self.seasons, self.circuits) if f is not None]


NOTHING_NEW = 3  # exit code when the seasons hold nothing to add


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("seasons", nargs="*", type=int, help=f"seasons to import (default {FIRST_SEASON} to now)")
    parser.add_argument("--dry-run", action="store_true", help="fetch and report, but write nothing")
    args = parser.parse_args()
    seasons = sorted(set(args.seasons)) or list(range(FIRST_SEASON, dt.date.today().year + 1))

    print(f"Importing {', '.join(map(str, seasons))} from {API}")
    importer = Importer()
    total = sum(importer.import_season(year) for year in seasons)
    if not total:
        print("Nothing imported.")
        # Not 1: an uncaught exception also exits 1, and refresh.py must not
        # mistake a crash for "nothing new".
        return NOTHING_NEW

    for csv_file in importer.files():
        if csv_file.added or csv_file.removed:
            print(f"  {csv_file.name:<22} -{csv_file.removed:<5} +{len(csv_file.added)}")
            if not args.dry_run:
                csv_file.write()
    if args.dry_run:
        print("Dry run: no files written.")
    else:
        print("Done. Run `python -m lake.build` and restart the app to pick up the new seasons.")
        print("Then `python scripts/build_driver_stats.py` adds them to the Drivers stats cache.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
