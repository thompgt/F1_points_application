"""Tests for the race ML modules.

Most of these run on small synthetic races so they work without data/ (and
therefore in CI). The few that need the real datasets or trained models are
marked needs_data.
"""

import numpy as np
import pandas as pd
import pytest
from sklearn.linear_model import LinearRegression

from ml import features, race_rag, strategy, tyre_store


def synthetic_race(race_id=1, drivers=3, total_laps=40, stop_lap=20, sc_lap=None, wear=0.08):
    """Laps for a few drivers: fuel burn, linear wear, one stop, optional SC lap."""
    rows = []
    for d in range(1, drivers + 1):
        stint, life = 1, 0
        for lap in range(1, total_laps + 1):
            life += 1
            t = 90.0 + d * 0.3 + features.FUEL_S_PER_LAP * (total_laps - lap) + wear * life
            if sc_lap and lap == sc_lap:
                t *= 1.4
            pit_in = int(lap == stop_lap)
            pit_out = int(lap == stop_lap + 1)
            rows.append({
                "raceId": race_id, "driverId": d, "code": f"D{d}", "lap": lap,
                "lap_time_s": t + (20 if pit_in or pit_out else 0), "compound": "UNKNOWN",
                "tyre_life": float(life), "stint": stint, "fresh_tyre": 1, "pit_in": pit_in,
                "pit_out": pit_out, "track_status": None, "position": float(d),
                "is_accurate": int(lap > 1 and not pit_in and not pit_out),
                "year": 2024, "round": 1, "circuitId": 3, "total_laps": total_laps,
                "air_temp": None, "track_temp": None, "rainfall": 0, "pit_loss_s": 22.0, "source": "ergast",
            })
            if pit_in:
                stint, life = stint + 1, 0
    return pd.DataFrame(rows)


def test_safety_car_laps_are_detected_and_dropped():
    laps = synthetic_race(sc_lap=12)
    assert set(features.neutralised_laps(laps)["lap"]) == {12}
    assert 12 not in set(features.build_features(laps)["lap"])


def test_delta_measures_wear_within_the_stint():
    """Fuel is corrected out, so delta grows by the wear rate per lap of tyre age."""
    df = features.build_features(synthetic_race(wear=0.08))
    slope = LinearRegression().fit(df[["tyre_life"]], df["delta_s"]).coef_[0]
    assert slope == pytest.approx(0.08, abs=0.01)
    first = df[df["tyre_life"] <= 4]["delta_s"].abs()
    assert first.max() < 0.2, "a stint's first laps are its reference"


def test_in_and_out_laps_are_not_training_rows():
    df = features.build_features(synthetic_race(stop_lap=20))
    assert not {20, 21} & set(df["lap"])


def test_ergast_laps_rebuild_stints_from_pit_stops():
    lap_times = pd.DataFrame({
        "raceId": 7, "driverId": 1, "lap": range(1, 11),
        "position": 1, "milliseconds": [90000] * 10,
    })
    drivers = pd.DataFrame({"driverId": [1], "driverRef": ["max_verstappen"], "code": ["VER"]})
    laps = tyre_store.laps_frame_from_ergast(7, lap_times, [{"driverId": "max_verstappen", "lap": "4"}], drivers)
    assert laps.loc[laps["lap"] == 4, ["stint", "tyre_life", "pit_in"]].values.tolist() == [[1, 4.0, 1]]
    assert laps.loc[laps["lap"] == 5, ["stint", "tyre_life", "pit_out"]].values.tolist() == [[2, 1.0, 1]]


class _LinearWear:
    """Stands in for the trained model: wear grows linearly with tyre age."""

    def __init__(self, rate):
        self.rate = rate

    def predict(self, X):
        return self.rate * X["tyre_life"].to_numpy(dtype=float)


def _curve(rate, laps):
    return strategy.WearCurve(_LinearWear(rate), laps, 1, "UNKNOWN", None)


def test_plan_cost_adds_wear_and_pit_loss():
    curve = _curve(0.1, 10)
    # One 10-lap stint: 0.1 * (1+...+10) = 5.5
    assert strategy.plan_cost(curve, (), 10, 20.0, set()) == pytest.approx(5.5)
    # Stop after lap 5: two 5-lap stints (1.5 each) + one pit loss
    assert strategy.plan_cost(curve, (5,), 10, 20.0, set()) == pytest.approx(23.0)
    # The same stop under safety car costs half the pit loss
    assert strategy.plan_cost(curve, (5,), 10, 20.0, {5}) == pytest.approx(13.0)


def test_high_wear_makes_more_stops_optimal():
    """With fierce wear an extra stop pays for itself; with mild wear it does not."""
    def best(rate):
        curve = _curve(rate, 60)
        return min(candidate for candidate in
                   ((strategy.plan_cost(curve, p, 60, 22.0, set()), p) for p in strategy.candidate_plans(60)))[1]
    assert len(best(0.02)) == 1
    assert len(best(0.5)) >= 2


def test_one_stop_optimum_is_mid_race_with_linear_wear():
    curve = _curve(0.1, 50)
    best = min((strategy.plan_cost(curve, p, 50, 22.0, set()), p) for p in strategy.candidate_plans(50) if len(p) == 1)
    assert best[1] == (25,)


def test_candidate_plans_respect_min_stint():
    for plan in strategy.candidate_plans(30):
        bounds = (0, *plan, 30)
        assert all(b - a >= strategy.MIN_STINT for a, b in zip(bounds, bounds[1:]))


def test_actual_stops_ignore_a_final_lap_entry():
    laps = pd.DataFrame({"lap": [10, 30, 50], "pit_in": [1, 1, 1]})
    assert strategy.actual_stops(laps, 50) == (10, 30)


def test_retriever_honours_the_year_in_the_question():
    docs = [
        {"id": "a", "raceId": 1, "year": 2019, "title": "2019 Monaco", "text": "2019 Monaco Grand Prix. Winner: Lewis Hamilton."},
        {"id": "b", "raceId": 2, "year": 2021, "title": "2021 Monaco", "text": "2021 Monaco Grand Prix. Winner: Max Verstappen."},
        {"id": "c", "raceId": 3, "year": 2021, "title": "2021 Monza", "text": "2021 Italian Grand Prix at Monza. Winner: Daniel Ricciardo."},
    ]
    r = race_rag.Retriever.build(docs)
    assert r.search("Who won Monaco in 2021?")[0][1]["id"] == "b"
    assert r.search("Monaco 2019 winner")[0][1]["id"] == "a"


def test_rag_prompt_carries_the_notes_and_question():
    hits = [(0.9, {"title": "2019 Monaco", "text": "Winner: Lewis Hamilton."})]
    prompt = race_rag.build_prompt("Who won?", hits)
    assert "Winner: Lewis Hamilton." in prompt and prompt.endswith("Question: Who won?")


def test_rag_answer_falls_back_to_notes_without_an_llm(monkeypatch):
    docs = [{"id": "a", "raceId": 1, "year": 2019, "title": "2019 Monaco",
             "text": "2019 Monaco Grand Prix. Pole position: Lewis Hamilton."}]
    monkeypatch.setattr(race_rag, "_loaded", race_rag.Retriever.build(docs))
    failing = type("LLM", (), {"generate": lambda self, **kw: {"success": False, "text": None}})()
    out = race_rag.answer("pole at Monaco 2019", failing)
    assert out["llm"] is None and "Pole position: Lewis Hamilton" in out["reply"]
    assert out["sources"][0]["raceId"] == 1


def test_rag_answer_uses_the_llm_reply():
    docs = [{"id": "a", "raceId": 1, "year": 2019, "title": "2019 Monaco", "text": "2019 Monaco Grand Prix."}]
    race_rag._loaded = race_rag.Retriever.build(docs)
    try:
        llm = type("LLM", (), {"generate": lambda self, **kw: {
            "success": True, "text": "Hamilton.", "provider": "fake", "model": "m"}})()
        out = race_rag.answer("Monaco 2019", llm)
        assert out["reply"] == "Hamilton." and out["llm"]["provider"] == "fake"
    finally:
        race_rag._loaded = None


def test_strategy_endpoint_reports_missing_data(monkeypatch, tmp_path):
    from ml import degradation
    from routers.race_ml import race_strategy

    monkeypatch.setattr(degradation, "load", lambda: object())
    monkeypatch.setattr(tyre_store, "DB_PATH", tmp_path / "none.db")
    body = race_strategy(1121, data=(None,) * 6)
    assert body["available"] is False and "tyre data" in body["reason"]


def test_strategy_endpoint_reports_an_untrained_model(monkeypatch):
    from ml import degradation
    from routers.race_ml import race_strategy

    monkeypatch.setattr(degradation, "load", lambda: None)
    body = race_strategy(1121, data=(None,) * 6)
    assert body["available"] is False and "not been trained" in body["reason"]


@pytest.mark.needs_data
def test_position_features_only_look_backwards():
    from ml import position_model

    frame = position_model.build_frame(*position_model._load())
    first = frame.sort_values("date").groupby("driverId").head(1)
    assert first["driver_form"].isna().all(), "a debut has no form"
    assert np.isfinite(frame["grid_frac"]).all()


def test_quali_gaps_to_pole_and_teammate():
    from ml import position_model

    quali = pd.DataFrame({
        "raceId": [1, 1, 1, 1],
        "driverId": [10, 11, 20, 21],
        "q1": ["1:31.000", "1:31.500", "1:32.000", None],
        "q2": ["1:30.000", None, None, None],
        "q3": [None, None, None, None],
    })
    results = pd.DataFrame({"raceId": [1] * 4, "driverId": [10, 11, 20, 21], "constructorId": [1, 1, 2, 2]})
    gaps = position_model.quali_gaps(quali, results).set_index("driverId")
    assert gaps.loc[10, "quali_gap_pole_pct"] == 0           # best of Q1/Q2 is pole
    assert gaps.loc[11, "quali_gap_pole_pct"] == pytest.approx(1.5 / 90 * 100)
    assert gaps.loc[10, "quali_gap_teammate_pct"] == pytest.approx((90 / 91.5 - 1) * 100)
    assert np.isnan(gaps.loc[20, "quali_gap_teammate_pct"])  # teammate set no time
    assert 21 not in gaps.index


def test_position_frame_without_qualifying_keeps_the_columns():
    from ml import position_model

    races = pd.DataFrame({"raceId": [1], "year": [2024], "round": [1], "circuitId": [1], "date": ["2024-03-01"]})
    results = pd.DataFrame({"raceId": [1, 1], "driverId": [1, 2], "constructorId": [1, 1], "grid": [1, 2],
                            "positionOrder": [1, 2], "position": [1, 2]})
    frame = position_model.build_frame(results, races)
    assert set(position_model.FEATURES) <= set(frame.columns)
    assert frame["quali_gap_pole_pct"].isna().all()


def test_prediction_uses_the_saved_models_own_features(monkeypatch):
    from ml import position_model

    races = pd.DataFrame({"raceId": [1], "year": [2024], "round": [1], "circuitId": [1], "date": ["2024-03-01"]})
    results = pd.DataFrame({"raceId": [1, 1], "driverId": [1, 2], "constructorId": [1, 1], "grid": [2, 1],
                            "positionOrder": [1, 2], "position": [1, 2]})
    frame = position_model.build_frame(results, races)

    class OldModel:  # trained before the qualifying features existed
        feature_names_in_ = np.array(["grid_frac"])

        def predict(self, X):
            assert list(X.columns) == ["grid_frac"]
            return X["grid_frac"].to_numpy()

    monkeypatch.setattr(position_model, "_artifacts", lambda: (OldModel(), None, frame))
    assert [d["predicted"] for d in position_model.predict_race(1)["drivers"]] == [1, 2]

    OldModel.feature_names_in_ = np.array(["grid_frac", "a_feature_from_the_future"])
    with pytest.raises(RuntimeError, match="a_feature_from_the_future"):
        position_model.predict_race(1)


def _position_frame(**kwargs):
    from test_outcome_model import synthetic_frame

    frame = synthetic_frame(**kwargs)
    return frame.assign(finish_frac=frame["positionOrder"] / frame["field_size"], dnf=0.0)


@pytest.fixture(scope="module")
def walk_forward_models():
    """The same four seasons trained twice, the second time with the last one's results reversed."""
    from ml import position_model

    frame = _position_frame(years=range(2010, 2014))
    last = frame["year"] == 2013
    flipped = frame.copy()
    flipped.loc[last, "positionOrder"] = 21 - frame.loc[last, "positionOrder"]
    flipped["finish_frac"] = flipped["positionOrder"] / flipped["field_size"]
    return frame, position_model.train(frame)[0], position_model.train(flipped)[0]


def _predicted(monkeypatch, model, frame, race_id):
    from ml import position_model

    monkeypatch.setattr(position_model, "_artifacts", lambda: (model, None, frame))
    out = position_model.predict_race(race_id)
    return out and {d["driverId"]: d["predicted"] for d in out["drivers"]}


def test_a_past_race_is_predicted_without_its_own_result(walk_forward_models, monkeypatch):
    """Changing what happened in a season must not change what was predicted for it."""
    frame, model, flipped = walk_forward_models
    for race_id in frame.loc[frame["year"] == 2013, "raceId"].unique():
        assert _predicted(monkeypatch, model, frame, race_id) == _predicted(monkeypatch, flipped, frame, race_id)


def test_a_race_newer_than_the_training_data_uses_the_full_fit(walk_forward_models, monkeypatch):
    from ml import position_model

    frame, model, _ = walk_forward_models
    new = _position_frame(years=[2014], seed=3).assign(raceId=lambda f: f["raceId"] + 1000)
    race = new[new["raceId"] == 1001]
    expected = position_model._ranked(race, model.predict(race[position_model.FEATURES]))
    assert _predicted(monkeypatch, model, new, 1001) == dict(zip(race["driverId"], expected))


def test_the_first_season_has_no_prediction(walk_forward_models, monkeypatch):
    frame, model, _ = walk_forward_models
    assert _predicted(monkeypatch, model, frame, frame["raceId"].iloc[0]) is None


def test_walk_forward_predictions_survive_saving_and_old_models_are_flagged(walk_forward_models, monkeypatch, tmp_path):
    import joblib
    from ml import position_model

    frame, model, _ = walk_forward_models
    joblib.dump(model, tmp_path / "m.joblib")
    loaded = joblib.load(tmp_path / "m.joblib")
    race_id = int(frame["raceId"].iloc[-1])
    monkeypatch.setattr(position_model, "_artifacts", lambda: (loaded, None, frame))
    assert position_model.predict_race(race_id)["in_sample"] is False
    del loaded.walk_forward_   # a model saved before they existed
    assert position_model.predict_race(race_id)["in_sample"] is True


def test_refresh_retrains_a_model_from_before_walk_forward(monkeypatch):
    from ml import position_model, registry
    from scripts import refresh

    live = {"position": {"data_fingerprint": "abc"}}   # same data, older training code
    monkeypatch.setattr(registry, "fingerprint", lambda paths: "abc")
    monkeypatch.setattr(registry, "read_manifest", lambda *a: live)
    monkeypatch.setattr(position_model, "train", lambda: ("model", {}))
    monkeypatch.setattr(refresh, "_promote", lambda name, *a: live.update(position={"data_fingerprint": a[-2]}) or "promoted")
    assert refresh.refresh_position_model(force=False) == "promoted"
    assert refresh.refresh_position_model(force=False) == "unchanged data, skipped"


def test_walk_forward_copes_with_a_feature_that_starts_later():
    """Qualifying times begin in 1994: the first fits see nothing but NaN in those columns."""
    from ml import position_model

    frame = _position_frame(years=range(2010, 2013))
    frame.loc[frame["year"] < 2012, "quali_gap_pole_pct"] = np.nan
    predicted = position_model.walk_forward(frame)
    assert all(len(predicted[r]) == 20 for r in frame.loc[frame["year"] > 2010, "raceId"].unique())
