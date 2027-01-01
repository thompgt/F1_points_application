"""Finishing position predictor: where should each driver have finished?

Uses only what was known before the race: grid slot, qualifying pace (gap to
pole and to the teammate, from data/qualifying.csv when present), the driver's
and the team's recent form, the driver's record at the circuit and their recent
retirement rate. Every form feature looks only at earlier races, so there is no
leakage from the race being predicted.

The race page compares the predicted order with the real one: a driver who
finished well above their prediction outperformed what the grid and form said.
That only means something if the model had not seen the result, so a race the
model was trained on is shown with its walk-forward prediction: each season is
predicted by a model fitted on the seasons before it (:func:`walk_forward`). The
fit on every season is used for races newer than its training data.

    python -m ml.position_model        # train, print metrics, save
"""

from __future__ import annotations

import json
from typing import Optional

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error

import safe_io
from config import DATA_DIR, data_path
from ml import registry

MODEL_DIR = DATA_DIR / "models"
MODEL_PATH = MODEL_DIR / "position.joblib"
METRICS_PATH = MODEL_DIR / "position.json"

FIRST_YEAR = 1990        # older eras had very different reliability and field sizes
HOLDOUT_YEARS = 2        # the latest seasons are held out for the metrics
# Recorded with the data fingerprint, so scripts/refresh.py retrains when it changes.
TRAINING_VERSION = "walk-forward-1"
FORM_RACES = 5
DNF_RACES = 10

FEATURES = [
    "grid_frac", "field_size", "driver_form", "team_form", "driver_circuit_form",
    "driver_dnf_rate", "races_started", "quali_gap_pole_pct", "quali_gap_teammate_pct",
]
QUALI_SESSIONS = ["q1", "q2", "q3"]


def _load() -> tuple[pd.DataFrame, pd.DataFrame, Optional[pd.DataFrame]]:
    read = lambda name: pd.read_csv(data_path(f"{name}.csv"), na_values=["\\N"])  # noqa: E731
    quali = read("qualifying") if data_path("qualifying.csv").is_file() else None
    return read("results"), read("races"), quali


def _lap_seconds(text: pd.Series) -> pd.Series:
    """'1:29.708' -> 89.708; anything unparseable -> NaN."""
    parts = text.astype(object).where(text.notna(), "").astype(str).str.extract(r"^(?:(\d+):)?(\d+(?:\.\d+)?)$")
    minutes = pd.to_numeric(parts[0], errors="coerce").astype(float).fillna(0.0)
    return minutes * 60 + pd.to_numeric(parts[1], errors="coerce").astype(float)


def quali_gaps(qualifying: pd.DataFrame, results: pd.DataFrame) -> pd.DataFrame:
    """Per (raceId, driverId): best qualifying lap as % slower than pole, and than the teammate.

    The best lap is the fastest of Q1/Q2/Q3. Later sessions run on a faster
    track, which flatters the drivers who reached them, but that is pace too.
    The teammate is the other driver of the same constructor in that race.
    """
    sessions = [c for c in QUALI_SESSIONS if c in qualifying]
    q = qualifying[["raceId", "driverId"]].copy()
    q["best_s"] = pd.concat([_lap_seconds(qualifying[c]) for c in sessions], axis=1).min(axis=1)
    q = q.dropna(subset=["best_s"])
    q["quali_gap_pole_pct"] = (q["best_s"] / q.groupby("raceId")["best_s"].transform("min") - 1) * 100
    teams = results[["raceId", "driverId", "constructorId"]].drop_duplicates(["raceId", "driverId"])
    q = q.merge(teams, on=["raceId", "driverId"], how="left")
    group = q.groupby(["raceId", "constructorId"])["best_s"]
    count = group.transform("count")
    # The other car's time is (team total - mine) / (cars - 1); undefined for a lone entry.
    others = ((group.transform("sum") - q["best_s"]) / (count - 1)).where(count > 1)
    q["quali_gap_teammate_pct"] = (q["best_s"] / others - 1) * 100
    return q[["raceId", "driverId", "quali_gap_pole_pct", "quali_gap_teammate_pct"]]


def build_frame(results: pd.DataFrame, races: pd.DataFrame,
                qualifying: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """One row per (race, driver) with pre-race features and the real finish."""
    df = results.merge(races[["raceId", "year", "round", "circuitId", "date"]], on="raceId")
    df = df[df["year"] >= FIRST_YEAR].copy()
    df["field_size"] = df.groupby("raceId")["driverId"].transform("count")
    # Grid 0 is a pit-lane start: behind everyone.
    df["grid_eff"] = df["grid"].where(df["grid"] > 0, df["field_size"])
    df["grid_frac"] = df["grid_eff"] / df["field_size"]
    df["finish_frac"] = df["positionOrder"] / df["field_size"]
    df["dnf"] = df["position"].isna().astype(float)
    df = df.sort_values(["date", "raceId"])

    by_driver = df.groupby("driverId")
    df["driver_form"] = by_driver["finish_frac"].transform(
        lambda s: s.shift(1).rolling(FORM_RACES, min_periods=1).mean())
    df["driver_dnf_rate"] = by_driver["dnf"].transform(
        lambda s: s.shift(1).rolling(DNF_RACES, min_periods=1).mean())
    df["races_started"] = by_driver.cumcount()
    df["driver_circuit_form"] = df.groupby(["driverId", "circuitId"])["finish_frac"].transform(
        lambda s: s.shift(1).expanding().mean())

    team_race = df.groupby(["constructorId", "raceId", "date"], as_index=False)["finish_frac"].mean()
    team_race = team_race.sort_values(["date", "raceId"])
    team_race["team_form"] = team_race.groupby("constructorId")["finish_frac"].transform(
        lambda s: s.shift(1).rolling(FORM_RACES, min_periods=1).mean())
    df = df.merge(team_race[["constructorId", "raceId", "team_form"]], on=["constructorId", "raceId"], how="left")
    # Missing qualifying (no file, pre-1994, no time set) stays NaN; the model handles NaN.
    if qualifying is not None and not qualifying.empty:
        df = df.merge(quali_gaps(qualifying, results), on=["raceId", "driverId"], how="left")
    else:
        df["quali_gap_pole_pct"] = df["quali_gap_teammate_pct"] = np.nan
    return df


def _model() -> HistGradientBoostingRegressor:
    return HistGradientBoostingRegressor(
        loss="absolute_error", max_iter=300, learning_rate=0.05,
        min_samples_leaf=50, l2_regularization=1.0, random_state=0,
    )


def _ranked(df: pd.DataFrame, predicted_frac: np.ndarray) -> pd.Series:
    """Turn predicted finish fractions into a 1..N order within each race."""
    return (pd.Series(predicted_frac, index=df.index)
            .groupby(df["raceId"]).rank(method="first", na_option="bottom").astype(int))


def walk_forward(df: pd.DataFrame) -> dict[int, dict[int, float]]:
    """{raceId: {driverId: finish fraction}} for every race in ``df``, none of them seen in training.

    One fit per season, on the seasons before it. The first season has nothing
    before it, so its races map to an empty dict: no honest prediction exists.
    """
    out: dict[int, dict[int, float]] = {int(race_id): {} for race_id in df["raceId"].unique()}
    for year in sorted(df["year"].unique())[1:]:
        before, season = df[df["year"] < year], df[df["year"] == year]
        # A feature with no values yet (qualifying times start in 1994) cannot be fitted on.
        used = [f for f in FEATURES if before[f].nunique() > 1]
        predicted = _model().fit(before[used], before["finish_frac"]).predict(season[used])
        for race_id, driver_id, frac in zip(season["raceId"], season["driverId"], predicted):
            out[int(race_id)][int(driver_id)] = float(frac)
    return out


def train(frame: Optional[pd.DataFrame] = None) -> tuple[HistGradientBoostingRegressor, dict]:
    df = frame if frame is not None else build_frame(*_load())
    last = int(df["year"].max())
    test_mask = df["year"] > last - HOLDOUT_YEARS
    tr, te = df[~test_mask], df[test_mask]

    model = _model().fit(tr[FEATURES], tr["finish_frac"])
    te_rank = _ranked(te, model.predict(te[FEATURES]))
    grid_rank = te.groupby("raceId")["grid_eff"].rank(method="first").astype(int)
    actual = te["positionOrder"]
    spearman = pd.DataFrame({"p": te_rank, "a": actual, "r": te["raceId"]}).groupby("r").apply(
        lambda g: g["p"].corr(g["a"], method="spearman"), include_groups=False).mean()

    final = _model().fit(df[FEATURES], df["finish_frac"])
    # Kept on the model so the two are always saved, promoted and loaded together.
    final.walk_forward_ = walk_forward(df)
    metrics = {
        "holdout_years": [last - HOLDOUT_YEARS + 1, last],
        "train_rows": int(len(tr)),
        "test_rows": int(len(te)),
        "mae_positions": round(float(mean_absolute_error(actual, te_rank)), 3),
        "grid_baseline_mae_positions": round(float(mean_absolute_error(actual, grid_rank)), 3),
        "mean_spearman": round(float(spearman), 3),
        "features": FEATURES,
    }
    return final, metrics


def save(model, metrics: dict) -> None:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    safe_io.write_json(METRICS_PATH, metrics)
    safe_io.dump_joblib(model, MODEL_PATH)  # last: its mtime is what the app watches


_live = registry.Artifact(lambda: MODEL_PATH, joblib.load)
_cache: dict = {}


def _artifacts():
    """Model, metrics and feature frame; all three reload together after a retrain."""
    model = _live.get()
    if model is None:
        return None, None, None
    if _cache.get("version") != _live.version:
        _cache["metrics"] = json.loads(METRICS_PATH.read_text()) if METRICS_PATH.is_file() else None
        _cache["frame"] = build_frame(*_load())
        _cache["version"] = _live.version
    return model, _cache["metrics"], _cache["frame"]


def predict_race(race_id: int) -> Optional[dict]:
    """Predicted vs actual finishing order for one race, or None without a model/data.

    ``in_sample`` is True for a model saved before walk-forward predictions were
    stored: it still loads, but it was trained on the races it is asked about.
    """
    model, metrics, frame = _artifacts()
    if model is None:
        return None
    race = frame[frame["raceId"] == race_id]
    if race.empty:
        return None
    past = getattr(model, "walk_forward_", None)
    if past is not None and race_id in past:
        if not past[race_id]:
            return None  # the first season: no earlier one to learn from
        predicted = race["driverId"].map(past[race_id])
    else:
        predicted = _predict_with(model, race)
    race = race.assign(predicted=_ranked(race, predicted.to_numpy()))
    rows = [{
        "driverId": int(r.driverId),
        "grid": int(r.grid_eff),
        "predicted": int(r.predicted),
        "actual": int(r.positionOrder),
        "finished": not bool(r.dnf),
        "beat_prediction_by": int(r.predicted - r.positionOrder),
    } for r in race.sort_values("predicted").itertuples()]
    return {"raceId": int(race_id), "drivers": rows, "model": metrics, "in_sample": past is None}


def _predict_with(model, race: pd.DataFrame) -> pd.Series:
    # Predict with the features the saved model was trained on, not this module's
    # current list: a model reloaded after a retrain may predate or postdate the code.
    used = list(getattr(model, "feature_names_in_", FEATURES))
    missing = [f for f in used if f not in race.columns]
    if missing:
        raise RuntimeError(f"the saved model needs features this code does not build: {missing}; "
                           "retrain it or deploy the matching code")
    return pd.Series(model.predict(race[used]), index=race.index)


if __name__ == "__main__":
    m, met = train()
    save(m, met)
    print(json.dumps(met, indent=2))
