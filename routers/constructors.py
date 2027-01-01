"""Router for the Constructors section: all-time records and team histories.

Team figures come from ``constructor_stats`` (computed per request and cached
per points system for the loaded dataset); the drivers' own championship
positions come from ``driver_stats_store``, the same cache the Drivers section
reads. ``system`` is ``official`` or a key of ``scoring.NAMED_POINTS_SYSTEMS``.
"""

from __future__ import annotations

import threading
from typing import Tuple

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException

import constructor_stats as cs
import driver_stats as ds
import driver_stats_store
import scoring
from dependencies import get_constructor_standings, get_f1_data
from middleware import get_logger
from routers.drivers import SYSTEM_QUERY, _check_system, _plain, _rows, _systems
from team_colors import team_color

logger = get_logger("f1_calculator.constructors")
router = APIRouter(tags=["Constructors"])

# Stats a season row is bolded for when the team led the field in it.
LEADER_STATS = ("wins", "podiums", "poles", "one_twos", "points")

_lock = threading.Lock()
_cache: dict = {"key": None, "seasons": {}, "lineups": None}


def _seasons(data, team_standings: pd.DataFrame, system: str) -> pd.DataFrame:
    """Every team's season rows under ``system``, computed once per loaded dataset."""
    key = (id(data[0]), id(team_standings))
    with _lock:
        if _cache["key"] != key:
            _cache.update(key=key, seasons={}, lineups=None)
        if system not in _cache["seasons"]:
            _cache["seasons"][system] = cs.constructor_seasons(
                system, data[0], data[1], team_standings, data[3])
        return _cache["seasons"][system]


def _lineups(data, team_standings: pd.DataFrame) -> pd.DataFrame:
    _seasons(data, team_standings, ds.OFFICIAL)  # resets the cache if the data changed
    with _lock:
        if _cache["lineups"] is None:
            _cache["lineups"] = cs.lineups(data[0], data[1])
        return _cache["lineups"]


def _system_name(system: str) -> str:
    return next(s["name"] for s in _systems() if s["key"] == system)


def _find_constructor(constructors: pd.DataFrame, ref: str) -> pd.Series:
    match = constructors[constructors["constructorRef"] == ref]
    if match.empty and ref.isdigit():
        match = constructors[constructors["constructorId"] == int(ref)]
    if match.empty:
        raise HTTPException(status_code=404, detail=f"No constructor '{ref}'")
    return match.iloc[0]


def _bio(row: pd.Series) -> dict:
    return {
        "id": int(row["constructorId"]),
        "ref": row["constructorRef"],
        "name": row["name"],
        "nationality": str(row.get("nationality") or "").strip() or None,
        "url": _plain(row.get("url")) if pd.notna(row.get("url")) else None,
        "color": team_color(row["name"]),
    }


# ---------------------------------------------------------------------------
# Records and search list
# ---------------------------------------------------------------------------


@router.get("/api/constructor-records")
async def constructor_records(
    system: str = SYSTEM_QUERY,
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
    team_standings: pd.DataFrame = Depends(get_constructor_standings),
):
    """All-time team leaderboards, every season rescored under ``system``."""
    _check_system(system)
    try:
        chosen = _seasons(data, team_standings, system)
        boards = cs.records(chosen)
        teams = data[4].set_index("constructorId")
        official = _seasons(data, team_standings, ds.OFFICIAL)
        official_career = cs.career_totals(official).set_index("constructorId")
        official_season = official.set_index(["constructorId", "year"])["points"]

        for board in boards:
            for row in board["rows"]:
                team = teams.loc[row["constructorId"]]
                row.update(ref=team["constructorRef"], name=team["name"], color=team_color(team["name"]))
                if system != ds.OFFICIAL and board["key"] in ("titles", "points"):
                    if row["constructorId"] in official_career.index:
                        row["official"] = _plain(official_career.loc[row["constructorId"], board["key"]])
                elif system != ds.OFFICIAL and board["key"] == "season_points":
                    row["official"] = _plain(official_season.get((row["constructorId"], row["extra"])))

        return {
            "system": system,
            "system_name": _system_name(system),
            "systems": _systems(),
            "boards": boards,
            "first_year": int(data[1]["year"].min()),
            "last_year": int(data[1]["year"].max()),
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Error building constructor records: {exc}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/constructors")
async def constructors_list(
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
    team_standings: pd.DataFrame = Depends(get_constructor_standings),
):
    """Every team that raced, for the search box: name, years and races."""
    seasons = _seasons(data, team_standings, ds.OFFICIAL)
    span = seasons.groupby("constructorId").agg(
        first_year=("year", "min"), last_year=("year", "max"), races=("races", "sum"))
    teams = data[4].set_index("constructorId").join(span, how="inner").reset_index()
    teams = teams.sort_values(["races", "name"], ascending=[False, True])
    return {"constructors": [
        {"id": int(t["constructorId"]), "ref": t["constructorRef"], "name": t["name"], "color": team_color(t["name"]),
         "first_year": int(t["first_year"]), "last_year": int(t["last_year"]), "races": int(t["races"])}
        for _, t in teams.iterrows()
    ]}


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


def _driver_line(row, people: pd.DataFrame, standing: pd.DataFrame, official: pd.DataFrame) -> dict:
    driver_id = int(row["driverId"])
    person = people.loc[driver_id]
    key = (int(row["year"]), driver_id)
    pos = standing.loc[key] if key in standing.index else None
    off = official.loc[key] if key in official.index else None
    return {
        "ref": person["driverRef"],
        "name": f"{person['forename']} {person['surname']}",
        "surname": person["surname"],
        "starts": int(row["starts"]),
        "entries": int(row["entries"]),
        "wins": int(row["wins"]),
        "position": _plain(pos["position"]) if pos is not None else None,
        "position_text": _plain(pos["position_text"]) if pos is not None else None,
        "points": _plain(pos["points"]) if pos is not None else None,
        "champion": bool(pos is not None and pos["champion"] == 1),
        "official_position": _plain(off["position"]) if off is not None else None,
        "official_position_text": _plain(off["position_text"]) if off is not None else None,
        "official_champion": bool(off is not None and off["champion"] == 1),
    }


@router.get("/api/constructor/{ref}")
async def constructor_profile(
    ref: str,
    system: str = SYSTEM_QUERY,
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
    team_standings: pd.DataFrame = Depends(get_constructor_standings),
):
    """A team's history: season table with its line-up, totals, and every driver it ran."""
    _check_system(system)
    drivers_frame, constructors = data[2], data[4]
    team = _find_constructor(constructors, ref)
    team_id = int(team["constructorId"])
    try:
        chosen = _seasons(data, team_standings, system)
        official = _seasons(data, team_standings, ds.OFFICIAL)
        mine = chosen[chosen["constructorId"] == team_id].sort_values("year")
        if mine.empty:
            raise HTTPException(status_code=404, detail=f"No races recorded for '{ref}'")
        mine_official = official[official["constructorId"] == team_id].set_index("year")

        years = mine["year"].tolist()
        season_max = chosen[chosen["year"].isin(years)].groupby("year")[list(LEADER_STATS)].max()

        stats = driver_stats_store.get(data)
        driver_rows = stats.for_system(system)
        standing = driver_rows.set_index(["year", "driverId"])[["position", "position_text", "points", "champion"]]
        driver_official = stats.for_system(ds.OFFICIAL).set_index(["year", "driverId"])[
            ["position", "position_text", "points", "champion"]]
        people = drivers_frame.set_index("driverId")
        line = _lineups(data, team_standings)
        line = line[line["constructorId"] == team_id]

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

            crew = [_driver_line(r, people, standing, driver_official)
                    for _, r in line[line["year"] == year].iterrows()]
            # The two busiest drivers are the line-up; the higher championship finisher leads.
            lead = sorted(crew[:2], key=lambda d: (d["position"] is None, d["position"] or 0))
            row["drivers"] = lead + crew[2:]
            seasons.append(row)

        career = cs.career_totals(mine)
        career_row = _rows(career)[0]
        career_official = cs.career_totals(official[official["constructorId"] == team_id])
        career_row["official_points"] = _plain(career_official["points"].iloc[0])
        career_row["official_titles"] = _plain(career_official["titles"].iloc[0])

        # Drivers' titles won in this team's car (their main team that season).
        title_rows = driver_rows[(driver_rows["champion"] == 1) & (driver_rows["primary_constructorId"] == team_id)]
        career_row["driver_titles"] = int(len(title_rows))

        roster = line.groupby("driverId", as_index=False).agg(
            starts=("starts", "sum"), entries=("entries", "sum"), wins=("wins", "sum"),
            first_year=("year", "min"), last_year=("year", "max"), seasons=("year", "nunique"),
        ).sort_values(["starts", "first_year"], ascending=[False, True])
        titles_by_driver = title_rows.groupby("driverId")["year"].apply(list)
        drivers = [{
            "ref": people.loc[r["driverId"], "driverRef"],
            "name": f"{people.loc[r['driverId'], 'forename']} {people.loc[r['driverId'], 'surname']}",
            "starts": int(r["starts"]), "entries": int(r["entries"]), "wins": int(r["wins"]),
            "seasons": int(r["seasons"]), "first_year": int(r["first_year"]), "last_year": int(r["last_year"]),
            "titles": [int(y) for y in titles_by_driver.get(r["driverId"], [])],
        } for _, r in roster.iterrows()]

        return {
            "constructor": _bio(team),
            "system": system,
            "system_name": _system_name(system),
            "systems": _systems(),
            "seasons": seasons,
            "career": career_row,
            "drivers": drivers,
            "first_championship": cs.FIRST_CHAMPIONSHIP,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Error building constructor profile for {ref}: {exc}")
        raise HTTPException(status_code=500, detail="Internal server error")


# ---------------------------------------------------------------------------
# Race log
# ---------------------------------------------------------------------------


@router.get("/api/constructor/{ref}/season/{year}")
async def constructor_season_log(
    ref: str,
    year: int,
    system: str = SYSTEM_QUERY,
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
):
    """Every race of one season for one team, each of its cars side by side."""
    _check_system(system)
    results, races, drivers_frame, _, constructors, _ = data
    team = _find_constructor(constructors, ref)
    team_id = int(team["constructorId"])

    season_races = races[races["year"] == year]
    season = results[results["raceId"].isin(season_races["raceId"])]
    if system != ds.OFFICIAL:
        season = scoring.adjust_points(season, scoring.resolve_points_system(system), races=races)
    mine = season[season["constructorId"] == team_id]
    if mine.empty:
        raise HTTPException(status_code=404, detail=f"No races for '{ref}' in {year}")

    people = drivers_frame.set_index("driverId")
    race_info = season_races.set_index("raceId")
    log = []
    for race_id, cars in mine.groupby("raceId"):
        race = race_info.loc[race_id]
        cars = cars.sort_values("positionOrder")
        points_column = "adjusted_points" if system != ds.OFFICIAL else "points"
        log.append({
            "raceId": int(race_id),
            "round": int(race["round"]),
            "name": race["name"],
            "cars": [{
                "ref": people.loc[car["driverId"], "driverRef"],
                "surname": people.loc[car["driverId"], "surname"],
                "grid": _plain(car["grid"]),
                "result": str(car["positionText"]).strip(),
                "fastest_lap": bool(pd.to_numeric(car.get("rank"), errors="coerce") == 1),
                "points": _plain(car[points_column]),
            } for _, car in cars.iterrows()],
            "points": _plain(pd.to_numeric(cars[points_column], errors="coerce").fillna(0).sum()),
        })
    log.sort(key=lambda r: r["round"])
    return {"year": year, "system": system, "races": log}
