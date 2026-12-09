"""Head-to-head across every comparable session (h2h_sessions.py)."""

import pandas as pd
import pytest

import h2h_sessions

RESULTS = pd.DataFrame({
    "raceId":        [1, 1, 2, 2, 3, 3],
    "driverId":      [10, 20, 10, 20, 10, 20],
    "constructorId": [1, 1, 1, 1, 1, 1],
    "grid":          [1, 2, 3, 1, 0, 2],     # race 3: driver 10 from the pit lane
    "positionOrder": [1, 2, 2, 1, 15, 3],
    "positionText":  ["1", "2", "2", "1", "R", "3"],   # race 3: driver 10 retired
    "milliseconds":  [5_400_000, 5_405_000, 5_500_000, 5_490_000, None, 5_600_000],
})
QUALI = pd.DataFrame({
    "raceId":        [1, 1, 2, 2, 3, 3],
    "driverId":      [10, 20, 10, 20, 10, 20],
    "constructorId": [1, 1, 1, 1, 1, 1],
    "position":      [1, 2, 3, 1, 12, 2],
    "q1": ["1:20.000", "1:20.500", "1:21.000", "1:20.000", "1:22.000", "1:21.000"],
    "q2": ["1:19.500", "1:19.800", "1:20.400", "1:20.000", None, "1:20.500"],   # race 3: 10 out in Q1
    "q3": ["1:19.000", "1:19.300", "1:20.300", "1:19.900", None, None],
})


@pytest.fixture
def sessions():
    return h2h_sessions.build_driver_sessions(RESULTS, QUALI)


def _row(result, session):
    return next(r for r in result["sessions"] if r["session"] == session)


def test_every_session_is_captured(sessions):
    assert set(sessions["session"]) == set(h2h_sessions.SESSIONS)


def test_only_sessions_both_drivers_ran_are_compared(sessions):
    result = h2h_sessions.compare(sessions, 10, 20)
    assert _row(result, "QUALIFYING")["comparable"] == 3
    assert _row(result, "Q3")["comparable"] == 2          # race 3: driver 10 had no Q3 time
    assert _row(result, "Q2")["comparable"] == 2
    assert _row(result, "GRID")["comparable"] == 2        # the pit-lane start is left out
    q = _row(result, "QUALIFYING")
    assert (q["driver1_ahead"], q["driver2_ahead"]) == (1, 2)


def test_race_needs_both_classified(sessions):
    race = _row(h2h_sessions.compare(sessions, 10, 20), "RACE")
    assert race["comparable"] == 2
    assert race["excluded_not_both_classified"] == 1
    assert (race["driver1_ahead"], race["driver2_ahead"]) == (1, 1)


def test_quali_pace_uses_the_deepest_common_part(sessions):
    pace = h2h_sessions.compare(sessions, 10, 20)["quali_pace"]
    assert pace["weekends"] == 3
    assert pace["by_session"] == {"Q1": 1, "Q2": 0, "Q3": 2}
    # Q3 race 1: -0.3s, Q3 race 2: +0.4s, Q1 race 3: +1.0s -> median +0.4
    assert pace["median_gap_s"] == pytest.approx(0.4)
    assert (pace["driver1_faster"], pace["driver2_faster"]) == (1, 2)


def test_season_filter_and_per_race(sessions):
    result = h2h_sessions.compare(sessions, 10, 20, race_ids=[1])
    assert _row(result, "QUALIFYING")["comparable"] == 1
    per = h2h_sessions.per_race(sessions, 10, 20)
    assert per[1] == {"quali1": 1, "quali2": 2, "gap_s": pytest.approx(-0.3), "session": "Q3"}
    assert per[3]["session"] == "Q1"


def test_without_qualifying_only_grid_and_race_remain():
    sessions = h2h_sessions.build_driver_sessions(RESULTS, None)
    assert set(sessions["session"]) == {"GRID", "RACE"}
    assert h2h_sessions.compare(sessions, 10, 20)["quali_pace"]["weekends"] == 0


def test_lap_seconds_parses_both_formats():
    out = h2h_sessions.lap_seconds(pd.Series(["1:29.708", "75.2", None, "bad"]))
    assert out.iloc[0] == pytest.approx(89.708)
    assert out.iloc[1] == pytest.approx(75.2)
    assert out.iloc[2:].isna().all()
