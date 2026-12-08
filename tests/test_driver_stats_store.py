"""driver_stats_store: computes each (system, season) block once, then only what changed."""

import pandas as pd
import pytest
from sqlalchemy import create_engine

from config import data_path

import driver_stats as ds
import driver_stats_store as store

# Every test here reads the local datasets in data/ (not in git).
pytestmark = pytest.mark.needs_data

NA = ["\\N"]


@pytest.fixture(scope="module")
def frames():
    load = lambda name: pd.read_csv(data_path(f"{name}.csv"), na_values=NA)  # noqa: E731
    results, races, drivers = load("results"), load("races"), load("drivers")
    seasons, constructors, standings = load("seasons"), load("constructors"), load("driver_standings")
    # A few seasons keep the test quick; the logic does not care how many.
    keep = races["year"].isin([1988, 2020, 2021])
    races = races[keep]
    results = results[results["raceId"].isin(races["raceId"])]
    standings = standings[standings["raceId"].isin(races["raceId"])]
    return results, races, drivers, seasons, constructors, standings


@pytest.fixture
def engine(tmp_path):
    return create_engine(f"sqlite:///{tmp_path / 'stats.db'}")


def test_first_run_computes_everything_second_run_nothing(frames, engine):
    first = store.ensure_fresh(frames, engine)
    assert set(first) == set(store.BLOCKS)
    assert all(years == [1988, 2020, 2021] for years in first.values())
    assert store.ensure_fresh(frames, engine) == {}


def test_adding_a_season_computes_only_that_season(frames, engine):
    results, races, drivers, seasons, constructors, standings = frames
    without = races[races["year"] != 2021]
    older = (results[results["raceId"].isin(without["raceId"])], without, drivers, seasons,
             constructors, standings[standings["raceId"].isin(without["raceId"])])
    store.ensure_fresh(older, engine)

    added = store.ensure_fresh(frames, engine)
    assert added == {block: [2021] for block in store.BLOCKS}


def test_stored_rows_round_trip(frames, engine):
    store.ensure_fresh(frames, engine)
    seasons, battles = store.load(engine)
    direct = ds.driver_seasons("official", [1988, 2020, 2021], frames[0], frames[1], frames[4], frames[5])
    stored = seasons[seasons["system"] == "official"].sort_values(["year", "position", "driverId"], na_position="last")
    assert len(stored) == len(direct)
    assert stored["points"].sum() == pytest.approx(direct["points"].sum())
    assert set(battles["year"]) == {1988, 2020, 2021}


def test_get_caches_per_dataset(frames, engine):
    store.clear_cache()
    first = store.get(frames, engine)
    assert store.get(frames, engine) is first
    store.clear_cache()
