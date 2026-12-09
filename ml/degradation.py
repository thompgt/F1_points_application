"""Tyre degradation model: how much slower is a lap, given tyre age, fuel and traffic?

Target: ``delta_s``, a clean, fuel-corrected lap's gap to the driver's own
reference pace in that race (see ml/features.py). Model: scikit-learn HistGradientBoostingRegressor,
compared against a linear baseline on a held-out season; the one with the lower
error on that season is saved.

    python -m ml.degradation            # train on stored races, print metrics, save
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OrdinalEncoder

import safe_io
from config import DATA_DIR
from ml import registry, tyre_store
from ml.features import CATEGORICAL, FEATURES, build_features, model_matrix

MODEL_DIR = DATA_DIR / "models"
MODEL_PATH = MODEL_DIR / "degradation.joblib"
METRICS_PATH = MODEL_DIR / "degradation.json"
BASELINE_FEATURES = ["tyre_life", "in_traffic"]


def make_linear() -> Pipeline:
    """The baseline: one straight-line wear rate for every circuit, plus traffic."""
    select = ColumnTransformer([("num", "passthrough", BASELINE_FEATURES)])
    return Pipeline([("encode", select), ("model", LinearRegression())])


def make_pipeline(numeric: list[str]) -> Pipeline:
    encode = ColumnTransformer(
        [("cat", OrdinalEncoder(handle_unknown="use_encoded_value", unknown_value=np.nan,
                                encoded_missing_value=np.nan), CATEGORICAL),
         ("num", "passthrough", numeric)],
        verbose_feature_names_out=False,
    )
    # Older tyres can only make a lap slower (fuel is corrected beforehand).
    direction = {"tyre_life": 1}
    monotonic = [0] * len(CATEGORICAL) + [direction.get(f, 0) for f in numeric]
    model = HistGradientBoostingRegressor(
        categorical_features=list(range(len(CATEGORICAL))),
        monotonic_cst=monotonic,
        max_iter=300, learning_rate=0.06, max_leaf_nodes=31, min_samples_leaf=80,
        l2_regularization=1.0, random_state=0,
    )
    return Pipeline([("encode", encode), ("model", model)])


@dataclass
class TrainResult:
    model: Pipeline
    metrics: dict


def train(features: Optional[pd.DataFrame] = None, holdout_year: Optional[int] = None) -> TrainResult:
    """Fit on every season but ``holdout_year`` (default: the latest), report MAE, refit on all."""
    df = features if features is not None else build_features(tyre_store.load_laps())
    if df.empty:
        raise RuntimeError("No clean laps: run scripts/ingest_fastf1.py first")
    holdout_year = holdout_year or int(df["year"].max())
    train_df, test_df = df[df["year"] != holdout_year], df[df["year"] == holdout_year]
    if train_df.empty or test_df.empty:
        train_df = test_df = df  # one season only: in-sample numbers, still useful as a smoke test

    # A feature with no values at all (track_temp without FastF1) is left out.
    numeric = [f for f in FEATURES if f not in CATEGORICAL and df[f].notna().any()]
    candidates = {"gradient_boosting": lambda: make_pipeline(numeric), "linear": make_linear}
    scores = {}
    for name, build in candidates.items():
        fitted = build().fit(model_matrix(train_df), train_df["delta_s"])
        scores[name] = mean_absolute_error(test_df["delta_s"], fitted.predict(model_matrix(test_df)))
    naive_mae = mean_absolute_error(test_df["delta_s"], np.full(len(test_df), train_df["delta_s"].median()))

    # Keep whichever generalised better to the unseen season. Without compound
    # data the per-circuit model tends to lose to one global wear rate.
    selected = min(scores, key=scores.get)
    final = candidates[selected]().fit(model_matrix(df), df["delta_s"])
    metrics = {
        "selected_model": selected,
        "holdout_year": holdout_year,
        "train_laps": int(len(train_df)),
        "test_laps": int(len(test_df)),
        "races": int(df["raceId"].nunique()),
        "mae_s": round(float(scores[selected]), 4),
        "gradient_boosting_mae_s": round(float(scores["gradient_boosting"]), 4),
        "baseline_linear_mae_s": round(float(scores["linear"]), 4),
        "naive_median_mae_s": round(float(naive_mae), 4),
        "compounds": sorted(df["compound"].unique().tolist()),
        "numeric_features": numeric,
    }
    return TrainResult(final, metrics)


def save(result: TrainResult) -> None:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    safe_io.write_json(METRICS_PATH, result.metrics)
    safe_io.dump_joblib(result.model, MODEL_PATH)  # last: its mtime is what the app watches


_model = registry.Artifact(lambda: MODEL_PATH, joblib.load)


def load() -> Optional[Pipeline]:
    """The saved model (reloaded after a retrain), or None if it has not been trained yet."""
    return _model.get()


def version() -> Optional[int]:
    """Changes whenever a different model file is loaded."""
    return _model.version


def load_metrics() -> Optional[dict]:
    return json.loads(METRICS_PATH.read_text()) if METRICS_PATH.is_file() else None


def predict(model: Pipeline, rows: pd.DataFrame) -> np.ndarray:
    return model.predict(model_matrix(rows))


if __name__ == "__main__":
    res = train()
    save(res)
    print(json.dumps(res.metrics, indent=2))
    print(f"saved {MODEL_PATH}")
