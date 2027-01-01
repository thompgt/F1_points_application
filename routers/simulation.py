"""Router for season simulation and report generation."""

from __future__ import annotations

import os
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from charts import (
    create_constructors_cumulative_chart,
    create_cumulative_points_chart,
    create_points_distribution_chart,
)
from f1_data import build_enriched_results, calculate_standings, report_blob_name
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from ai_rate_limit import ai_rate_limit
import pandas as pd

from validators import SimulateSeasonRequest
from middleware import get_logger
import metrics
import scoring
import gcs_storage
from season_simulator import simulate_season

logger = get_logger("f1_calculator.simulation")
router = APIRouter(tags=["Simulation & Reports"])

FIXED_OLLAMA_MODEL = "llama3.1:8b"


@router.post("/api/simulate-season", dependencies=[Depends(ai_rate_limit)])
async def simulate_season_endpoint(request: SimulateSeasonRequest):
    """Generate AI-powered season summary with RAG, web scraping, and PDF export."""
    try:
        ollama_base_url = os.getenv('OLLAMA_BASE_URL', 'http://localhost:11434')
        ollama_model = FIXED_OLLAMA_MODEL

        points_system_name = scoring.points_system_label(request.points_system)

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

        cumulative_chart = create_cumulative_points_chart(
            adjusted_results_with_races, request.season_year, points_system_name
        )
        distribution_chart = create_points_distribution_chart(standings, request.season_year, points_system_name)
        constructors_chart = create_constructors_cumulative_chart(
            adjusted_results_with_races, request.season_year, points_system_name
        )

        standings_data = {
            'standings': standings.to_dict('records'),
            'season_year': request.season_year
        }

        chart_json_strings = {
            'cumulative_chart': cumulative_chart,
            'distribution_chart': distribution_chart,
            'constructors_chart': constructors_chart
        }

        blob_name = report_blob_name(request.season_year, request.points_system)
        local_filename = os.path.basename(blob_name)
        cached_local_path = os.path.join("exports", local_filename)

        if not getattr(request, "force_regenerate", False):
            if os.path.exists(cached_local_path):
                logger.info(f"Serving locally cached report: {cached_local_path}")
                return FileResponse(
                    cached_local_path,
                    media_type='application/pdf',
                    filename=local_filename
                )
            elif gcs_storage.is_gcs_enabled() and gcs_storage.report_exists(blob_name):
                logger.info(f"Serving GCS-cached report: {blob_name}")
                if gcs_storage.download_report(blob_name, cached_local_path):
                    return FileResponse(
                        cached_local_path,
                        media_type='application/pdf',
                        filename=local_filename
                    )

        report = simulate_season(
            season_year=request.season_year,
            standings_data=standings_data,
            points_system_name=points_system_name,
            chart_json_strings=chart_json_strings,
            ollama_base_url=ollama_base_url,
            ollama_model=ollama_model,
            output_filename=local_filename,
            output_dir="exports"
        )
        pdf_path = report.path if report else None

        if pdf_path and os.path.exists(pdf_path):
            if not report.cacheable:
                # No AI summary: hand over what there is, but let the next request try again.
                return FileResponse(
                    pdf_path,
                    media_type='application/pdf',
                    filename=local_filename,
                    background=BackgroundTask(os.unlink, pdf_path)
                )
            if gcs_storage.is_gcs_enabled():
                gcs_storage.upload_report(pdf_path, destination_blob_name=blob_name)

            return FileResponse(
                pdf_path,
                media_type='application/pdf',
                filename=os.path.basename(pdf_path)
            )
        else:
            raise HTTPException(status_code=500, detail="Failed to generate PDF report")

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error simulating season: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/reports")
async def list_reports_api():
    """List available pre-generated simulation reports in GCS or local exports."""
    try:
        if gcs_storage.is_gcs_enabled():
            reports = gcs_storage.list_stored_reports()
            return {"reports": reports, "source": "gcs"}

        exports_dir = Path("exports")
        reports = []
        if exports_dir.exists():
            for p in exports_dir.glob("*.pdf"):
                reports.append({
                    "filename": p.name,
                    "blob_name": f"season_reports/{p.name}",
                    "size_bytes": p.stat().st_size,
                    "source": "local",
                })
        return {"reports": reports, "source": "local"}
    except Exception as e:
        logger.exception(f"Error listing reports: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/reports/{filename}/url")
async def get_report_url_api(filename: str):
    """Generate a time-limited Signed URL for downloading a report from GCS."""
    if not gcs_storage.is_gcs_enabled():
        raise HTTPException(status_code=503, detail="GCS storage is not enabled.")

    blob_name = f"season_reports/{filename}"
    if not gcs_storage.report_exists(blob_name):
        raise HTTPException(status_code=404, detail=f"Report '{filename}' not found in GCS.")

    signed_url = gcs_storage.generate_report_signed_url(blob_name)
    if not signed_url:
        raise HTTPException(status_code=500, detail="Failed to generate signed URL.")

    return {
        "filename": filename,
        "download_url": signed_url,
        "expires_in_minutes": gcs_storage.get_signed_url_expiration_minutes()
    }
