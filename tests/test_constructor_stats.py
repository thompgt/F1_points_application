"""constructor_stats: season rows, line-ups and records."""

import pandas as pd
import pytest

from config import data_path

import constructor_stats as cs

# Every test here reads the local datasets in data/ (not in git).
pytestmark = pytest.mark.needs_data

NA = ["\\N"]


@pytest.fixture(scope="module")
def data():
    load = lambda name: pd.read_csv(data_path(f"{name}.csv"), na_values=NA)  # noqa: E731
    return {
        "results": load("results"),
        "races": load("races"),
        "constructors": load("constructors"),
        "team_standings": load("constructor_standings"),
    }


@pytest.fixture(scope="module")
def official(data):
    return cs.constructor_seasons("official", data["results"], data["races"], data["team_standings"])


@pytest.fixture(scope="module")
def modern(data):
    return cs.constructor_seasons("modern", data["results"], data["races"], data["team_standings"])


def _id(data, ref):
    frame = data["constructors"]
    return int(frame.loc[frame["constructorRef"] == ref, "constructorId"].iloc[0])


def _row(frame, data, ref, year):
    row = frame[(frame["constructorId"] == _id(data, ref)) & (frame["year"] == year)]
    assert len(row) == 1
    return row.iloc[0]


def test_one_row_per_team_season(official):
    assert not official.duplicated(["year", "constructorId"]).any()


def test_official_champions_match_history(official, data):
    champions = official[official["champion"] == 1].set_index("year")["constructorId"]
    assert champions[1958] == _id(data, "vanwall")
    assert champions[2007] == _id(data, "ferrari")
    assert champions[2014] == _id(data, "mercedes")
    assert champions.index.min() == 1958  # no constructors' championship before


def test_mclaren_2007_keeps_its_results_but_was_excluded(official, data):
    row = _row(official, data, "mclaren", 2007)
    assert row["position_text"] == "E"
    assert row["wins"] == 8 and row["podiums"] == 24


def test_season_facts_for_a_dominant_year(official, data):
    row = _row(official, data, "mercedes", 2016)
    assert (row["wins"], row["poles"], row["one_twos"], row["races"]) == (19, 20, 8, 21)
    assert row["points"] == 765 and row["position"] == 1


def test_no_points_or_position_before_1958(official, data):
    row = _row(official, data, "ferrari", 1952)
    assert pd.isna(row["points"]) and pd.isna(row["position"])
    assert row["wins"] == 7


def test_rescoring_counts_every_car_and_ranks_every_year(modern, data):
    row = _row(modern, data, "mclaren", 2007)
    assert row["position"] == 1  # no exclusion under a rescoring
    assert modern.dropna(subset=["position"])["year"].min() == 1950
    finished = cs.complete_seasons(data["races"], data["results"])
    assert modern[modern["year"].isin(finished)].groupby("year")["champion"].sum().eq(1).all()


def test_lineups_order_by_starts(data):
    line = cs.lineups(data["results"], data["races"])
    red_bull = line[(line["year"] == 2025) & (line["constructorId"] == _id(data, "red_bull"))]
    assert red_bull["starts"].tolist() == sorted(red_bull["starts"].tolist(), reverse=True)
    assert len(red_bull) == 3  # Verstappen, Tsunoda, and Lawson's two rounds


def test_records_leaders(official, data):
    boards = {b["key"]: b for b in cs.records(official)}
    ferrari = _id(data, "ferrari")
    assert boards["titles"]["rows"][0]["constructorId"] == ferrari
    assert boards["wins"]["rows"][0]["constructorId"] == ferrari
    assert all(row["rank"] <= cs.LEADERBOARD_SIZE for row in boards["season_points"]["rows"])
