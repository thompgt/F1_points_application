"""Machine-learning views of a single race: tyre strategy and finishing predictions."""

from __future__ import annotations

from typing import Tuple

import pandas as pd
from fastapi import APIRouter, Depends

from dependencies import get_f1_data
from middleware import get_logger

# Imported here, at startup, not inside the handlers: two first requests importing
# scikit-learn at once in worker threads can see it half-initialised and fail.
from ml import degradation, outcome_model, position_model, strategy, tyre_store  # noqa: E402,F401

logger = get_logger("f1_calculator.race_ml")
router = APIRouter(tags=["Race ML"])


def _names(drivers: pd.DataFrame) -> dict[int, str]:
    return {int(d): f"{f} {s}" for d, f, s in zip(drivers["driverId"], drivers["forename"], drivers["surname"])}


def _unavailable(reason: str) -> dict:
    return {"available": False, "reason": reason}


# Plain `def`: the analysis is CPU-bound, so FastAPI runs it in a worker thread.
@router.get("/api/race/{race_id}/strategy")
def race_strategy(race_id: int, data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data)):
    """Optimal pit strategy for the race and each finisher's time lost to their own."""
    if degradation.load() is None:
        return _unavailable("The degradation model has not been trained yet (python -m ml.degradation).")
    if not tyre_store.has_race(race_id):
        return _unavailable("No lap-by-lap tyre data for this race (scripts/ingest_fastf1.py).")
    try:
        result = strategy.analyse_race(race_id)
    except Exception:
        logger.exception("Strategy analysis failed", extra={"raceId": race_id})
        return _unavailable("The strategy analysis failed for this race.")
    if result is None:
        return _unavailable("No lap-by-lap tyre data for this race.")

    names = _names(data[2])
    result = dict(result)
    result["drivers"] = [{**d, "name": names.get(d["driverId"], d["code"])} for d in result["drivers"]]
    result["best_strategist"] = result["drivers"][0] if result["drivers"] else None
    return {"available": True, **result}


@router.get("/api/race/{race_id}/prediction")
def race_prediction(race_id: int, data: Tuple[pd.DataFrame, ...] = Depends(get_f1_data)):
    """Predicted finishing order from pre-race information, against the real result."""
    try:
        result = position_model.predict_race(race_id)
    except Exception:
        logger.exception("Position prediction failed", extra={"raceId": race_id})
        return _unavailable("The finishing-order prediction failed for this race.")
    if result is None:
        return _unavailable("No prediction for this race (train with python -m ml.position_model; 1990 onwards).")
    # Calibrated win / podium / points chances, when that model is trained. A
    # failure there must not take the finishing-order prediction down with it.
    probabilities, outcome_metrics = {}, None
    try:
        frame = position_model._artifacts()[2]
        outcomes = outcome_model.predict_race(race_id, frame) if frame is not None else None
        if outcomes:
            probabilities, outcome_metrics = outcomes["drivers"], outcomes["model"]
    except Exception:
        logger.exception("Outcome probabilities failed", extra={"raceId": race_id})
    names = _names(data[2])
    drivers = [{**d, "name": names.get(d["driverId"], str(d["driverId"])), **probabilities.get(d["driverId"], {})}
               for d in result["drivers"]]
    return {"available": True, **result, "drivers": drivers, "outcome_model": outcome_metrics}
