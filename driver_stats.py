"""Career and season statistics per driver, for the Drivers section.

Pure pandas over the six seed frames, no app imports -- the same contract as
``scoring.py``, so it can be tested without booting FastAPI.

Everything here is computed **one season at a time**. History does not change,
so the app stores each (system, season) block once and only recomputes a block
whose input data or rules changed (see ``driver_stats_store.py``). That is what
:func:`season_fingerprint` is for.

Two kinds of numbers come out of here:

* **Race facts** -- starts, wins, podiums, grid slots, retirements. These are the
  same under every points system.
* **Points facts** -- season points, championship position, titles. These depend
  on the system. ``official`` means as the FIA awarded them (final-round
  ``driver_standings``, which already include sprints and pre-1991 dropped
  scores); every other key is a system from ``scoring.NAMED_POINTS_SYSTEMS``
  applied to the race results.
"""

from __future__ import annotations

import hashlib
from datetime import date
from typing import Optional

import pandas as pd

import scoring

# Bump when the meaning of any stored column changes: every season of every
# system is then recomputed on the next request.
STATS_VERSION = 2

OFFICIAL = "official"
SYSTEMS: tuple[str, ...] = (OFFICIAL, *scoring.NAMED_POINTS_SYSTEMS)

# positionText codes. F = failed to qualify, W = withdrawn: entered, never started.
NON_STARTER_CODES = {"F", "W"}
# R = retired, N = not classified, D = disqualified, E = excluded.
DNF_CODES = {"R", "N", "D", "E"}

# The Indianapolis 500 counted for the championship from 1950 to 1960, but its
# "constructors" are chassis builders with a dozen unrelated cars each.
NOT_TEAM_RACES = {"Indianapolis 500"}
MAX_CARS_PER_TEAM = 4

# Same depth as scoring's FIA countback.
_COUNTBACK_DEPTH = 10

# A rate is meaningless over a handful of races.
MIN_STARTS_FOR_RATES = 50
MIN_RACES_FOR_TEAMMATE_RATE = 30
MIN_STARTS_FOR_SEASON_RATE = 8
LEADERBOARD_SIZE = 10

SEASON_COLUMNS = [
    "system", "year", "driverId", "teams", "primary_constructorId", "entries", "starts",
    "wins", "podiums", "poles", "front_rows", "top10s", "dnfs", "fastest_laps", "laps",
    "avg_grid", "avg_finish", "best_finish", "points", "position", "position_text",
    "champion", "team_points_share", "rounds",
]

BATTLE_COLUMNS = [
    "year", "driverId", "teammateId", "constructorId", "races", "ahead",
    "both_classified", "ahead_classified", "grid_races", "grid_ahead",
]


# ---------------------------------------------------------------------------
# Is the season over?
# ---------------------------------------------------------------------------


def complete_seasons(races: pd.DataFrame, scored: pd.DataFrame, seasons: Optional[pd.DataFrame] = None,
                     today: Optional[date] = None) -> set[int]:
    """The years whose championship is decided; only these have a champion.

    Every race listed for the year must appear in ``scored`` (results, or
    standings), because a calendar can list rounds that have not been run. That
    is not enough on its own: scripts/import_jolpica.py only lists rounds that
    have results, so it records the length of the calendar in ``seasons.rounds``
    and that many rounds must be there. Where no length is recorded (the 1950-2024
    archive, or a season imported before the column existed) the data cannot
    tell, and the season counts as over once its calendar year is.
    """
    today = today or date.today()
    raced = races["raceId"].isin(scored["raceId"]).groupby(races["year"]).agg(["all", "size"])
    planned = {}
    if seasons is not None and "rounds" in seasons.columns:
        planned = pd.to_numeric(seasons.set_index("year")["rounds"], errors="coerce").dropna().to_dict()
    return {
        int(year) for year, row in raced.iterrows()
        if row["all"] and (row["size"] >= planned[year] if year in planned else year < today.year)
    }


# ---------------------------------------------------------------------------
# Fingerprints
# ---------------------------------------------------------------------------


def _row_hashes(frame: pd.DataFrame) -> pd.Series:
    """A stable 64-bit hash per row, independent of column order and dtype."""
    ordered = frame.reindex(sorted(frame.columns), axis=1).astype("string")
    return pd.util.hash_pandas_object(ordered, index=False)


def season_digests(results: pd.DataFrame, races: pd.DataFrame, standings: pd.DataFrame) -> dict[int, str]:
    """A digest of each season's data: its races, results and standings rows.

    Every row is hashed once and the hashes are summed per season, so the
    digest of a season does not depend on row order or on any other season.
    Importing 2027 leaves the 1950-2026 digests exactly as they were.
    """
    year_of = races.set_index("raceId")["year"]
    parts = []
    for name, frame in (("races", races), ("results", results), ("standings", standings)):
        hashes = _row_hashes(frame)
        years = frame["raceId"].map(year_of)
        # uint64 sums wrap rather than overflow, which is what a hash combine wants.
        summed = hashes.groupby(years.values).sum()
        parts.append(summed.rename(name))
    table = pd.concat(parts, axis=1).fillna(0).astype("uint64")
    return {
        int(year): hashlib.sha1(row.values.tobytes()).hexdigest()
        for year, row in table.iterrows()
    }


def season_fingerprint(system: str, year: int, data_digest: str, complete: bool = True) -> str:
    """What one stored (system, season) block was computed from.

    The season's data digest, whether the season is over, the system's rules and
    ``STATS_VERSION``: if any of them change, that block -- and only that block -- is recomputed.
    """
    rules = scoring.resolve_points_system(system) if system != OFFICIAL else OFFICIAL
    key = f"v{STATS_VERSION}|{system}|{rules!r}|{year}|{data_digest}|{complete}"
    return hashlib.sha1(key.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Season rows
# ---------------------------------------------------------------------------


def _position_text(results: pd.DataFrame) -> pd.Series:
    return results["positionText"].astype("string").str.strip()


def started(results: pd.DataFrame) -> pd.Series:
    """True for entries that took the start.

    Non-qualifiers and withdrawals are entries, not starts. A grid slot of 0
    with no laps completed is a non-start as well (older seasons record
    did-not-start that way); a pit-lane start has grid 0 but completes laps.
    """
    text = _position_text(results)
    grid = pd.to_numeric(results["grid"], errors="coerce").fillna(0)
    laps = pd.to_numeric(results["laps"], errors="coerce").fillna(0)
    return ~text.isin(NON_STARTER_CODES) & ~((grid == 0) & (laps == 0))


def _final_round_race_ids(races: pd.DataFrame) -> pd.Series:
    """raceId of the last round of each season, indexed by year."""
    return races.sort_values("round").groupby("year")["raceId"].last()


def _season_results(results: pd.DataFrame, races: pd.DataFrame, years) -> pd.DataFrame:
    """Result rows of ``years`` with ``year`` and ``round`` joined on, in race order."""
    wanted = races[races["year"].isin(list(years))][["raceId", "year", "round"]]
    season = results.merge(wanted, on="raceId", how="inner")
    return season.sort_values(["year", "round", "positionOrder"]).reset_index(drop=True)


def _points_and_positions(
    system: str, season: pd.DataFrame, races: pd.DataFrame, standings: pd.DataFrame
) -> tuple[pd.DataFrame, pd.Series]:
    """Season points and championship position per (year, driverId), plus race-level points.

    Returns (table with year/driverId/points/position/position_text, race-level
    points aligned with ``season``'s index).
    """
    years = season["year"].unique()
    if system == OFFICIAL:
        race_points = pd.to_numeric(season["points"], errors="coerce").fillna(0.0)
        finals = _final_round_race_ids(races[races["year"].isin(years)])
        final = standings.merge(
            pd.DataFrame({"year": finals.index, "raceId": finals.values}), on="raceId"
        )
        table = pd.DataFrame({
            "year": final["year"].astype(int),
            "driverId": final["driverId"].astype(int),
            "points": pd.to_numeric(final["points"], errors="coerce").fillna(0.0),
            "position": pd.to_numeric(final["position"], errors="coerce"),
            "position_text": final["positionText"].astype("string"),
        })
        return table, race_points

    rules = scoring.resolve_points_system(system)
    if rules is None:
        raise KeyError(f"unknown points system {system!r}")
    scored = scoring.adjust_points(season, rules, races=races)
    race_points = scored["adjusted_points"]

    # FIA countback (wins, then seconds, ... down to P10) as one crosstab rather
    # than scoring._countback_table's ten merges: this runs for every season of
    # every system when the store is first built.
    keys = ["year", "driverId"]
    totals = scored.groupby(keys)["adjusted_points"].sum().to_frame()
    finish = scoring.classified_position(scored).astype(float)
    placed = finish.between(1, 10)
    places = pd.crosstab(
        [scored.loc[placed, "year"], scored.loc[placed, "driverId"]], finish[placed].astype(int)
    )
    places = places.reindex(columns=range(1, _COUNTBACK_DEPTH + 1), fill_value=0)
    places.columns = [f"_p{p}" for p in places.columns]
    totals = totals.join(places).fillna(0).reset_index()
    countback = list(places.columns)
    totals = totals.sort_values(
        ["year", "adjusted_points", *countback, "driverId"],
        ascending=[True, False, *([False] * len(countback)), True],
    ).reset_index(drop=True)
    table = pd.DataFrame({
        "year": totals["year"].astype(int),
        "driverId": totals["driverId"].astype(int),
        "points": totals["adjusted_points"].astype(float),
        "position": (totals.groupby("year").cumcount() + 1).astype(float),
    })
    table["position_text"] = table["position"].astype(int).astype("string")
    return table, race_points


def driver_seasons(
    system: str,
    years,
    results: pd.DataFrame,
    races: pd.DataFrame,
    constructors: pd.DataFrame,
    standings: pd.DataFrame,
    seasons: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """One row per driver per season in ``years`` (an int or an iterable), under ``system``.

    ``champion`` is only set for seasons that are over (:func:`complete_seasons`);
    ``position`` is the championship position after the latest round either way.

    All the requested seasons are computed in one vectorised pass; each season's
    rows depend only on that season's data, so the result is the same as
    computing them one at a time.
    """
    years = [int(years)] if isinstance(years, (int,)) or hasattr(years, "item") else [int(y) for y in years]
    season = _season_results(results, races, years)
    if season.empty:
        return pd.DataFrame(columns=SEASON_COLUMNS)

    text = _position_text(season)
    finish = scoring.classified_position(season).astype(float)
    grid = pd.to_numeric(season["grid"], errors="coerce")
    is_start = started(season)
    table, race_points = _points_and_positions(system, season, races, standings)

    frame = pd.DataFrame({
        "year": season["year"].astype(int),
        "driverId": season["driverId"].astype(int),
        "constructorId": season["constructorId"].astype(int),
        "entry": 1,
        "start": is_start.astype(int),
        "win": (finish == 1).astype(int),
        "podium": (finish <= 3).astype(int),
        "pole": (grid == 1).astype(int),
        "front_row": grid.between(1, 2).astype(int),
        "top10": (finish <= 10).astype(int),
        "dnf": (is_start & text.isin(DNF_CODES)).astype(int),
        "fastest_lap": (pd.to_numeric(season["rank"], errors="coerce") == 1).astype(int),
        "laps": pd.to_numeric(season["laps"], errors="coerce").fillna(0).astype(int),
        "grid": grid.where(grid > 0),
        "finish": finish,
        "race_points": race_points.astype(float).values,
    })

    keys = ["year", "driverId"]
    out = frame.groupby(keys).agg(
        entries=("entry", "sum"), starts=("start", "sum"), wins=("win", "sum"),
        podiums=("podium", "sum"), poles=("pole", "sum"), front_rows=("front_row", "sum"),
        top10s=("top10", "sum"), dnfs=("dnf", "sum"), fastest_laps=("fastest_lap", "sum"),
        laps=("laps", "sum"), avg_grid=("grid", "mean"), avg_finish=("finish", "mean"),
        best_finish=("finish", "min"), race_points=("race_points", "sum"),
    ).reset_index()

    # Teams in the order the driver first raced for them; the primary one is
    # where they made the most entries.
    names = constructors.set_index("constructorId")["name"]
    teams = (
        frame.drop_duplicates(keys + ["constructorId"])
        .assign(name=lambda f: f["constructorId"].map(names).fillna("?"))
        .groupby(keys)["name"].agg(" / ".join).rename("teams")
    )
    per_team = frame.groupby(keys + ["constructorId"]).size().reset_index(name="n")
    primary = (
        per_team.sort_values(keys + ["n"], ascending=[True, True, False])
        .drop_duplicates(keys).set_index(keys)["constructorId"].rename("primary_constructorId")
    )

    # Share of the points scored by every car of the teams the driver drove for.
    team_points = frame.groupby(["year", "constructorId"])["race_points"].sum().rename("team_points")
    pool = per_team.join(team_points, on=["year", "constructorId"]).groupby(keys)["team_points"].sum().rename("pool")

    out = out.join(teams, on=keys).join(primary, on=keys).join(pool, on=keys)
    out["team_points_share"] = (out["race_points"] / out["pool"]).where(out["pool"] > 0)

    out = out.merge(table, on=keys, how="left")
    # A driver who only entered rounds the standings ignore (an Indy 500 entrant,
    # say) still has race points under a rescoring and none under official.
    out["points"] = out["points"].fillna(out["race_points"] if system != OFFICIAL else 0.0)
    decided = out["year"].isin(complete_seasons(races, results, seasons))
    out["champion"] = ((out["position"] == 1) & decided).astype(int)
    out["system"] = system
    out["rounds"] = out["year"].map(races.groupby("year").size()).astype(int)
    out["avg_grid"] = out["avg_grid"].round(2)
    out["avg_finish"] = out["avg_finish"].round(2)
    out["team_points_share"] = out["team_points_share"].round(4)
    return (
        out[SEASON_COLUMNS]
        .sort_values(["year", "position", "driverId"], na_position="last")
        .reset_index(drop=True)
    )


# ---------------------------------------------------------------------------
# Teammate battles (system independent)
# ---------------------------------------------------------------------------


def teammate_battles(years, results: pd.DataFrame, races: pd.DataFrame) -> pd.DataFrame:
    """Per (season, driver, teammate, team): who finished and started ahead.

    ``ahead`` compares ``positionOrder`` over every race both started -- Ergast
    orders retirements by distance covered, so it is defined for every pair.
    ``ahead_classified`` only counts races both were classified in. The grid
    battle skips pit-lane starts (grid 0).
    """
    years = [int(years)] if isinstance(years, (int,)) or hasattr(years, "item") else [int(y) for y in years]
    team_races = races[~races["name"].isin(NOT_TEAM_RACES)]
    season = _season_results(results, team_races, years)
    season = season[started(season)]
    # A "team" running five cars in one race is a chassis maker supplying
    # privateers (1950s Maserati, Cooper), not a pair of teammates.
    cars_per_team = season.groupby(["raceId", "constructorId"])["driverId"].transform("size")
    season = season[cars_per_team <= MAX_CARS_PER_TEAM]
    if season.empty:
        return pd.DataFrame(columns=BATTLE_COLUMNS)

    cars = pd.DataFrame({
        "year": season["year"].astype(int),
        "raceId": season["raceId"].astype(int),
        "constructorId": season["constructorId"].astype(int),
        "driverId": season["driverId"].astype(int),
        "order": pd.to_numeric(season["positionOrder"], errors="coerce"),
        "classified": scoring.classified_position(season).notna(),
        "grid": pd.to_numeric(season["grid"], errors="coerce"),
    })
    pairs = cars.merge(cars.drop(columns="year"), on=["raceId", "constructorId"], suffixes=("", "_mate"))
    pairs = pairs[pairs["driverId"] != pairs["driverId_mate"]]
    if pairs.empty:
        return pd.DataFrame(columns=BATTLE_COLUMNS)

    both = pairs["classified"] & pairs["classified_mate"]
    on_grid = (pairs["grid"] > 0) & (pairs["grid_mate"] > 0)
    pairs = pairs.assign(
        races=1,
        ahead=(pairs["order"] < pairs["order_mate"]).astype(int),
        both_classified=both.astype(int),
        ahead_classified=(both & (pairs["order"] < pairs["order_mate"])).astype(int),
        grid_races=on_grid.astype(int),
        grid_ahead=(on_grid & (pairs["grid"] < pairs["grid_mate"])).astype(int),
    ).rename(columns={"driverId_mate": "teammateId"})

    out = pairs.groupby(["year", "driverId", "teammateId", "constructorId"], as_index=False)[
        ["races", "ahead", "both_classified", "ahead_classified", "grid_races", "grid_ahead"]
    ].sum()
    return out[BATTLE_COLUMNS].sort_values(["year", "driverId", "teammateId"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Career roll-ups and records
# ---------------------------------------------------------------------------

_SUMMED = ["entries", "starts", "wins", "podiums", "poles", "front_rows", "top10s", "dnfs",
           "fastest_laps", "laps", "points", "champion"]


def career_totals(season_rows: pd.DataFrame) -> pd.DataFrame:
    """Sum a driver's season rows for one system into a career line."""
    if season_rows.empty:
        return pd.DataFrame(columns=["driverId", *_SUMMED, "seasons", "first_year", "last_year"])
    # Leading an unfinished season is not a first place in the championship.
    undecided = (season_rows["position"] == 1) & (season_rows["champion"] != 1)
    season_rows = season_rows.assign(_final_position=season_rows["position"].mask(undecided))
    out = season_rows.groupby("driverId", as_index=False).agg(
        **{col: (col, "sum") for col in _SUMMED},
        seasons=("year", "nunique"), first_year=("year", "min"), last_year=("year", "max"),
        best_finish=("best_finish", "min"),
        best_position=("_final_position", "min"),
    )
    out = out.rename(columns={"champion": "titles"})
    starts = out["starts"].where(out["starts"] > 0)
    out["win_rate"] = (out["wins"] / starts).round(4)
    out["podium_rate"] = (out["podiums"] / starts).round(4)
    out["points_per_start"] = (out["points"] / starts).round(3)
    return out


def career_battles(battles: pd.DataFrame) -> pd.DataFrame:
    """A driver's teammate record over a whole career, all teammates pooled."""
    if battles.empty:
        return pd.DataFrame(columns=["driverId", "races", "ahead", "grid_races", "grid_ahead"])
    out = battles.groupby("driverId", as_index=False)[
        ["races", "ahead", "both_classified", "ahead_classified", "grid_races", "grid_ahead"]
    ].sum()
    out["ahead_rate"] = (out["ahead"] / out["races"].where(out["races"] > 0)).round(4)
    out["grid_rate"] = (out["grid_ahead"] / out["grid_races"].where(out["grid_races"] > 0)).round(4)
    return out


def _board(frame: pd.DataFrame, column: str, *, extra: Optional[str] = None, ascending: bool = False,
           size: int = LEADERBOARD_SIZE) -> list[dict]:
    """Top ``size`` rows by ``column``, ties sharing a rank and all kept at the cut."""
    ranked = frame.dropna(subset=[column])
    ranked = ranked[ranked[column] > 0] if not ascending else ranked
    if ranked.empty:
        return []
    ranked = ranked.sort_values([column, "driverId"], ascending=[ascending, True])
    ranked = ranked.assign(rank=ranked[column].rank(method="min", ascending=ascending).astype(int))
    cutoff = ranked["rank"].iloc[min(size, len(ranked)) - 1]
    ranked = ranked[ranked["rank"] <= cutoff]
    rows = []
    for _, row in ranked.iterrows():
        item = {"rank": int(row["rank"]), "driverId": int(row["driverId"]), "value": _plain(row[column])}
        if extra:
            item["extra"] = _plain(row[extra])
        rows.append(item)
    return rows


def _plain(value):
    if pd.isna(value):
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def records(season_rows: pd.DataFrame, battles: pd.DataFrame, streak_table: pd.DataFrame) -> list[dict]:
    """Every leaderboard on the Drivers landing page, for one system's season rows."""
    career = career_totals(season_rows)
    seasoned = career[career["starts"] >= MIN_STARTS_FOR_RATES]

    season = season_rows.copy()
    season["win_rate"] = (season["wins"] / season["starts"].where(season["starts"] >= MIN_STARTS_FOR_SEASON_RATE)).round(4)

    # Title margin: the champion's points minus the runner-up's, per year.
    ranked = season.dropna(subset=["position"]).sort_values(["year", "position"])
    runner_up = ranked[ranked["position"] == 2].set_index("year")["points"]
    champions = ranked[ranked["champion"] == 1].copy()
    champions["margin"] = champions["points"] - champions["year"].map(runner_up)

    mates = career_battles(battles)
    mates = mates[mates["races"] >= MIN_RACES_FOR_TEAMMATE_RATE]

    boards = [
        ("titles", "career", "Championships", career, "titles", None, "count"),
        ("points", "career", "Career points", career, "points", None, "points"),
        ("wins", "career", "Race wins", career, "wins", None, "count"),
        ("podiums", "career", "Podiums", career, "podiums", None, "count"),
        ("poles", "career", "Pole positions", career, "poles", None, "count"),
        ("fastest_laps", "career", "Fastest laps", career, "fastest_laps", None, "count"),
        ("starts", "career", "Starts", career, "starts", None, "count"),
        ("seasons", "career", "Seasons", career, "seasons", None, "count"),
        ("win_rate", "career", f"Win rate (≥{MIN_STARTS_FOR_RATES} starts)", seasoned, "win_rate", "starts", "percent"),
        ("podium_rate", "career", f"Podium rate (≥{MIN_STARTS_FOR_RATES} starts)", seasoned, "podium_rate", "starts", "percent"),
        ("points_per_start", "career", f"Points per start (≥{MIN_STARTS_FOR_RATES} starts)", seasoned, "points_per_start", "starts", "points"),
        ("season_points", "season", "Points in a season", season, "points", "year", "points"),
        ("season_wins", "season", "Wins in a season", season, "wins", "year", "count"),
        ("season_win_rate", "season", f"Win rate in a season (≥{MIN_STARTS_FOR_SEASON_RATE} starts)", season, "win_rate", "year", "percent"),
        ("title_margin", "season", "Biggest title margin", champions, "margin", "year", "points"),
        ("teammate_rate", "teammates", f"Beat teammate in the race (≥{MIN_RACES_FOR_TEAMMATE_RATE} races)", mates, "ahead_rate", "races", "percent"),
        ("teammate_grid_rate", "teammates", f"Out-qualified teammate (≥{MIN_RACES_FOR_TEAMMATE_RATE} races)", mates, "grid_rate", "grid_races", "percent"),
    ]
    out = [
        {"key": key, "group": group, "title": title, "unit": unit,
         "rows": _board(frame, column, extra=extra)}
        for key, group, title, frame, column, extra, unit in boards
    ]
    for key, title in (("win_streak", "Consecutive wins"), ("podium_streak", "Consecutive podiums"),
                       ("points_streak", "Consecutive points finishes")):
        out.append({"key": key, "group": "streaks", "title": title, "unit": "count",
                    "rows": _board(streak_table, key, extra=f"{key}_from")})
    return out


# ---------------------------------------------------------------------------
# Streaks (official race results, every season at once)
# ---------------------------------------------------------------------------


def streaks(results: pd.DataFrame, races: pd.DataFrame) -> pd.DataFrame:
    """Longest run of consecutive starts ending in a win / podium / official points.

    A run only counts the driver's own starts, so a race they missed does not
    break it -- the usual convention for these records.
    """
    starts = results[started(results)].copy()
    order = races.set_index("raceId")[["year", "round"]]
    starts = starts.join(order, on="raceId").sort_values(["driverId", "year", "round"])
    finish = scoring.classified_position(starts).astype(float)
    flags = {
        "win_streak": finish == 1,
        "podium_streak": finish <= 3,
        "points_streak": pd.to_numeric(starts["points"], errors="coerce").fillna(0) > 0,
    }
    out = pd.DataFrame({"driverId": sorted(starts["driverId"].astype(int).unique())})
    for key, flag in flags.items():
        frame = pd.DataFrame({"driverId": starts["driverId"].astype(int).values,
                              "year": starts["year"].values, "hit": flag.fillna(False).values})
        # A new run starts whenever the flag or the driver changes.
        run_id = ((frame["hit"] != frame["hit"].shift()) | (frame["driverId"] != frame["driverId"].shift())).cumsum()
        runs = frame[frame["hit"]].groupby(run_id[frame["hit"]]).agg(
            driverId=("driverId", "first"), length=("hit", "size"), start_year=("year", "first"))
        best = runs.sort_values(["length", "start_year"], ascending=[False, True]).drop_duplicates("driverId")
        out = out.merge(best.rename(columns={"length": key, "start_year": f"{key}_from"}), on="driverId", how="left")
        out[key] = out[key].fillna(0).astype(int)
    return out
