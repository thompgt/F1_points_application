"""Router for races and Grand Prix classifications."""

from __future__ import annotations

from typing import Tuple
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from validators import RaceResultsRequest
from middleware import get_logger
from dependencies import get_db_session, get_f1_data
from db import Race, store_races
from team_colors import team_color

logger = get_logger("f1_calculator.races")
router = APIRouter(tags=["Races"])


@router.get("/api/races")
async def get_races(
    season: int = Query(..., ge=1950, le=2030, description="Season year to get races for"),
    db: Session = Depends(get_db_session),
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
):
    """Get all races for a specific season."""
    try:
        _, races_csv, _, _, _, _ = data
        race_list = [
            {
                "raceId": r.raceId,
                "name": r.name,
                "year": r.year,
                "round": r.round,
                "date": r.date,
                "circuitId": r.circuitId
            } for r in db.query(Race).filter_by(year=season).order_by(Race.round).all()
        ]
        if race_list:
            return {"races": race_list}
        # Fallback to CSV
        season_races = races_csv[races_csv['year'] == season].copy()
        if season_races.empty:
            return {"races": []}
        if 'round' in season_races.columns:
            season_races = season_races.sort_values('round')
        race_list = []
        for _, race in season_races.iterrows():
            race_list.append({
                "raceId": int(race['raceId']),
                "name": race.get('name', ''),
                "year": season,
                "round": int(race['round']) if 'round' in race and pd.notna(race['round']) else None,
                "date": str(race.get('date', '')) if pd.notna(race.get('date')) else None,
                "circuitId": int(race['circuitId']) if 'circuitId' in race and pd.notna(race['circuitId']) else None
            })
        # Store in DB for future
        store_races(race_list)
        return {"races": race_list}
    except Exception as e:
        logger.exception(f"Error loading races: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/api/race-results")
async def get_race_results(
    request: RaceResultsRequest,
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
):
    """Get detailed results for a specific race."""
    try:
        results, races, drivers, _, constructors, _ = data
        
        if request.race_id:
            race = races[races['raceId'] == request.race_id]
            if race.empty:
                raise HTTPException(status_code=404, detail=f"Race ID {request.race_id} not found")
            race_id = int(request.race_id)
        else:
            # Find the race by season and round number
            season_races = races[races['year'] == request.season_year]
            if season_races.empty:
                raise HTTPException(status_code=404, detail=f"No races found for season {request.season_year}")
            
            # Find race by round number
            race = season_races[season_races['round'] == request.race_number]
            if race.empty:
                raise HTTPException(status_code=404, detail=f"Race {request.race_number} not found in season {request.season_year}")
            
            race_id = int(race.iloc[0]['raceId'])
        
        race_results = results[results['raceId'] == race_id].copy()
        
        if race_results.empty:
            return {"results": [], "race_name": race.iloc[0].get('name', ''), "round": request.race_number}
        
        # Merge with driver and constructor info
        race_results = pd.merge(
            race_results,
            drivers[['driverId', 'forename', 'surname']],
            on='driverId',
            how='left'
        )
        race_results = pd.merge(
            race_results,
            constructors[['constructorId', 'name']].rename(columns={'name': 'constructor'}),
            on='constructorId',
            how='left'
        )
        
        # Sort by position
        race_results = race_results.sort_values('positionOrder')
        
        result_list = []
        for _, row in race_results.iterrows():
            # Format time
            final_time = None
            if 'time' in row and pd.notna(row['time']):
                final_time = row['time']
            elif 'milliseconds' in row and pd.notna(row['milliseconds']):
                ms = float(row['milliseconds'])
                final_time = f"{ms/1000:.3f}s"
            # Use the actual `position` column to determine finishing (DNF if NaN/null)
            pos_val = None
            if 'position' in row and pd.notna(row['position']):
                try:
                    pos_val = int(row['position'])
                except Exception:
                    pos_val = None

            result_list.append({
                "position": pos_val,
                "driver": f"{row.get('forename', '')} {row.get('surname', '')}",
                "forename": row.get('forename', ''),
                "surname": row.get('surname', ''),
                "constructor": row.get('constructor', ''),
                "constructor_name": row.get('constructor', ''),
                "team_color": team_color(row.get('constructor', '')),
                "points": float(row.get('points', 0)),
                "grid": int(row['grid']) if pd.notna(row.get('grid')) else None,
                "final_time": final_time,
                "status": row.get('status', '') if pd.notna(row.get('status')) else None,
                "laps": int(row['laps']) if pd.notna(row['laps']) else None
            })
        
        # Provide race metadata (name, round, date)
        race_row = race.iloc[0]
        race_round = None
        if 'round' in race_row and pd.notna(race_row.get('round')):
            try:
                race_round = int(race_row.get('round'))
            except Exception:
                race_round = None
        race_date = str(race_row.get('date')) if pd.notna(race_row.get('date')) else None

        return {
            "results": result_list,
            "race_name": race_row.get('name', ''),
            "round": race_round,
            "date": race_date,
            "race_id": int(race_row.get('raceId')) if 'raceId' in race_row and pd.notna(race_row.get('raceId')) else None
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error loading race results: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get('/api/race/{race_id}')
async def api_race_detail(
    race_id: int,
    data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data),
):
    """Get complete classification and sector metadata for a single race ID."""
    try:
        results, races, drivers, _, constructors, _ = data
        race_row = races[races['raceId'] == race_id]
        if race_row.empty:
            raise HTTPException(status_code=404, detail='Race not found')
        race = race_row.iloc[0].to_dict()
        race_results = results[results['raceId'] == race_id].copy()
        race_results = pd.merge(race_results, drivers[['driverId','forename','surname']], on='driverId', how='left')
        race_results = pd.merge(race_results, constructors[['constructorId','name']].rename(columns={'name':'constructor_name'}), on='constructorId', how='left')

        def time_seconds(row):
            try:
                ms = row.get('milliseconds')
                if pd.notna(ms):
                    return round(float(ms)/1000.0, 3)
            except Exception:
                pass
            return None

        rows = []
        for _, r in race_results.sort_values('positionOrder').iterrows():
            rows.append({
                'driverId': int(r['driverId']),
                'forename': r.get('forename'),
                'surname': r.get('surname'),
                'constructor_name': r.get('constructor_name'),
                'positionOrder': int(r['positionOrder']) if pd.notna(r.get('positionOrder')) else None,
                'grid': int(r['grid']) if pd.notna(r.get('grid')) else None,
                'laps': int(r['laps']) if pd.notna(r.get('laps')) else None,
                'time_seconds': time_seconds(r)
            })

        return {'raceId': int(race_id), 'name': race.get('name'), 'round': race.get('round'), 'date': race.get('date'), 'results': rows}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error loading race detail: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
