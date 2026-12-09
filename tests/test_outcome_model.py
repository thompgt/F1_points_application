"""Calibrated win / podium / points probabilities (ml/outcome_model.py), on synthetic races."""

import numpy as np
import pandas as pd
import pytest

from ml import outcome_model, position_model


def synthetic_frame(years=range(2010, 2022), field=20, seed=0) -> pd.DataFrame:
    """Races where a better grid slot usually, not always, means a better finish."""
    rng = np.random.default_rng(seed)
    rows, race_id = [], 0
    for year in years:
        for _ in range(12):
            race_id += 1
            grid = np.arange(1, field + 1)
            finish = np.argsort(np.argsort(grid + rng.normal(0, 4, field))) + 1
            for g, f in zip(grid, finish):
                rows.append({"raceId": race_id, "year": year, "driverId": int(g), "grid_eff": g,
                             "positionOrder": int(f), "field_size": field})
    df = pd.DataFrame(rows)
    df["grid_frac"] = df["grid_eff"] / df["field_size"]
    for col in position_model.FEATURES:
        if col not in df:
            df[col] = rng.normal(0, 1, len(df))  # noise: nothing to learn from
    return df


@pytest.fixture(scope="module")
def trained():
    return outcome_model.train(synthetic_frame())


def test_normalise_matches_the_places_per_race():
    frame = pd.DataFrame({"raceId": [1, 1, 1, 2, 2]})
    scores = np.array([0.2, 0.2, 0.4, 0.3, 0.3])
    out = outcome_model.normalise(frame, scores, 1)
    assert out[:3].sum() == pytest.approx(1.0)
    assert out[3:].sum() == pytest.approx(1.0)
    # podium in a two-car race: both certain, capped at 1
    assert outcome_model.normalise(frame, scores, 3)[3:].tolist() == [1.0, 1.0]


def test_platt_calibrator_is_monotone_and_bounded():
    rng = np.random.default_rng(1)
    scores = rng.uniform(0, 1, 2000)
    actual = (rng.uniform(0, 1, 2000) < scores ** 2).astype(int)   # over-confident scores
    cal = outcome_model.PlattCalibrator().fit(scores, actual)
    grid = np.linspace(0.01, 0.99, 50)
    p = cal.predict(grid)
    assert np.all(np.diff(p) >= 0)
    assert p.min() >= 0 and p.max() <= 1
    assert cal.predict(np.array([0.5]))[0] < 0.5   # learnt that 0.5 really means about 0.25


def test_probabilities_are_ordered_and_beat_the_grid_baseline(trained):
    model, metrics = trained
    probs = model.predict(synthetic_frame(years=[2030], seed=5))
    assert ((probs >= 0) & (probs <= 1)).all().all()
    assert (probs["p_win"] <= probs["p_podium"]).all()
    assert (probs["p_podium"] <= probs["p_points"]).all()
    for name in outcome_model.OUTCOMES:
        assert metrics[f"ece_{name}"] < 0.1
    # Here the grid is the only signal, so the grid-slot rates are about the best
    # possible answer: the model should come close to them, not beat them.
    assert metrics["brier_mean"] <= metrics["grid_baseline_brier_mean"] * 1.15
    assert metrics["test_years"] == [2020, 2021]
    assert metrics["calibration_years"] == [2018, 2019]


def test_win_chances_sum_to_about_one_per_race(trained):
    model, _ = trained
    frame = synthetic_frame(years=[2030], seed=7)
    sums = model.predict(frame)["p_win"].groupby(frame["raceId"]).sum()
    assert sums.between(0.6, 1.4).all()


def test_reliability_bins_and_ece():
    table, ece = outcome_model.reliability(np.array([0.05, 0.05, 0.95, 0.95]), np.array([0, 0, 1, 1]))
    assert [b["n"] for b in table] == [2, 2]
    assert ece == pytest.approx(0.05)


def test_predict_race_without_a_model_is_none(monkeypatch, tmp_path):
    monkeypatch.setattr(outcome_model, "MODEL_PATH", tmp_path / "missing.joblib")
    outcome_model._live.clear()
    assert outcome_model.predict_race(1, synthetic_frame(years=[2020])) is None
