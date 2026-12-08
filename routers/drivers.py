"""Router for the Drivers section: all-time records and career profiles.

Every figure comes from ``driver_stats_store``, which holds each season of every
points system pre-computed. ``system`` is ``official`` (as the FIA awarded it)
or a key of ``scoring.NAMED_POINTS_SYSTEMS``.
"""

from __future__ import annotations

import math
from typing import Tuple

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query

import driver_stats as ds
import driver_stats_store
import scoring
from dependencies import get_f1_data
from middleware import get_logger
from team_colors import team_color

logger = get_logger("f1_calculator.drivers")
router = APIRouter(tags=["Drivers"])

SYSTEM_QUERY = Query(ds.OFFICIAL, description="'official' or a key of /api/points-systems")

# Stats a season row is bolded for when the driver led that season.
LEADER_STATS = ("wins", "podiums", "poles", "fastest_laps", "points")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _systems() -> list[dict]:
    named = [{"key": key, "name": entry["name"], "years": entry["years"]}
             for key, entry in scoring.NAMED_POINTS_SYSTEMS.items()]
    return [{"key": ds.OFFICIAL, "name": "Official (as awarded)", "years": "all"}, *named]


def _check_system(system: str) -> str:
    if system not in ds.SYSTEMS:
        raise HTTPException(status_code=422, detail=f"Unknown points system '{system}'")
    return system


def _plain(value):
    """JSON-safe scalar: numpy types unwrapped, NaN to null, whole floats to int."""
    if value is None:
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float):
        if math.isnan(value):
            return None
        if value.is_integer():
            return int(value)
    if value is pd.NA:
        return None
    return value


def _rows(frame: pd.DataFrame) -> list[dict]:
    return [{k: _plain(v) for k, v in row.items()} for row in frame.to_dict("records")]


def _stats(data) -> driver_stats_store.DriverStats:
    return driver_stats_store.get(data)


def _driver_index(drivers: pd.DataFrame) -> pd.DataFrame:
    index = drivers.set_index("driverId")
    index["name"] = index["forename"] + " " + index["surname"]
    return index


def _find_driver(drivers: pd.DataFrame, ref: str) -> pd.Series:
    match = drivers[drivers["driverRef"] == ref]
    if match.empty and ref.isdigit():
        match = drivers[drivers["driverId"] == int(ref)]
    if match.empty:
        raise HTTPException(status_code=404, detail=f"No driver '{ref}'")
    return match.iloc[0]


def _bio(row: pd.Series) -> dict:
    number = row.get("number")
    return {
        "id": int(row["driverId"]),
        "ref": row["driverRef"],
        "name": f"{row['forename']} {row['surname']}",
        "forename": row["forename"],
        "surname": row["surname"],
        "code": _plain(row.get("code")) if pd.notna(row.get("code")) else None,
        "number": int(number) if pd.notna(number) else None,
        "nationality": str(row.get("nationality") or "").strip() or None,
        "dob": _plain(row.get("dob")) if pd.notna(row.get("dob")) else None,
        "url": _plain(row.get("url")) if pd.notna(row.get("url")) else None,
    }


def _constructor_names(constructors: pd.DataFrame) -> pd.Series:
    return constructors.set_index("constructorId")["name"]


def _constructor_refs(constructors: pd.DataFrame) -> pd.Series:
    return constructors.set_index("constructorId")["constructorRef"]


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@router.get("/api/driver-records")
async def driver_records(
    system: str = SYSTEM_QUERY,
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
):
    """All-time leaderboards, every season rescored under ``system``."""
    _check_system(system)
    try:
        stats = _stats(data)
        boards = ds.records(stats.for_system(system), stats.battles, stats.streaks)

        drivers = _driver_index(data[2])
        official = stats.for_system(ds.OFFICIAL)
        official_career = ds.career_totals(official).set_index("driverId")
        official_season = official.set_index(["driverId", "year"])["points"]

        for board in boards:
            for row in board["rows"]:
                driver = drivers.loc[row["driverId"]]
                row.update(ref=driver["driverRef"], name=driver["name"],
                           nationality=str(driver.get("nationality") or "").strip())
                # What the same record reads as officially, so a rescoring can be compared.
                if system != ds.OFFICIAL and board["key"] in ("titles", "points"):
                    column = "titles" if board["key"] == "titles" else "points"
                    if row["driverId"] in official_career.index:
                        row["official"] = _plain(official_career.loc[row["driverId"], column])
                elif system != ds.OFFICIAL and board["key"] == "season_points":
                    row["official"] = _plain(official_season.get((row["driverId"], row["extra"])))

        return {
            "system": system,
            "system_name": next(s["name"] for s in _systems() if s["key"] == system),
            "systems": _systems(),
            "boards": boards,
            "first_year": int(data[1]["year"].min()),
            "last_year": int(data[1]["year"].max()),
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Error building driver records: {exc}")
        raise HTTPException(status_code=500, detail="Internal server error")


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


@router.get("/api/driver/{ref}")
async def driver_profile(
    ref: str,
    system: str = SYSTEM_QUERY,
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
):
    """A driver's career: season table, totals, teammates and chart series."""
    _check_system(system)
    results, races, drivers_frame, _, constructors, _ = data
    driver = _find_driver(drivers_frame, ref)
    driver_id = int(driver["driverId"])
    try:
        stats = _stats(data)
        chosen = stats.for_system(system)
        official = stats.for_system(ds.OFFICIAL)

        mine = chosen[chosen["driverId"] == driver_id].sort_values("year")
        if mine.empty:
            raise HTTPException(status_code=404, detail=f"No races recorded for '{ref}'")
        mine_official = official[official["driverId"] == driver_id].set_index("year")

        # Bold a cell when the driver led the whole field in it that season.
        years = mine["year"].tolist()
        field = chosen[chosen["year"].isin(years)]
        season_max = field.groupby("year")[list(LEADER_STATS)].max()

        names = _constructor_names(constructors)
        refs = _constructor_refs(constructors)
        seasons = []
        for row in _rows(mine):
            year = row["year"]
            off = mine_official.loc[year] if year in mine_official.index else None
            row["official_points"] = _plain(off["points"]) if off is not None else None
            row["official_position"] = _plain(off["position"]) if off is not None else None
            row["official_position_text"] = _plain(off["position_text"]) if off is not None else None
            row["official_champion"] = _plain(off["champion"]) if off is not None else 0
            row["led"] = [stat for stat in LEADER_STATS
                          if row.get(stat) and row[stat] == _plain(season_max.loc[year, stat])]
            team = names.get(row["primary_constructorId"], "")
            row["team_color"] = team_color(team) if team else None
            row["team_ref"] = refs.get(row["primary_constructorId"])
            seasons.append(row)

        career = ds.career_totals(mine)
        career_official = ds.career_totals(official[official["driverId"] == driver_id])
        career_row = _rows(career)[0]
        career_row["official_points"] = _plain(career_official["points"].iloc[0])
        career_row["official_titles"] = _plain(career_official["titles"].iloc[0])
        # Career averages weighted by starts, from the race rows themselves.
        own = results[results["driverId"] == driver_id]
        own_started = own[ds.started(own)]
        grid = pd.to_numeric(own_started["grid"], errors="coerce")
        finish = scoring.classified_position(own_started).astype(float)
        career_row["avg_grid"] = _plain(round(grid[grid > 0].mean(), 2)) if (grid > 0).any() else None
        career_row["avg_finish"] = _plain(round(finish.mean(), 2)) if finish.notna().any() else None
        career_row["finish_rate"] = _plain(round(finish.notna().mean(), 4)) if len(finish) else None

        # Finishing-position histogram (classified finishes) plus non-finishes.
        distribution = finish.dropna().astype(int).value_counts().sort_index()
        dnf_count = int((own_started["positionText"].astype(str).str.strip().isin(ds.DNF_CODES)).sum())

        teammates, teammate_totals = _teammates(stats.battles, driver_id, drivers_frame, names)
        rivals = _rivals(results, races, driver_id, drivers_frame)

        return {
            "driver": _bio(driver),
            "system": system,
            "system_name": next(s["name"] for s in _systems() if s["key"] == system),
            "systems": _systems(),
            "seasons": seasons,
            "career": career_row,
            "teammates": teammates,
            "teammate_totals": teammate_totals,
            "finish_distribution": {
                "positions": [int(p) for p in distribution.index],
                "counts": [int(c) for c in distribution.values],
                "dnfs": dnf_count,
            },
            "rivals": rivals,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Error building driver profile for {ref}: {exc}")
        raise HTTPException(status_code=500, detail="Internal server error")


def _teammates(battles: pd.DataFrame, driver_id: int, drivers: pd.DataFrame, names: pd.Series):
    mine = battles[battles["driverId"] == driver_id].sort_values(["year", "teammateId"])
    if mine.empty:
        return [], []
    people = drivers.set_index("driverId")
    rows = []
    for row in _rows(mine):
        mate = people.loc[row["teammateId"]]
        row.update(teammate_ref=mate["driverRef"], teammate=f"{mate['forename']} {mate['surname']}",
                   team=names.get(row["constructorId"], ""))
        rows.append(row)

    totals = mine.groupby("teammateId", as_index=False).agg(
        races=("races", "sum"), ahead=("ahead", "sum"), grid_races=("grid_races", "sum"),
        grid_ahead=("grid_ahead", "sum"), first_year=("year", "min"), last_year=("year", "max"),
    ).sort_values(["first_year", "teammateId"])
    total_rows = []
    for row in _rows(totals):
        mate = people.loc[row["teammateId"]]
        row.update(teammate_ref=mate["driverRef"], teammate=f"{mate['forename']} {mate['surname']}")
        total_rows.append(row)
    return rows, total_rows


def _rivals(results: pd.DataFrame, races: pd.DataFrame, driver_id: int, drivers: pd.DataFrame) -> list[dict]:
    """Everyone who started a race alongside the driver, most shared races first."""
    starts = results[ds.started(results)][["raceId", "driverId"]]
    mine = starts.loc[starts["driverId"] == driver_id, "raceId"]
    shared = starts[starts["raceId"].isin(mine) & (starts["driverId"] != driver_id)]
    counts = shared.groupby("driverId").size().sort_values(ascending=False)
    people = drivers.set_index("driverId")
    return [
        {"ref": people.loc[other, "driverRef"],
         "name": f"{people.loc[other, 'forename']} {people.loc[other, 'surname']}",
         "races": int(n)}
        for other, n in counts.items()
    ]


# ---------------------------------------------------------------------------
# Race log
# ---------------------------------------------------------------------------


@router.get("/api/driver/{ref}/season/{year}")
async def driver_season_log(
    ref: str,
    year: int,
    system: str = SYSTEM_QUERY,
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
):
    """Every race of one season for one driver, with the teammate's result beside it."""
    _check_system(system)
    results, races, drivers_frame, _, constructors, _ = data
    driver = _find_driver(drivers_frame, ref)
    driver_id = int(driver["driverId"])

    season_races = races[races["year"] == year]
    season = results[results["raceId"].isin(season_races["raceId"])]
    if system != ds.OFFICIAL:
        season = scoring.adjust_points(season, scoring.resolve_points_system(system), races=races)
    mine = season[season["driverId"] == driver_id]
    if mine.empty:
        raise HTTPException(status_code=404, detail=f"No races for '{ref}' in {year}")

    names = _constructor_names(constructors)
    refs = _constructor_refs(constructors)
    people = drivers_frame.set_index("driverId")
    race_info = season_races.set_index("raceId")
    log = []
    for _, row in mine.iterrows():
        race = race_info.loc[row["raceId"]]
        mates = season[(season["raceId"] == row["raceId"]) & (season["constructorId"] == row["constructorId"])
                       & (season["driverId"] != driver_id)]
        mate = mates.sort_values("positionOrder").iloc[0] if not mates.empty else None
        log.append({
            "raceId": int(row["raceId"]),
            "round": int(race["round"]),
            "name": race["name"],
            "date": _plain(race.get("date")) if pd.notna(race.get("date")) else None,
            "team": names.get(int(row["constructorId"]), ""),
            "team_ref": refs.get(int(row["constructorId"])),
            "grid": _plain(row["grid"]),
            "result": str(row["positionText"]).strip(),
            "position_order": _plain(row["positionOrder"]),
            "laps": _plain(row["laps"]),
            "fastest_lap": bool(pd.to_numeric(row.get("rank"), errors="coerce") == 1),
            "points": _plain(row["adjusted_points"] if system != ds.OFFICIAL else row["points"]),
            "official_points": _plain(row["points"]),
            "teammate": f"{people.loc[mate['driverId'], 'forename']} {people.loc[mate['driverId'], 'surname']}"
            if mate is not None else None,
            "teammate_ref": people.loc[mate["driverId"], "driverRef"] if mate is not None else None,
            "teammate_result": str(mate["positionText"]).strip() if mate is not None else None,
            "beat_teammate": bool(row["positionOrder"] < mate["positionOrder"]) if mate is not None else None,
        })
    log.sort(key=lambda r: r["round"])
    return {"year": year, "system": system, "races": log}


# ---------------------------------------------------------------------------
# Versus any rival
# ---------------------------------------------------------------------------


@router.get("/api/driver/{ref}/versus/{other}")
async def driver_versus(
    ref: str,
    other: str,
    system: str = SYSTEM_QUERY,
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
):
    """Career head-to-head: races they both started, and their careers side by side."""
    _check_system(system)
    results, races, drivers_frame, _, _, _ = data
    one, two = _find_driver(drivers_frame, ref), _find_driver(drivers_frame, other)
    id1, id2 = int(one["driverId"]), int(two["driverId"])
    if id1 == id2:
        raise HTTPException(status_code=422, detail="Cannot compare a driver with themselves")

    starts = results[ds.started(results)]
    a = starts[starts["driverId"] == id1].set_index("raceId")
    b = starts[starts["driverId"] == id2].set_index("raceId")
    shared = a.index.intersection(b.index)
    a, b = a.loc[shared], b.loc[shared]
    fa, fb = scoring.classified_position(a).astype(float), scoring.classified_position(b).astype(float)
    both = fa.notna() & fb.notna()
    teammates = (a["constructorId"] == b["constructorId"])
    year_of = races.set_index("raceId")["year"]

    stats = _stats(data)
    chosen = stats.for_system(system)
    careers = ds.career_totals(chosen[chosen["driverId"].isin([id1, id2])]).set_index("driverId")

    def career(driver_id):
        if driver_id not in careers.index:
            return None
        row = careers.loc[driver_id]
        return {k: _plain(row[k]) for k in ("titles", "wins", "podiums", "poles", "points", "starts",
                                            "seasons", "first_year", "last_year", "win_rate")}

    overlap = sorted({int(year_of[r]) for r in shared})
    by_year = []
    for year in overlap:
        season = chosen[(chosen["year"] == year) & chosen["driverId"].isin([id1, id2])].set_index("driverId")
        in_year = [r for r in shared if year_of[r] == year]
        by_year.append({
            "year": year,
            "races": len(in_year),
            "ahead": [int((a.loc[in_year, "positionOrder"] < b.loc[in_year, "positionOrder"]).sum()),
                      int((b.loc[in_year, "positionOrder"] < a.loc[in_year, "positionOrder"]).sum())],
            "points": [_plain(season.loc[i, "points"]) if i in season.index else None for i in (id1, id2)],
            "position": [_plain(season.loc[i, "position"]) if i in season.index else None for i in (id1, id2)],
            "teammates": bool(teammates.loc[in_year].any()),
        })

    return {
        "system": system,
        "drivers": [_bio(one), _bio(two)],
        "races_together": int(len(shared)),
        "ahead": [int((a["positionOrder"] < b["positionOrder"]).sum()),
                  int((b["positionOrder"] < a["positionOrder"]).sum())],
        "ahead_both_classified": [int((both & (fa < fb)).sum()), int((both & (fb < fa)).sum())],
        "wins_together": [int((fa == 1).sum()), int((fb == 1).sum())],
        "races_as_teammates": int(teammates.sum()),
        "careers": [career(id1), career(id2)],
        "seasons": by_year,
    }
