"""Router for seasons, points systems, standings and what-if standings."""

import pandas as pd
from fastapi import APIRouter, HTTPException

import metrics
import driver_stats
import scoring
from charts import (
    create_constructors_cumulative_chart,
    create_cumulative_points_chart,
    create_points_distribution_chart,
    create_title_fight_chart,
    create_what_if_battle_chart,
)
from f1_data import DEFAULT_POINTS, DEFAULT_RULES, build_enriched_results, calculate_standings, load_data
from middleware import get_logger
from team_colors import team_color
from validators import StandingsRequest, WhatIfRequest

logger = get_logger("standings")


router = APIRouter(tags=["Standings & Scoring"])


@router.get("/api/seasons")
async def get_seasons():
    """Get all available seasons"""
    try:
        _, _, _, seasons, _, _ = load_data()
        season_list = seasons['year'].tolist()
        try:
            logger.debug(f"Seasons loaded: min={seasons['year'].min()}, max={seasons['year'].max()}, count={len(season_list)}")
        except Exception:
            logger.debug(f"Seasons loaded count={len(season_list)}")
        return {"seasons": season_list}
    except Exception as e:
        logger.exception(f"Error loading seasons: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

def _official_standings(season_year: int) -> pd.DataFrame:
    """The championship as the FIA actually scored it, from driver_standings.

    driver_standings carries a running table after every round; the row for
    the season's final round is the official result, dropped scores and all.
    Empty when the dataset has no standings for that season.
    """
    _, races, drivers, _, _, driver_standings = load_data()
    season_races = races[races['year'] == season_year]
    if season_races.empty:
        return pd.DataFrame(columns=['surname', 'forename', 'official_points', 'official_position'])
    last_race_id = season_races.sort_values('round')['raceId'].iloc[-1]
    final = driver_standings[driver_standings['raceId'] == last_race_id]
    final = final.merge(drivers[['driverId', 'surname', 'forename']], on='driverId')
    return final.rename(columns={'points': 'official_points', 'position': 'official_position'})[
        ['surname', 'forename', 'official_points', 'official_position']
    ]


def _season_complete(season_year: int) -> bool:
    """Whether the title is decided, or the standings are only the table so far."""
    results, races, _, seasons, _, _ = load_data()
    return season_year in driver_stats.complete_seasons(races, results, seasons)


def _season_result_counts(season_rows: pd.DataFrame) -> pd.DataFrame:
    """Wins and podiums per driver, counting classified finishes only."""
    place = scoring.classified_position(season_rows)
    counts = season_rows.assign(
        wins=(place == 1).fillna(False).astype(int),
        podiums=(place <= 3).fillna(False).astype(int),
    )
    return counts.groupby(['surname', 'forename'], as_index=False)[['wins', 'podiums']].sum()


def _race_winners(season_rows: pd.DataFrame) -> list:
    """One entry per round: who won it and for which team, in round order."""
    winners = season_rows[(scoring.classified_position(season_rows) == 1).fillna(False)]
    order_col = 'round' if 'round' in winners.columns else 'raceId'
    # Shared drives in the 1950s can put two drivers on the top step; keep one.
    winners = winners.sort_values(order_col).drop_duplicates(subset=['raceId'])
    return [
        {
            "round": int(row[order_col]) if order_col == 'round' else None,
            "raceId": int(row['raceId']),
            "race_name": row['name'],
            "forename": row['forename'],
            "surname": row['surname'],
            "constructor_name": row['constructor_name'],
            "team_color": team_color(row['constructor_name']),
        }
        for _, row in winners.iterrows()
    ]


def _with_real_result(standings: pd.DataFrame, season_rows: pd.DataFrame, season_year: int) -> pd.DataFrame:
    """Add the real result, wins, podiums and team colour to a standings frame.

    The page's whole point is the comparison, so each row carries what the
    driver actually scored and where they actually finished next to the
    recalculated numbers. JSON can't carry NaN, so missing values become None.
    """
    standings = standings.merge(_official_standings(season_year), on=['surname', 'forename'], how='left')
    standings = standings.merge(_season_result_counts(season_rows), on=['surname', 'forename'], how='left')
    standings['team_color'] = standings.get('constructor_name', pd.Series(dtype=object)).map(team_color)
    standings[['wins', 'podiums']] = standings[['wins', 'podiums']].fillna(0).astype(int)
    return standings.astype(object).where(standings.notna(), None)


@router.post("/api/calculate-standings")
async def calculate_standings_api(request: StandingsRequest):
    """Calculate standings for a given season with optional custom points system"""
    try:
        points_system = DEFAULT_POINTS if request.points_system is None else request.points_system

        # Everything from the points adjustment through the standings groupby is
        # the actual "calculate" work, timed as one unit and split by which points
        # system was applied -- a pre-1991 array touches 6 positions, the modern
        # one 10, and the charts downstream are excluded on purpose.
        with metrics.observe_points_calculation(request.points_system):
            adjusted_results_with_races = build_enriched_results(
                request.points_system, season=request.season_year
            )
            standings = calculate_standings(adjusted_results_with_races, request.season_year)

        # Determine primary constructor per driver in the selected season (mode by count of appearances)
        season_rows = adjusted_results_with_races[adjusted_results_with_races['year'] == request.season_year]
        if not season_rows.empty:
            constructor_mode = (
                season_rows
                .groupby(['surname', 'forename', 'constructor_name'], as_index=False)['raceId']
                .count()
                .sort_values(['surname', 'forename', 'raceId'], ascending=[True, True, False])
            )
            # Keep the first (most frequent) constructor per driver
            constructor_mode = constructor_mode.drop_duplicates(subset=['surname', 'forename'], keep='first')
            standings = pd.merge(
                standings,
                constructor_mode[['surname', 'forename', 'constructor_name']],
                on=['surname', 'forename'],
                how='left'
            )
        
        if standings.empty:
            raise HTTPException(status_code=404, detail=f"No data found for season {request.season_year}")

        standings = _with_real_result(standings, season_rows, request.season_year)
        race_winners = _race_winners(season_rows)

        # Create visualizations. The label is baked into every chart title and the
        # PDF, so it has to name what was actually applied -- comparing against the
        # resolved list made an explicitly-posted modern array read as "Custom".
        points_system_name = scoring.points_system_label(request.points_system)
        title_fight_chart = create_title_fight_chart(adjusted_results_with_races, request.season_year, points_system_name)
        cumulative_chart = create_cumulative_points_chart(
            adjusted_results_with_races, request.season_year, points_system_name, request.selected_driver_ids
        )
        distribution_chart = create_points_distribution_chart(standings, request.season_year, points_system_name)
        constructors_cumulative_chart = create_constructors_cumulative_chart(adjusted_results_with_races, request.season_year, points_system_name)
        return {
            "standings": standings.to_dict('records'),
            "season_complete": _season_complete(request.season_year),
            "title_fight_chart": title_fight_chart,
            "cumulative_chart": cumulative_chart,
            "distribution_chart": distribution_chart,
            "constructors_cumulative_chart": constructors_cumulative_chart,
            "race_winners": race_winners,
            "points_system": points_system,
            "points_system_name": points_system_name
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error calculating standings: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


def _names_at(rows: pd.DataFrame, place: int) -> dict:
    """raceId -> who finished in ``place``; drivers who shared the car are joined with ' / '."""
    at = rows[rows['position'] == place]
    return at.groupby('raceId')['full_driver_name'].agg(' / '.join).to_dict()


def _compute_what_if(season_year: int, excluded_driver_ids: list, rules, points_system_name: str):
    """Synchronous CPU-bound computation for the what-if scenario.

    Extracted from the async handler so it can be offloaded to a thread via
    asyncio.to_thread(), keeping the event loop unblocked.
    """
    results, races, drivers, seasons, constructors, driver_standings = load_data()

    season_races = races[races['year'] == season_year].copy()
    if season_races.empty:
        raise ValueError(f"NO_DATA:{season_year}")

    season_race_ids = season_races['raceId'].unique()
    season_results = results[results['raceId'].isin(season_race_ids)].copy()
    if season_results.empty:
        raise ValueError(f"NO_RESULTS:{season_year}")

    # Build a race metadata lookup (avoids repeated filtering in the per-race loop)
    race_cols = ['raceId', 'year', 'name']
    if 'round' in races.columns:
        race_cols.append('round')
    if 'date' in races.columns:
        race_cols.append('date')

    # 1. Baseline (Original) Standings & Results
    orig_adjusted = scoring.adjust_points(season_results.copy(), rules, races=races)
    orig_enriched = orig_adjusted.merge(
        drivers[['driverId', 'surname', 'forename']], on='driverId', how='left'
    ).merge(
        constructors[['constructorId', 'name']].rename(columns={'name': 'constructor_name'}),
        on='constructorId', how='left'
    ).merge(races[race_cols], on='raceId', how='left')

    orig_standings = scoring.calculate_standings(orig_enriched, season_year)

    # 2. What-If Promoted Results
    promoted_results = scoring.promote_positions(season_results, excluded_driver_ids)
    what_if_adjusted = scoring.adjust_points(promoted_results, rules, races=races)
    what_if_enriched = what_if_adjusted.merge(
        drivers[['driverId', 'surname', 'forename']], on='driverId', how='left'
    ).merge(
        constructors[['constructorId', 'name']].rename(columns={'name': 'constructor_name'}),
        on='constructorId', how='left'
    ).merge(races[race_cols], on='raceId', how='left')

    # 3. What-If Championship Standings
    what_if_standings = scoring.calculate_standings(what_if_enriched, season_year)
    if what_if_standings.empty:
        raise ValueError("NO_CLASSIFIED_DRIVERS")

    # Determine primary constructor per driver in what-if season
    season_rows = what_if_enriched[what_if_enriched['year'] == season_year]
    if not season_rows.empty:
        constructor_mode = (
            season_rows
            .groupby(['surname', 'forename', 'constructor_name'], as_index=False)['raceId']
            .count()
            .sort_values(['surname', 'forename', 'raceId'], ascending=[True, True, False])
            .drop_duplicates(subset=['surname', 'forename'], keep='first')
        )
        what_if_standings = what_if_standings.merge(
            constructor_mode[['surname', 'forename', 'constructor_name']],
            on=['surname', 'forename'], how='left'
        )

    # Map driverId back into standings for easy reference
    driver_id_lookup = drivers[['driverId', 'surname', 'forename']].drop_duplicates()
    what_if_standings = what_if_standings.merge(driver_id_lookup, on=['surname', 'forename'], how='left')

    # Compute comparison with original standings
    if not orig_standings.empty:
        orig_comp = orig_standings[['surname', 'forename', 'Position', 'adjusted_points']].rename(
            columns={'Position': 'orig_position', 'adjusted_points': 'orig_points'}
        )
        what_if_standings = what_if_standings.merge(orig_comp, on=['surname', 'forename'], how='left')
        what_if_standings['points_delta'] = (
            what_if_standings['adjusted_points'] - what_if_standings['orig_points'].fillna(0.0)
        ).round(1)
        what_if_standings['position_delta'] = (
            what_if_standings['orig_position'] - what_if_standings['Position']
        ).fillna(0).astype(int)
    else:
        what_if_standings['orig_position'] = None
        what_if_standings['orig_points'] = 0.0
        what_if_standings['points_delta'] = 0.0
        what_if_standings['position_delta'] = 0

    # Wins and Podiums counts under what-if (vectorized, no loops)
    active_classified = what_if_enriched[what_if_enriched['position'].notna()]
    what_if_wins = (
        active_classified[active_classified['position'] == 1]
        .groupby(['surname', 'forename'], as_index=False)
        .size()
        .rename(columns={'size': 'what_if_wins'})
    )
    what_if_podiums = (
        active_classified[active_classified['position'] <= 3]
        .groupby(['surname', 'forename'], as_index=False)
        .size()
        .rename(columns={'size': 'what_if_podiums'})
    )
    what_if_standings = what_if_standings.merge(what_if_wins, on=['surname', 'forename'], how='left')
    what_if_standings = what_if_standings.merge(what_if_podiums, on=['surname', 'forename'], how='left')
    what_if_standings['what_if_wins'] = what_if_standings['what_if_wins'].fillna(0).astype(int)
    what_if_standings['what_if_podiums'] = what_if_standings['what_if_podiums'].fillna(0).astype(int)

    # 4. Excluded Drivers Metadata
    excluded_drivers_list = []
    for d_id in excluded_driver_ids:
        d_rows = drivers[drivers['driverId'] == d_id]
        if not d_rows.empty:
            d = d_rows.iloc[0]
            orig_match = orig_standings[
                (orig_standings['surname'] == d['surname']) &
                (orig_standings['forename'] == d['forename'])
            ]
            orig_pos = int(orig_match.iloc[0]['Position']) if not orig_match.empty else None
            orig_pts = float(orig_match.iloc[0]['adjusted_points']) if not orig_match.empty else 0.0
            excluded_drivers_list.append({
                "driverId": int(d_id),
                "name": f"{d['forename']} {d['surname']}",
                "forename": d['forename'],
                "surname": d['surname'],
                "original_position": orig_pos,
                "original_points": orig_pts
            })

    # 5. Battle Chart for New Top 10 Drivers
    top_10 = what_if_standings.head(10)
    top_10_driver_ids = top_10['driverId'].dropna().astype(int).tolist()
    battle_chart = create_what_if_battle_chart(
        what_if_enriched, top_10_driver_ids, season_year, points_system_name
    )

    # 6. Race-by-Race Promoted Results and Summaries (vectorized)
    # Merge original race-level points delta into what_if_enriched
    # (by result, not by driver: in the 1950s one driver could be classified in two cars)
    orig_pts_map = orig_enriched[['resultId', 'adjusted_points']].rename(
        columns={'adjusted_points': 'orig_race_points'}
    )
    what_if_enriched = what_if_enriched.merge(orig_pts_map, on='resultId', how='left')
    what_if_enriched['orig_race_points'] = what_if_enriched['orig_race_points'].fillna(0.0)
    what_if_enriched['race_points_delta'] = (
        what_if_enriched['adjusted_points'] - what_if_enriched['orig_race_points']
    ).round(1)

    # Build sort key vectorially: classified active=0, DNF active=1, excluded=2
    sort_group = pd.Series(1, index=what_if_enriched.index)  # default: unclassified
    sort_group[what_if_enriched['is_excluded']] = 2
    sort_group[what_if_enriched['position'].notna() & ~what_if_enriched['is_excluded']] = 0
    what_if_enriched = what_if_enriched.copy()
    what_if_enriched['_sort_group'] = sort_group
    what_if_enriched['_sort_pos'] = what_if_enriched['position'].fillna(999)
    what_if_enriched = what_if_enriched.sort_values(
        by=['raceId', '_sort_group', '_sort_pos', 'positionOrder']
    )

    # Driver full names lookup for podium and pole maps
    what_if_enriched['full_driver_name'] = what_if_enriched['forename'] + ' ' + what_if_enriched['surname']
    orig_enriched['full_driver_name'] = orig_enriched['forename'] + ' ' + orig_enriched['surname']

    # Vectorized lookups for what-if P1, P2, P3
    wi_active_pos = what_if_enriched[what_if_enriched['position'].notna() & (~what_if_enriched['is_excluded'])]
    wi_p1_map, wi_p2_map, wi_p3_map = (_names_at(wi_active_pos, place) for place in (1, 2, 3))

    # Vectorized lookups for original P1, P2, P3
    orig_p1_map, orig_p2_map, orig_p3_map = (_names_at(orig_enriched, place) for place in (1, 2, 3))

    # Pole Sitter lookups (grid > 0 sorted by grid position)
    if 'grid' in orig_enriched.columns:
        orig_grid = orig_enriched[orig_enriched['grid'] > 0].sort_values(['raceId', 'grid'])
        orig_pole_map = orig_grid.drop_duplicates(subset=['raceId'], keep='first').set_index('raceId')['full_driver_name'].to_dict()
    else:
        orig_pole_map = {}

    if 'grid' in what_if_enriched.columns:
        wi_grid = what_if_enriched[(what_if_enriched['grid'] > 0) & (~what_if_enriched['is_excluded'])].sort_values(['raceId', 'grid'])
        wi_pole_map = wi_grid.drop_duplicates(subset=['raceId'], keep='first').set_index('raceId')['full_driver_name'].to_dict()
    else:
        wi_pole_map = {}

    # Build result rows vectorially using groupby
    needed_cols = [
        'raceId', 'driverId', 'forename', 'surname', 'constructor_name',
        'position', 'positionText', 'original_position', 'position_delta',
        'adjusted_points', 'orig_race_points', 'race_points_delta', 'is_excluded',
        '_sort_group', '_sort_pos'
    ]
    if 'laps' in what_if_enriched.columns:
        needed_cols.append('laps')
    if 'time' in what_if_enriched.columns:
        needed_cols.append('time')
    wi_slim = what_if_enriched[[c for c in needed_cols if c in what_if_enriched.columns]].copy()

    def _make_race_rows(grp):
        rows = []
        for _, res in grp.iterrows():
            rows.append({
                "driverId": int(res['driverId']),
                "driver_name": f"{res['forename']} {res['surname']}",
                "constructor_name": res.get('constructor_name', '') or '',
                "position": int(res['position']) if pd.notna(res.get('position')) else None,
                "position_text": str(res['positionText']) if pd.notna(res.get('positionText')) else '',
                "original_position": int(res['original_position']) if pd.notna(res.get('original_position')) else None,
                "position_delta": int(res.get('position_delta', 0) or 0),
                "points": float(res['adjusted_points']),
                "orig_points": float(res['orig_race_points']),
                "points_delta": float(res['race_points_delta']),
                "laps": int(res['laps']) if 'laps' in res.index and pd.notna(res.get('laps')) else None,
                "time": str(res['time']) if 'time' in res.index and pd.notna(res.get('time')) else '',
                "is_excluded": bool(res['is_excluded'])
            })
        return rows

    race_results_by_race_id = {
        str(rid): _make_race_rows(grp)
        for rid, grp in wi_slim.groupby('raceId', sort=False)
    }

    # Build races_summary
    sort_race_cols = ['round'] if 'round' in season_races.columns else ['raceId']
    sorted_races = season_races.sort_values(by=sort_race_cols)
    races_summary = []
    for _, r in sorted_races.iterrows():
        r_id = int(r['raceId'])
        orig_winner = orig_p1_map.get(r_id, 'Unknown')
        what_if_winner = wi_p1_map.get(r_id, 'None')
        orig_p2 = orig_p2_map.get(r_id, 'None')
        what_if_p2 = wi_p2_map.get(r_id, 'None')
        orig_p3 = orig_p3_map.get(r_id, 'None')
        what_if_p3 = wi_p3_map.get(r_id, 'None')
        orig_pole = orig_pole_map.get(r_id, 'None')
        what_if_pole = wi_pole_map.get(r_id, orig_pole)

        races_summary.append({
            "raceId": r_id,
            "round": int(r['round']) if 'round' in r and pd.notna(r.get('round')) else None,
            "name": r['name'],
            "date": str(r['date']) if 'date' in r and pd.notna(r.get('date')) else '',
            "pole_sitter": what_if_pole,
            "original_pole_sitter": orig_pole,
            "pole_changed": orig_pole != what_if_pole,
            "original_winner": orig_winner,
            "what_if_winner": what_if_winner,
            "winner_changed": orig_winner != what_if_winner,
            "original_p2": orig_p2,
            "what_if_p2": what_if_p2,
            "p2_changed": orig_p2 != what_if_p2,
            "original_p3": orig_p3,
            "what_if_p3": what_if_p3,
            "p3_changed": orig_p3 != what_if_p3,
        })

    return {
        "season_year": season_year,
        "season_complete": _season_complete(season_year),
        "points_system_name": points_system_name,
        "what_if_standings": what_if_standings.to_dict('records'),
        "excluded_drivers": excluded_drivers_list,
        "battle_chart": battle_chart,
        "races_summary": races_summary,
        "race_results": race_results_by_race_id,
    }


@router.post("/api/what-if-standings")
async def calculate_what_if_standings_api(request: WhatIfRequest):
    """Calculate what-if standings and per-race promoted results excluding specified drivers.

    The heavy pandas computation is offloaded to a thread pool via asyncio.to_thread
    so the async event loop is not blocked during calculation.
    """
    import asyncio
    try:
        # Resolve scoring rules
        if request.points_system is None:
            rules = DEFAULT_RULES
        elif isinstance(request.points_system, scoring.ScoringRules):
            rules = request.points_system
        else:
            rules = scoring.ScoringRules(points=tuple(request.points_system))
        points_system_name = scoring.points_system_label(request.points_system)

        result = await asyncio.to_thread(
            _compute_what_if,
            request.season_year,
            request.excluded_driver_ids,
            rules,
            points_system_name,
        )
        return result

    except ValueError as ve:
        msg = str(ve)
        if msg.startswith("NO_DATA:"):
            raise HTTPException(status_code=404, detail=f"No data found for season {request.season_year}")
        elif msg.startswith("NO_RESULTS:"):
            raise HTTPException(status_code=404, detail=f"No race results found for season {request.season_year}")
        elif msg == "NO_CLASSIFIED_DRIVERS":
            raise HTTPException(status_code=404, detail="No classified drivers remaining in this what-if scenario")
        raise HTTPException(status_code=500, detail="Internal server error")
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error calculating what-if standings: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/points-systems")
async def get_points_systems():
    """The named points systems, each annotated with its exact range and modifiers.

    "Modern (2010-2024)" was one entry covering fifteen seasons that were not
    scored the same way: 2010-2018 had no fastest-lap point and 2019-2024
    did. The eight-scorer system used from 2003 to 2009 was missing entirely,
    leaving seven seasons a user could not select at all.
    """
    return {
        "points_systems": {
            key: {
                "name": entry["name"],
                "points": entry["points"],
                "years": entry["years"],
                "modifiers": entry["modifiers"],
            }
            for key, entry in scoring.NAMED_POINTS_SYSTEMS.items()
        } | {
            "custom": {
                "name": "Custom",
                "points": [],
                "years": "n/a",
                "modifiers": "Positions only -- no fastest-lap point and no sprint points.",
            }
        }
    }
