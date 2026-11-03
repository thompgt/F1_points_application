"""Router for season standings, custom points calculation, and what-if scenarios."""

from __future__ import annotations

import asyncio
from typing import Optional, Tuple
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException

import metrics
import scoring
from validators import StandingsRequest, WhatIfRequest
from middleware import get_logger
from dependencies import get_f1_data

logger = get_logger("f1_calculator.standings")
router = APIRouter(tags=["Standings & Scoring"])


@router.get("/api/seasons")
async def get_seasons(data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data)):
    """Get all available seasons."""
    try:
        _, _, _, seasons, _, _ = data
        season_list = seasons['year'].tolist()
        try:
            logger.debug(f"Seasons loaded: min={seasons['year'].min()}, max={seasons['year'].max()}, count={len(season_list)}")
        except Exception:
            logger.debug(f"Seasons loaded count={len(season_list)}")
        return {"seasons": season_list}
    except Exception as e:
        logger.exception(f"Error loading seasons: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/points-systems")
async def get_points_systems():
    """The named points systems, each annotated with its exact range and modifiers."""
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


@router.post("/api/calculate-standings")
async def calculate_standings_api(request: StandingsRequest):
    """Calculate standings for a given season with optional custom points system."""
    from main import (
        DEFAULT_POINTS,
        build_enriched_results,
        calculate_standings,
        create_cumulative_points_chart,
        create_points_distribution_chart,
        create_constructors_cumulative_chart,
    )
    try:
        points_system = DEFAULT_POINTS if request.points_system is None else request.points_system

        with metrics.observe_points_calculation(request.points_system):
            adjusted_results_with_races = build_enriched_results(
                request.points_system, season=request.season_year
            )
            standings = calculate_standings(adjusted_results_with_races, request.season_year)

        season_rows = adjusted_results_with_races[adjusted_results_with_races['year'] == request.season_year]
        if not season_rows.empty:
            constructor_mode = (
                season_rows
                .groupby(['surname', 'forename', 'constructor_name'], as_index=False)['raceId']
                .count()
                .sort_values(['surname', 'forename', 'raceId'], ascending=[True, True, False])
            )
            constructor_mode = constructor_mode.drop_duplicates(subset=['surname', 'forename'], keep='first')
            standings = pd.merge(
                standings,
                constructor_mode[['surname', 'forename', 'constructor_name']],
                on=['surname', 'forename'],
                how='left'
            )

        if standings.empty:
            raise HTTPException(status_code=404, detail=f"No data found for season {request.season_year}")

        # Charts
        points_system_name = scoring.points_system_label(request.points_system)
        cumulative_chart = create_cumulative_points_chart(
            adjusted_results_with_races, request.season_year, points_system_name
        )
        distribution_chart = create_points_distribution_chart(standings, request.season_year, points_system_name)
        constructors_chart = create_constructors_cumulative_chart(
            adjusted_results_with_races, request.season_year, points_system_name
        )

        return {
            "standings": standings.to_dict('records'),
            "cumulative_chart": cumulative_chart,
            "distribution_chart": distribution_chart,
            "constructors_chart": constructors_chart,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error calculating standings: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/api/what-if-standings")
async def calculate_what_if_standings_api(request: WhatIfRequest):
    """Calculate what-if standings and per-race promoted results excluding specified drivers."""
    from main import DEFAULT_RULES, _compute_what_if
    try:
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
