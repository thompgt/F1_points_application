"""Lap-by-lap tyre data, stored in a local SQLite file.

Two sources fill the same tables:

* **FastF1** (2018 on): compound, tyre age, stints, weather. Since 2026 the
  F1 live-timing service behind FastF1 needs an F1 TV account: set
  ``F1_USERNAME`` and ``F1_PASSWORD`` in ``.env``.
* **Ergast + Jolpica** (free, no account): lap times from ``lap_times.csv`` and
  pit stops from the public Jolpica API. Stints and tyre age are rebuilt from
  the pit laps; the compound is not known and is stored as ``UNKNOWN``.

The Ergast CSVs this app is built on have lap times but no tyres: no compound,
no stint, no pit-stop flags. FastF1 has all of that from 2018 onwards. This
module fetches it once per race and keeps it in ``data/tyre.db`` (path set by
``TYRE_DB_PATH``) so everything downstream works offline.

Rows are keyed by the Ergast ``raceId`` and ``driverId`` so tyre data joins
straight onto the rest of the app.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Optional

import pandas as pd

from config import DATA_DIR
from middleware import get_logger

logger = get_logger("tyre_store")

DB_PATH = Path(os.getenv("TYRE_DB_PATH", DATA_DIR / "tyre.db"))
FASTF1_CACHE = Path(os.getenv("FASTF1_CACHE_DIR", DATA_DIR / "fastf1_cache"))

# FastF1 has reliable tyre data from this season on.
FIRST_SEASON = 2018
# Ergast/Jolpica pit-stop data starts here.
FIRST_PITSTOP_SEASON = 2011

LAP_COLUMNS = [
    "raceId", "driverId", "code", "lap", "lap_time_s", "compound", "tyre_life",
    "stint", "fresh_tyre", "pit_in", "pit_out", "track_status", "position",
    "is_accurate",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS tyre_laps (
    raceId INTEGER NOT NULL,
    driverId INTEGER,
    code TEXT,
    lap INTEGER NOT NULL,
    lap_time_s REAL,
    compound TEXT,
    tyre_life REAL,
    stint INTEGER,
    fresh_tyre INTEGER,
    pit_in INTEGER,
    pit_out INTEGER,
    track_status TEXT,
    position REAL,
    is_accurate INTEGER
);
CREATE INDEX IF NOT EXISTS ix_tyre_laps_race ON tyre_laps(raceId);
CREATE TABLE IF NOT EXISTS race_conditions (
    raceId INTEGER PRIMARY KEY,
    year INTEGER,
    round INTEGER,
    circuitId INTEGER,
    total_laps INTEGER,
    air_temp REAL,
    track_temp REAL,
    rainfall INTEGER,
    pit_loss_s REAL,
    source TEXT
);
"""


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def has_race(race_id: int, path: Optional[Path] = None) -> bool:
    if not Path(path or DB_PATH).exists():
        return False
    with connect(path) as conn:
        row = conn.execute("SELECT 1 FROM race_conditions WHERE raceId = ?", (race_id,)).fetchone()
    return row is not None


def load_laps(race_ids: Optional[list[int]] = None, path: Optional[Path] = None) -> pd.DataFrame:
    """Every stored lap, or only those of ``race_ids``, joined with race conditions."""
    if not Path(path or DB_PATH).exists():
        return pd.DataFrame(columns=LAP_COLUMNS)
    query = "SELECT l.*, c.year, c.round, c.circuitId, c.total_laps, c.air_temp, c.track_temp, c.rainfall, c.pit_loss_s, c.source " \
            "FROM tyre_laps l JOIN race_conditions c USING (raceId)"
    params: tuple = ()
    if race_ids:
        query += f" WHERE l.raceId IN ({','.join('?' * len(race_ids))})"
        params = tuple(int(r) for r in race_ids)
    with connect(path) as conn:
        return pd.read_sql_query(query, conn, params=params)


def stored_race_ids(path: Optional[Path] = None) -> list[int]:
    if not Path(path or DB_PATH).exists():
        return []
    with connect(path) as conn:
        return [r[0] for r in conn.execute("SELECT raceId FROM race_conditions ORDER BY raceId")]


def _driver_ids_for_race(race_id: int, results: pd.DataFrame, drivers: pd.DataFrame) -> dict[str, int]:
    """Three-letter code -> Ergast driverId, using only drivers who started this race.

    Codes are reused across eras (there have been several "MSC"s and "VER"s),
    so the lookup is limited to that race's entrants.
    """
    entrants = results.loc[results["raceId"] == race_id, ["driverId"]].merge(
        drivers[["driverId", "code"]], on="driverId", how="left"
    )
    return {str(c): int(d) for c, d in zip(entrants["code"], entrants["driverId"]) if isinstance(c, str)}


def laps_frame_from_session(session, race_id: int, code_to_id: dict[str, int]) -> pd.DataFrame:
    """Turn a loaded ``fastf1`` race session's laps into rows of ``tyre_laps``."""
    laps = session.laps
    df = pd.DataFrame({
        "raceId": race_id,
        "code": laps["Driver"].astype(str),
        "lap": laps["LapNumber"].astype("Int64"),
        "lap_time_s": laps["LapTime"].dt.total_seconds(),
        "compound": laps["Compound"].astype(str).str.upper(),
        "tyre_life": laps["TyreLife"],
        "stint": laps["Stint"].astype("Int64"),
        "fresh_tyre": laps["FreshTyre"].fillna(False).astype(int),
        "pit_in": laps["PitInTime"].notna().astype(int),
        "pit_out": laps["PitOutTime"].notna().astype(int),
        "track_status": laps["TrackStatus"].astype(str),
        "position": laps["Position"],
        "is_accurate": laps["IsAccurate"].fillna(False).astype(int),
    })
    df["driverId"] = df["code"].map(code_to_id)
    return df[LAP_COLUMNS]


def ingest_race(year: int, rnd: int, races: pd.DataFrame, results: pd.DataFrame,
                drivers: pd.DataFrame, path: Optional[Path] = None, force: bool = False) -> int:
    """Fetch one race from FastF1 and store it. Returns the number of laps stored."""
    import fastf1

    match = races[(races["year"] == year) & (races["round"] == rnd)]
    if match.empty:
        raise ValueError(f"No race {year} round {rnd} in races.csv")
    race_row = match.iloc[0]
    race_id = int(race_row["raceId"])
    if not force and has_race(race_id, path):
        logger.info("Race already stored", extra={"raceId": race_id})
        return 0

    FASTF1_CACHE.mkdir(parents=True, exist_ok=True)
    fastf1.Cache.enable_cache(str(FASTF1_CACHE))
    if not (os.getenv("F1_USERNAME") and os.getenv("F1_PASSWORD")):
        raise RuntimeError("FastF1 needs an F1 TV account: set F1_USERNAME and F1_PASSWORD, "
                           "or use --source ergast")
    session = fastf1.get_session(year, rnd, "R")
    session.load(laps=True, telemetry=False, weather=True, messages=False)

    laps = laps_frame_from_session(session, race_id, _driver_ids_for_race(race_id, results, drivers))
    weather = session.weather_data
    conditions = {
        "raceId": race_id,
        "year": year,
        "round": rnd,
        "circuitId": int(race_row["circuitId"]),
        "total_laps": int(laps["lap"].max()) if len(laps) else None,
        "air_temp": float(weather["AirTemp"].mean()) if len(weather) else None,
        "track_temp": float(weather["TrackTemp"].mean()) if len(weather) else None,
        "rainfall": int(bool(weather["Rainfall"].any())) if len(weather) else 0,
        "pit_loss_s": None,
        "source": "fastf1",
    }
    pit_laps = laps[laps["pit_in"] == 1]
    conditions["pit_loss_s"] = _estimate_pit_loss(laps) if len(pit_laps) else None

    _write(race_id, laps, conditions, path)
    return len(laps)


DEFAULT_PIT_LOSS_S = 22.0
JOLPICA_API = "https://api.jolpi.ca/ergast/f1"


def _estimate_pit_loss(laps: pd.DataFrame) -> Optional[float]:
    """Time lost to a stop: (in lap + out lap) minus two normal laps, median over stops."""
    clean = laps[(laps["pit_in"] == 0) & (laps["pit_out"] == 0)]
    base = clean.groupby("code")["lap_time_s"].median()
    losses = []
    for code, group in laps.groupby("code"):
        if code not in base or pd.isna(base[code]):
            continue
        by_lap = group.set_index("lap")["lap_time_s"]
        for lap in group.loc[group["pit_in"] == 1, "lap"]:
            if lap in by_lap and lap + 1 in by_lap:
                losses.append(by_lap[lap] + by_lap[lap + 1] - 2 * base[code])
    losses = [x for x in losses if 5 < x < 60]
    return float(pd.Series(losses).median()) if losses else None


def fetch_jolpica_pitstops(year: int, rnd: int) -> list[dict]:
    """Every pit stop of one race from the public Jolpica (Ergast) API."""
    import time

    import requests

    for attempt in range(5):
        resp = requests.get(f"{JOLPICA_API}/{year}/{rnd}/pitstops.json", params={"limit": 200},
                            headers={"User-Agent": "f1-adjusted-ml"}, timeout=30)
        if resp.status_code != 429:
            break
        time.sleep(int(resp.headers.get("Retry-After", 0) or 0) or 5 * 2 ** attempt)
    resp.raise_for_status()
    races = resp.json()["MRData"]["RaceTable"]["Races"]
    return races[0].get("PitStops", []) if races else []


def laps_frame_from_ergast(race_id: int, lap_times: pd.DataFrame, pitstops: list[dict],
                           drivers: pd.DataFrame) -> pd.DataFrame:
    """Rebuild stints and tyre age from Ergast lap times and pit-stop laps."""
    laps = lap_times[lap_times["raceId"] == race_id].copy()
    if laps.empty:
        return pd.DataFrame(columns=LAP_COLUMNS)
    ref_to_id = dict(zip(drivers["driverRef"], drivers["driverId"]))
    id_to_code = dict(zip(drivers["driverId"], drivers["code"]))
    pit_laps: dict[int, set[int]] = {}
    for stop in pitstops:
        did = ref_to_id.get(stop.get("driverId"))
        if did is not None:
            pit_laps.setdefault(int(did), set()).add(int(stop["lap"]))

    rows = []
    for did, group in laps.sort_values("lap").groupby("driverId"):
        stops = pit_laps.get(int(did), set())
        stint, life = 1, 0
        for lap, ms, pos in zip(group["lap"], group["milliseconds"], group["position"]):
            life += 1
            pit_out = int(lap - 1 in stops)
            rows.append({
                "raceId": race_id, "driverId": int(did), "code": id_to_code.get(did),
                "lap": int(lap), "lap_time_s": ms / 1000.0, "compound": "UNKNOWN",
                "tyre_life": float(life), "stint": stint, "fresh_tyre": 1,
                "pit_in": int(lap in stops), "pit_out": pit_out, "track_status": None,
                "position": float(pos), "is_accurate": int(not (lap == 1 or lap in stops or pit_out)),
            })
            if lap in stops:
                stint, life = stint + 1, 0
    return pd.DataFrame(rows, columns=LAP_COLUMNS)


def ingest_race_ergast(year: int, rnd: int, races: pd.DataFrame, drivers: pd.DataFrame,
                       lap_times: pd.DataFrame, path: Optional[Path] = None, force: bool = False,
                       pitstops: Optional[list[dict]] = None) -> int:
    """Store one race from Ergast lap times + Jolpica pit stops. No compounds."""
    match = races[(races["year"] == year) & (races["round"] == rnd)]
    if match.empty:
        raise ValueError(f"No race {year} round {rnd} in races.csv")
    race_row = match.iloc[0]
    race_id = int(race_row["raceId"])
    if not force and has_race(race_id, path):
        return 0
    if pitstops is None:
        pitstops = fetch_jolpica_pitstops(year, rnd)
    laps = laps_frame_from_ergast(race_id, lap_times, pitstops, drivers)
    if laps.empty:
        raise ValueError(f"No lap times for {year} round {rnd} in lap_times.csv")
    durations = []
    for s in pitstops:
        try:
            durations.append(float(s["duration"]))
        except (KeyError, TypeError, ValueError):
            pass  # red-flag "stops" have durations like "21:44.9"
    pit_loss = float(pd.Series(durations).median()) if durations else None
    conditions = {
        "raceId": race_id, "year": year, "round": rnd, "circuitId": int(race_row["circuitId"]),
        "total_laps": int(laps["lap"].max()), "air_temp": None, "track_temp": None, "rainfall": 0,
        "pit_loss_s": pit_loss if pit_loss and 10 < pit_loss < 60 else None, "source": "ergast",
    }
    _write(race_id, laps, conditions, path)
    return len(laps)


def _write(race_id: int, laps: pd.DataFrame, conditions: dict, path: Optional[Path]) -> None:
    with connect(path) as conn:
        conn.execute("DELETE FROM tyre_laps WHERE raceId = ?", (race_id,))
        conn.execute("DELETE FROM race_conditions WHERE raceId = ?", (race_id,))
        laps.to_sql("tyre_laps", conn, if_exists="append", index=False)
        pd.DataFrame([conditions]).to_sql("race_conditions", conn, if_exists="append", index=False)
    logger.info("Stored race tyre data", extra={"raceId": race_id, "laps": len(laps), "source": conditions["source"]})
