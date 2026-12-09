"""Calibrated probabilities of winning, finishing on the podium and scoring points.

Same pre-race features as the position model (ml/position_model.py): grid slot,
qualifying pace, driver and team form, circuit record, retirement rate. One
gradient-boosted classifier per outcome:

    win      finished first
    podium   finished in the top three
    points   finished in the top ten, the places that score today (the app
             re-scores history under any system, so one modern definition is used)

Raw classifier scores are not probabilities, so each goes through two steps:

1. Per-race normalisation. A race has exactly one winner, three podium places
   and min(10, field) points places, so the scores of one race are rescaled to
   sum to that count.
2. Sigmoid (Platt) calibration on the log-odds, fitted on seasons the
   classifier never saw. After it a 30% podium chance means the driver made the
   podium about 30% of the time. Isotonic calibration was tried and rejected:
   two seasons hold only ~45 winners, and its step function overfits them
   (worse Brier than the grid baseline for the win on the 2025-26 test).

Seasons split three ways in time: train on the oldest, calibrate on the next
two, and measure on the latest two (never seen by either). The metrics are the Brier
score (mean squared error of the probability, lower is better), log loss, and
expected calibration error, each against a baseline that knows only the grid
slot: the historical rate for that slot. The live model then refits the
classifier on everything before the latest two seasons and the calibrator on
those two.

    python -m ml.outcome_model        # train, print metrics, save
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss

import safe_io
from config import DATA_DIR
from ml import position_model, registry

MODEL_DIR = DATA_DIR / "models"
MODEL_PATH = MODEL_DIR / "outcomes.joblib"
METRICS_PATH = MODEL_DIR / "outcomes.json"

TEST_YEARS = 2
CALIBRATION_YEARS = 2
OUTCOMES = {"win": 1, "podium": 3, "points": 10}   # finishing position at or above
GRID_CAP = 20                                       # baseline: slots past 20 share one rate
BINS = 10


class PlattCalibrator:
    """Logistic regression on the log-odds of a score: a smooth, monotone recalibration."""

    def fit(self, scores: np.ndarray, actual: np.ndarray) -> "PlattCalibrator":
        self._lr = LogisticRegression(C=1e3).fit(self._logit(scores), actual)
        return self

    def predict(self, scores: np.ndarray) -> np.ndarray:
        return self._lr.predict_proba(self._logit(scores))[:, 1]

    @staticmethod
    def _logit(scores: np.ndarray) -> np.ndarray:
        p = np.clip(np.asarray(scores, dtype=float), 1e-4, 1 - 1e-4)
        return np.log(p / (1 - p)).reshape(-1, 1)


@dataclass
class OutcomeModel:
    features: list[str]
    classifiers: dict[str, HistGradientBoostingClassifier]
    calibrators: dict[str, PlattCalibrator]

    def predict(self, frame: pd.DataFrame) -> pd.DataFrame:
        """p_win, p_podium, p_points for every row, indexed like ``frame``."""
        out = {}
        for name in OUTCOMES:
            raw = self.classifiers[name].predict_proba(frame[self.features])[:, 1]
            norm = normalise(frame, raw, OUTCOMES[name])
            out[f"p_{name}"] = self.calibrators[name].predict(norm)
        # A win is a podium and a podium scores points; three separate models can
        # disagree by a little near the top, so enforce the order.
        out["p_podium"] = np.maximum(out["p_podium"], out["p_win"])
        out["p_points"] = np.maximum(out["p_points"], out["p_podium"])
        return pd.DataFrame(out, index=frame.index)


def targets(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({name: (frame["positionOrder"] <= top).astype(int) for name, top in OUTCOMES.items()},
                        index=frame.index)


def normalise(frame: pd.DataFrame, scores: np.ndarray, places: int) -> np.ndarray:
    """Rescale each race's scores to sum to the number of places, capped at 1 each."""
    s = pd.Series(scores, index=frame.index)
    slots = np.minimum(places, frame.groupby("raceId")["raceId"].transform("size"))
    return (s / s.groupby(frame["raceId"]).transform("sum") * slots).clip(0, 1).to_numpy()


def _classifier() -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(max_iter=250, learning_rate=0.05, min_samples_leaf=50,
                                          l2_regularization=1.0, random_state=0)


def _fit(train: pd.DataFrame, calib: pd.DataFrame, features: list[str]) -> OutcomeModel:
    classifiers, calibrators = {}, {}
    y_train, y_calib = targets(train), targets(calib)
    for name, places in OUTCOMES.items():
        clf = _classifier().fit(train[features], y_train[name])
        norm = normalise(calib, clf.predict_proba(calib[features])[:, 1], places)
        calibrators[name] = PlattCalibrator().fit(norm, y_calib[name].to_numpy())
        classifiers[name] = clf
    return OutcomeModel(features, classifiers, calibrators)


def grid_baseline(train: pd.DataFrame, test: pd.DataFrame) -> pd.DataFrame:
    """Each outcome's historical rate for the grid slot, learnt on ``train``."""
    slot = lambda f: f["grid_eff"].clip(upper=GRID_CAP)  # noqa: E731
    rates = targets(train).groupby(slot(train)).mean()
    prior = targets(train).mean()
    return pd.DataFrame({f"p_{n}": slot(test).map(rates[n]).fillna(prior[n]).to_numpy() for n in OUTCOMES},
                        index=test.index)


def reliability(prob: np.ndarray, actual: np.ndarray, bins: int = BINS) -> tuple[list[dict], float]:
    """Bins of predicted probability with the observed rate in each, and the ECE."""
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(prob, edges[1:-1]), 0, bins - 1)
    table, ece = [], 0.0
    for b in range(bins):
        mask = idx == b
        if not mask.any():
            continue
        mean_p, rate = float(prob[mask].mean()), float(actual[mask].mean())
        ece += mask.mean() * abs(mean_p - rate)
        table.append({"bin": f"{edges[b]:.1f}-{edges[b + 1]:.1f}", "n": int(mask.sum()),
                      "predicted": round(mean_p, 4), "observed": round(rate, 4)})
    return table, round(float(ece), 4)


def evaluate(probs: pd.DataFrame, base: pd.DataFrame, test: pd.DataFrame) -> dict:
    y = targets(test)
    out = {}
    for name in OUTCOMES:
        p, b, a = probs[f"p_{name}"].to_numpy(), base[f"p_{name}"].to_numpy(), y[name].to_numpy()
        table, ece = reliability(p, a)
        out[f"brier_{name}"] = round(float(brier_score_loss(a, p)), 5)
        out[f"grid_baseline_brier_{name}"] = round(float(brier_score_loss(a, b)), 5)
        out[f"log_loss_{name}"] = round(float(log_loss(a, np.clip(p, 1e-4, 1 - 1e-4), labels=[0, 1])), 5)
        out[f"ece_{name}"] = ece
        out[f"reliability_{name}"] = table
    # One number for the promotion gate (ml/registry.py): the three Brier scores averaged.
    out["brier_mean"] = round(float(np.mean([out[f"brier_{n}"] for n in OUTCOMES])), 5)
    out["grid_baseline_brier_mean"] = round(float(np.mean([out[f"grid_baseline_brier_{n}"] for n in OUTCOMES])), 5)
    return out


def _split(df: pd.DataFrame):
    last = int(df["year"].max())
    test_from = last - TEST_YEARS + 1
    calib_from = test_from - CALIBRATION_YEARS
    return (df[df["year"] < calib_from], df[(df["year"] >= calib_from) & (df["year"] < test_from)],
            df[df["year"] >= test_from], (calib_from, test_from, last))


def train(frame: Optional[pd.DataFrame] = None) -> tuple[OutcomeModel, dict]:
    df = frame if frame is not None else position_model.build_frame(*position_model._load())
    features = list(position_model.FEATURES)
    tr, cal, te, (calib_from, test_from, last) = _split(df)

    probs = _fit(tr, cal, features).predict(te)
    metrics = {
        "calibration_years": [calib_from, test_from - 1],
        "test_years": [test_from, last],
        "train_rows": int(len(tr)), "calibration_rows": int(len(cal)), "test_rows": int(len(te)),
        **evaluate(probs, grid_baseline(tr, te), te),
        "features": features,
    }

    # Live model: the classifier learns from everything before the latest
    # seasons, the calibrator from those.
    live_cal_from = last - CALIBRATION_YEARS + 1
    final = _fit(df[df["year"] < live_cal_from], df[df["year"] >= live_cal_from], features)
    return final, metrics


def save(model: OutcomeModel, metrics: dict) -> None:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    safe_io.write_json(METRICS_PATH, metrics)
    safe_io.dump_joblib(model, MODEL_PATH)  # last: its mtime is what the app watches


_live = registry.Artifact(lambda: MODEL_PATH, joblib.load)


def summary(metrics: Optional[dict]) -> Optional[dict]:
    """The headline numbers for the page, without the reliability tables."""
    if not metrics:
        return None
    return {k: v for k, v in metrics.items() if not k.startswith("reliability_") and k != "features"}


def predict_race(race_id: int, frame: pd.DataFrame) -> Optional[dict]:
    """{driverId: {p_win, p_podium, p_points}} for one race, or None without a model."""
    model = _live.get()
    if model is None:
        return None
    race = frame[frame["raceId"] == race_id]
    if race.empty:
        return None
    missing = [f for f in model.features if f not in race.columns]
    if missing:
        raise RuntimeError(f"the saved outcome model needs features this code does not build: {missing}")
    probs = model.predict(race)
    metrics = json.loads(METRICS_PATH.read_text()) if METRICS_PATH.is_file() else None
    return {
        "drivers": {int(d): {k: round(float(v), 4) for k, v in row.items()}
                    for d, (_, row) in zip(race["driverId"], probs.iterrows())},
        "model": summary(metrics),
    }


if __name__ == "__main__":
    # Train through the imported module, not __main__: pickle records a class by
    # its module, and the app could not load a model saved as __main__.OutcomeModel.
    from ml import outcome_model as _module
    m, met = _module.train()
    _module.save(m, met)
    print(json.dumps(_module.summary(met), indent=2))
