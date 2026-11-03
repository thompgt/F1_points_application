"""Router for driver lists and head-to-head comparisons."""

from __future__ import annotations

from typing import Optional, Tuple
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from middleware import get_logger
from dependencies import get_f1_data

logger = get_logger("f1_calculator.head_to_head")
router = APIRouter(tags=["Head-to-Head & Drivers"])


@router.get("/api/drivers")
async def get_drivers(
    season: Optional[int] = Query(default=None, ge=1950, le=2030, description="Filter by season"),
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
):
    """Get drivers list, optionally for a specific season."""
    try:
        results, races, drivers, _, _, _ = data
        if season is not None:
            season_races = races[races['year'] == season]
            if season_races.empty:
                return {"drivers": []}
            
            race_ids = season_races['raceId'].tolist()
            season_results = results[results['raceId'].isin(race_ids)]
            driver_ids = season_results['driverId'].unique().tolist()
            df = drivers[drivers['driverId'].isin(driver_ids)].copy()
        else:
            df = drivers.copy()
        
        df = df.sort_values(by=['surname', 'forename'])
        return {"drivers": df[['driverId', 'forename', 'surname']].to_dict('records')}
    except Exception as e:
        logger.exception(f"Error loading drivers: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get('/api/head-to-head')
async def api_head_to_head(
    driver1_id: int,
    driver2_id: int,
    season: Optional[int] = None,
    mode: Optional[str] = 'season',
):
    """Return season head-to-head statistics for two drivers."""
    from main import api_head_to_head as _impl
    return await _impl(driver1_id, driver2_id, season, mode)


@router.get('/api/h2h-wikipedia')
async def api_h2h_wikipedia(driver1: int, driver2: int, season: Optional[int] = None):
    """Return offline Wikipedia narrative context for two drivers."""
    from main import api_h2h_wikipedia as _impl
    return await _impl(driver1, driver2, season)
