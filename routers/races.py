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
            race_id = request.race_id
            race_name = race.iloc[0]['name']
            race_year = int(race.iloc[0]['year'])
            race_round = int(race.iloc[0]['round'])
        else:
            matching_races = races[(races['year'] == request.season) & (races['round'] == request.round)]
            if matching_races.empty:
                raise HTTPException(status_code=404, detail=f"Race not found for season {request.season}, round {request.round}")
            race_id = int(matching_races.iloc[0]['raceId'])
            race_name = matching_races.iloc[0]['name']
            race_year = request.season
            race_round = request.round
        
        race_results = results[results['raceId'] == race_id].copy()
        if race_results.empty:
            return {
                "race": {
                    "raceId": race_id,
                    "name": race_name,
                    "year": race_year,
                    "round": race_round
                },
                "results": []
            }
        
        race_results = pd.merge(
            race_results,
            drivers[['driverId', 'forename', 'surname', 'code', 'number']],
            on='driverId',
            how='left'
        )
        race_results = pd.merge(
            race_results,
            constructors[['constructorId', 'name']],
            on='constructorId',
            how='left',
            suffixes=('', '_constructor')
        )
        
        race_results['positionOrder'] = pd.to_numeric(race_results['positionOrder'], errors='coerce')
        race_results = race_results.sort_values('positionOrder')
        
        formatted_results = []
        for _, row in race_results.iterrows():
            formatted_results.append({
                "position": int(row['positionOrder']) if pd.notna(row['positionOrder']) else None,
                "positionText": str(row.get('positionText', '')),
                "driver": {
                    "driverId": int(row['driverId']),
                    "name": f"{row.get('forename', '')} {row.get('surname', '')}".strip(),
                    "code": str(row.get('code', '')) if pd.notna(row.get('code')) else None,
                    "number": int(row['number']) if pd.notna(row.get('number')) and str(row.get('number')).isdigit() else None
                },
                "constructor": {
                    "constructorId": int(row['constructorId']),
                    "name": str(row.get('name_constructor', ''))
                },
                "grid": int(row['grid']) if pd.notna(row.get('grid')) else None,
                "laps": int(row['laps']) if pd.notna(row.get('laps')) else None,
                "status": str(row.get('statusId', '')),
                "points": float(row.get('points', 0))
            })
        
        return {
            "race": {
                "raceId": race_id,
                "name": race_name,
                "year": race_year,
                "round": race_round
            },
            "results": formatted_results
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
