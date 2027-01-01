"""Season and all-time statistics per constructor, for the Constructors section.

Pure pandas over the seed frames, no app imports -- the same contract as
``driver_stats.py``.

Two kinds of numbers come out of here, as for drivers:

* **Race facts** -- races entered, wins, podiums, poles, one-twos. The same
  under every points system. A podium is counted per car, so a one-two-three
  is three podiums.
* **Points facts** -- season points, constructors' championship position,
  titles. ``official`` reads the final-round ``constructor_standings`` (the
  championship began in 1958; before 1979 only a team's best car scored, and
  exclusions such as McLaren's in 2007 are already applied). Any other system
  is a key of ``scoring.NAMED_POINTS_SYSTEMS``, and a rescoring counts **every
  car's** points in every season, as the championship has since 1979.

Driver 1 and driver 2 are the two drivers who made the most starts for the team
that season, the one who finished higher in the drivers' championship first.
"""

from __future__ import annotations

from typing import Optional

import pandas as pd

import scoring
from driver_stats import NOT_TEAM_RACES, OFFICIAL, complete_seasons, started

FIRST_CHAMPIONSHIP = 1958
MIN_RACES_FOR_SEASON_RATE = 8
MIN_RACES_FOR_RATES = 50
LEADERBOARD_SIZE = 10

SEASON_COLUMNS = [
    "year", "constructorId", "races", "entries", "starts", "wins", "podiums", "poles",
    "front_rows", "one_twos", "dnfs", "best_finish", "race_points", "points", "position",
    "position_text", "champion", "rounds",
]


def _team_results(results: pd.DataFrame, races: pd.DataFrame) -> pd.DataFrame:
    """Result rows that belong to a team, with year/round/race name joined on."""
    info = races[["raceId", "year", "round", "name"]]
    rows = results.merge(info, on="raceId", how="inner")
    rows = rows[~rows["name"].isin(NOT_TEAM_RACES)]
    return rows.sort_values(["year", "round", "positionOrder"]).reset_index(drop=True)


def _official_table(races: pd.DataFrame, team_standings: pd.DataFrame) -> pd.DataFrame:
    """Final-round constructors' standings per (year, constructorId)."""
    columns = ["year", "constructorId", "points", "position", "position_text"]
    if team_standings is None or team_standings.empty:
        return pd.DataFrame(columns=columns)
    finals = races.sort_values("round").groupby("year")["raceId"].last()
    final = team_standings.merge(pd.DataFrame({"year": finals.index, "raceId": finals.values}), on="raceId")
    return pd.DataFrame({
        "year": final["year"].astype(int),
        "constructorId": final["constructorId"].astype(int),
        "points": pd.to_numeric(final["points"], errors="coerce").fillna(0.0),
        "position": pd.to_numeric(final["position"], errors="coerce"),
        "position_text": final["positionText"].astype("string"),
    })


def _rescored_table(rows: pd.DataFrame, race_points: pd.Series) -> pd.DataFrame:
    """Every car's points summed per team, ranked with an FIA-style countback."""
    scored = rows.assign(race_points=race_points.values)
    finish = scoring.classified_position(scored).astype(float)
    keys = ["year", "constructorId"]
    totals = scored.groupby(keys)["race_points"].sum().to_frame("points")
    placed = finish.between(1, 10)
    places = pd.crosstab([scored.loc[placed, "year"], scored.loc[placed, "constructorId"]],
                         finish[placed].astype(int))
    places = places.reindex(columns=range(1, 11), fill_value=0)
    places.columns = [f"_p{p}" for p in places.columns]
    totals = totals.join(places).fillna(0).reset_index()
    countback = list(places.columns)
    totals = totals.sort_values(
        ["year", "points", *countback, "constructorId"],
        ascending=[True, False, *([False] * len(countback)), True],
    )
    totals["position"] = (totals.groupby("year").cumcount() + 1).astype(float)
    totals["position_text"] = totals["position"].astype(int).astype("string")
    return totals[["year", "constructorId", "points", "position", "position_text"]]


def constructor_seasons(
    system: str,
    results: pd.DataFrame,
    races: pd.DataFrame,
    team_standings: Optional[pd.DataFrame],
    seasons: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """One row per constructor per season, every season at once, under ``system``.

    As for drivers, only a season that is over has a champion.
    """
    rows = _team_results(results, races)
    if rows.empty:
        return pd.DataFrame(columns=SEASON_COLUMNS)

    if system == OFFICIAL:
        race_points = pd.to_numeric(rows["points"], errors="coerce").fillna(0.0)
        table = _official_table(races, team_standings)
    else:
        rules = scoring.resolve_points_system(system)
        if rules is None:
            raise KeyError(f"unknown points system {system!r}")
        race_points = scoring.adjust_points(rows, rules, races=races)["adjusted_points"].astype(float)
        table = _rescored_table(rows, race_points)

    finish = scoring.classified_position(rows).astype(float)
    grid = pd.to_numeric(rows["grid"], errors="coerce")
    text = rows["positionText"].astype("string").str.strip()
    is_start = started(rows)
    frame = pd.DataFrame({
        "year": rows["year"].astype(int),
        "constructorId": rows["constructorId"].astype(int),
        "raceId": rows["raceId"].astype(int),
        "entry": 1,
        "start": is_start.astype(int),
        "win": (finish == 1).astype(int),
        "second": (finish == 2).astype(int),
        "podium": (finish <= 3).astype(int),
        "pole": (grid == 1).astype(int),
        "front_row": grid.between(1, 2).astype(int),
        "dnf": (is_start & text.isin({"R", "N", "D", "E"})).astype(int),
        "finish": finish,
        "race_points": race_points.values,
    })

    # A one-two is a race where the team's cars finished first and second.
    per_race = frame.groupby(["year", "constructorId", "raceId"])[["win", "second"]].max()
    one_twos = ((per_race["win"] == 1) & (per_race["second"] == 1)).groupby(level=[0, 1]).sum().rename("one_twos")

    keys = ["year", "constructorId"]
    out = frame.groupby(keys).agg(
        races=("raceId", "nunique"), entries=("entry", "sum"), starts=("start", "sum"),
        wins=("win", "sum"), podiums=("podium", "sum"), poles=("pole", "sum"),
        front_rows=("front_row", "sum"), dnfs=("dnf", "sum"), best_finish=("finish", "min"),
        race_points=("race_points", "sum"),
    ).join(one_twos).reset_index()

    out = out.merge(table, on=keys, how="left")
    if system == OFFICIAL:
        # No constructors' championship before 1958: no points, no position.
        out.loc[out["year"] < FIRST_CHAMPIONSHIP, ["points", "position", "position_text"]] = pd.NA
    out["points"] = pd.to_numeric(out["points"], errors="coerce")
    out["position"] = pd.to_numeric(out["position"], errors="coerce")
    decided = out["year"].isin(complete_seasons(races, results, seasons))
    out["champion"] = ((out["position"] == 1) & decided).astype(int)
    out["rounds"] = out["year"].map(races.groupby("year").size()).astype(int)
    out["one_twos"] = out["one_twos"].fillna(0).astype(int)
    return (
        out[SEASON_COLUMNS]
        .sort_values(["year", "position", "constructorId"], na_position="last")
        .reset_index(drop=True)
    )


def lineups(results: pd.DataFrame, races: pd.DataFrame) -> pd.DataFrame:
    """Starts and best result per (year, constructorId, driverId), busiest driver first."""
    rows = _team_results(results, races)
    rows = rows.assign(
        start=started(rows).astype(int),
        win=(scoring.classified_position(rows).astype(float) == 1).astype(int),
    )
    out = rows.groupby(["year", "constructorId", "driverId"], as_index=False).agg(
        entries=("raceId", "nunique"), starts=("start", "sum"), wins=("win", "sum"),
        first_round=("round", "min"),
    )
    return out.sort_values(["year", "constructorId", "starts", "entries", "first_round"],
                           ascending=[True, True, False, False, True]).reset_index(drop=True)


_SUMMED = ["races", "entries", "starts", "wins", "podiums", "poles", "front_rows", "one_twos", "dnfs",
           "points", "champion"]


def career_totals(season_rows: pd.DataFrame) -> pd.DataFrame:
    """Sum a team's season rows into an all-time line."""
    if season_rows.empty:
        return pd.DataFrame(columns=["constructorId", *_SUMMED, "seasons", "first_year", "last_year"])
    # Leading an unfinished season is not a first place in the championship.
    undecided = (season_rows["position"] == 1) & (season_rows["champion"] != 1)
    season_rows = season_rows.assign(_final_position=season_rows["position"].mask(undecided))
    out = season_rows.groupby("constructorId", as_index=False).agg(
        **{col: (col, "sum") for col in _SUMMED},
        seasons=("year", "nunique"), first_year=("year", "min"), last_year=("year", "max"),
        best_position=("_final_position", "min"), best_finish=("best_finish", "min"),
    )
    out = out.rename(columns={"champion": "titles"})
    races = out["races"].where(out["races"] > 0)
    out["win_rate"] = (out["wins"] / races).round(4)
    out["pole_rate"] = (out["poles"] / races).round(4)
    return out


def _plain(value):
    if pd.isna(value):
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _board(frame: pd.DataFrame, column: str, *, extra: Optional[str] = None,
           size: int = LEADERBOARD_SIZE) -> list[dict]:
    """Top ``size`` rows by ``column``, ties sharing a rank and all kept at the cut."""
    ranked = frame.dropna(subset=[column])
    ranked = ranked[ranked[column] > 0]
    if ranked.empty:
        return []
    ranked = ranked.sort_values([column, "constructorId"], ascending=[False, True])
    ranked = ranked.assign(rank=ranked[column].rank(method="min", ascending=False).astype(int))
    cutoff = ranked["rank"].iloc[min(size, len(ranked)) - 1]
    rows = []
    for _, row in ranked[ranked["rank"] <= cutoff].iterrows():
        item = {"rank": int(row["rank"]), "constructorId": int(row["constructorId"]), "value": _plain(row[column])}
        if extra:
            item["extra"] = _plain(row[extra])
        rows.append(item)
    return rows


def records(season_rows: pd.DataFrame) -> list[dict]:
    """Every leaderboard on the Constructors landing page, for one system's season rows."""
    career = career_totals(season_rows)
    seasoned = career[career["races"] >= MIN_RACES_FOR_RATES]

    season = season_rows.copy()
    season["win_rate"] = (season["wins"] / season["races"].where(season["races"] >= MIN_RACES_FOR_SEASON_RATE)).round(4)

    ranked = season.dropna(subset=["position"])
    runner_up = ranked[ranked["position"] == 2].set_index("year")["points"]
    champions = ranked[ranked["champion"] == 1].copy()
    champions["margin"] = champions["points"] - champions["year"].map(runner_up)

    boards = [
        ("titles", "career", "Constructors' titles", career, "titles", None, "count"),
        ("wins", "career", "Race wins", career, "wins", None, "count"),
        ("poles", "career", "Pole positions", career, "poles", None, "count"),
        ("podiums", "career", "Podiums (per car)", career, "podiums", None, "count"),
        ("one_twos", "career", "One-two finishes", career, "one_twos", None, "count"),
        ("points", "career", "All-time points", career, "points", None, "points"),
        ("races", "career", "Races entered", career, "races", None, "count"),
        ("seasons", "career", "Seasons", career, "seasons", None, "count"),
        ("win_rate", "career", f"Win rate (≥{MIN_RACES_FOR_RATES} races)", seasoned, "win_rate", "races", "percent"),
        ("season_points", "season", "Points in a season", season, "points", "year", "points"),
        ("season_wins", "season", "Wins in a season", season, "wins", "year", "count"),
        ("season_win_rate", "season", f"Win rate in a season (≥{MIN_RACES_FOR_SEASON_RATE} races)",
         season, "win_rate", "year", "percent"),
        ("season_one_twos", "season", "One-twos in a season", season, "one_twos", "year", "count"),
        ("title_margin", "season", "Biggest title margin", champions, "margin", "year", "points"),
    ]
    return [
        {"key": key, "group": group, "title": title, "unit": unit, "rows": _board(frame, column, extra=extra)}
        for key, group, title, frame, column, extra, unit in boards
    ]
