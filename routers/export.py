"""CSV downloads of the app's tables.

A thin layer over the JSON endpoints: each route calls the existing handler and
writes its table as CSV, so the numbers in a download always match the page.
Nested values (charts, lists) are left out; only flat columns are written.

    GET /api/export/standings.csv?season=2021&points=25,18,15,12,10,8,6,4,2,1
    GET /api/export/race/{race_id}.csv
    GET /api/export/race/{race_id}/prediction.csv
"""

from __future__ import annotations

import csv
import io
from typing import Iterable, Optional, Tuple

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import ValidationError

from dependencies import get_f1_data
from validators import StandingsRequest

router = APIRouter(tags=["Export"])


def to_csv(rows: Iterable[dict]) -> str:
    """Rows of dicts as CSV text. Columns follow first appearance; nested values are dropped."""
    rows = list(rows)
    columns: list[str] = []
    for row in rows:
        for key, value in row.items():
            if key not in columns and not isinstance(value, (dict, list, tuple)):
                columns.append(key)
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in columns})
    return out.getvalue()


def csv_response(rows: Iterable[dict], filename: str) -> Response:
    return Response(
        content=to_csv(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _parse_points(points: Optional[str]) -> Optional[list[int]]:
    if not points:
        return None
    try:
        return [int(p) for p in points.split(",") if p.strip()]
    except ValueError:
        raise HTTPException(status_code=422, detail="points must be comma-separated integers")


@router.get("/api/export/standings.csv")
async def export_standings(
    season: int = Query(..., description="Season year"),
    points: Optional[str] = Query(None, description="Custom points, comma-separated, e.g. 25,18,15"),
):
    """Driver standings for a season under the chosen points system, as CSV."""
    from routers.standings import calculate_standings_api

    try:
        request = StandingsRequest(season_year=season, points_system=_parse_points(points))
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_url=False, include_context=False))
    result = await calculate_standings_api(request)
    rows = [{"position": i + 1, **row} for i, row in enumerate(result["standings"])]
    suffix = "" if request.points_system is None else "_custom"
    return csv_response(rows, f"standings_{season}{suffix}.csv")


@router.get("/api/export/race/{race_id}.csv")
async def export_race(race_id: int, data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data)):
    """The race classification, as CSV."""
    from routers.races import api_race_detail

    result = await api_race_detail(race_id, data)
    return csv_response(result["results"], f"race_{race_id}.csv")


@router.get("/api/export/race/{race_id}/prediction.csv")
def export_prediction(race_id: int, data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data)):
    """Predicted against actual finishing order, as CSV."""
    from routers.race_ml import race_prediction

    result = race_prediction(race_id, data)
    if not result.get("available"):
        raise HTTPException(status_code=404, detail=result.get("reason", "No prediction for this race"))
    return csv_response(result["drivers"], f"race_{race_id}_prediction.csv")
