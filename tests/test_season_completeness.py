"""Who counts as champion: nobody, until the season is over. Synthetic data, no data/ needed."""

import csv
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine

import constructor_stats as cs
import driver_stats as ds
import driver_stats_store as store
from ml import race_rag

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import import_jolpica as jol  # noqa: E402

THIS_YEAR = date.today().year
DRIVERS = pd.DataFrame({"driverId": [1, 2], "forename": ["Ann", "Bob"], "surname": ["Alpha", "Beta"]})
TEAMS = pd.DataFrame({"constructorId": [1, 2], "name": ["One", "Two"]})


def season(year, run, listed=None):
    """(results, races, driver standings, team standings): driver 1 wins every round run so far."""
    listed = listed or run
    races = pd.DataFrame({"raceId": [year * 100 + r for r in range(1, listed + 1)], "year": year,
                          "round": range(1, listed + 1), "name": "GP"})
    rows = [{"raceId": race, "driverId": d, "constructorId": d, "grid": d, "positionText": str(d), "positionOrder": d,
             "position": d, "points": 25 if d == 1 else 18, "laps": 50, "rank": d, "wins": 1}
            for race in races["raceId"].head(run) for d in (1, 2)]
    results = pd.DataFrame(rows)
    return results, races, results[["raceId", "driverId", "points", "position", "positionText", "wins"]], \
        results[["raceId", "constructorId", "points", "position", "positionText"]]


def planned(year, rounds):
    return pd.DataFrame({"year": [year], "rounds": [rounds]})


@pytest.mark.parametrize("run, listed, rounds, year, over", [
    (3, 3, 3, THIS_YEAR, True),            # every planned round is in, even before the year ends
    (2, 2, 3, THIS_YEAR, False),           # Jolpica import under way
    (2, 2, 3, THIS_YEAR - 1, False),       # ... and never brought up to date
    (2, 3, 3, THIS_YEAR - 1, False),       # the calendar lists a round without results
    (2, 2, None, THIS_YEAR, False),        # length unknown: not before the year is out
    (2, 2, None, THIS_YEAR - 1, True),
])
def test_only_a_finished_season_is_complete(run, listed, rounds, year, over):
    results, races, _, _ = season(year, run, listed)
    assert ds.complete_seasons(races, results, planned(year, rounds)) == ({year} if over else set())


def test_completeness_without_the_rounds_column():
    results, races, _, _ = season(2024, 2)
    old = pd.DataFrame({"year": [2024], "url": ["u"]})
    assert ds.complete_seasons(races, results, old, today=date(2024, 12, 31)) == set()
    assert ds.complete_seasons(races, results, old, today=date(2025, 1, 1)) == {2024}


@pytest.mark.parametrize("system", ["official", "modern"])
@pytest.mark.parametrize("rounds, titles", [(3, 0), (2, 1)])
def test_driver_and_constructor_titles(system, rounds, titles):
    results, races, standings, team_standings = season(2026, 2)
    drivers = ds.driver_seasons(system, 2026, results, races, TEAMS, standings, planned(2026, rounds))
    teams = cs.constructor_seasons(system, results, races, team_standings, planned(2026, rounds))
    for rows, career in ((drivers, ds.career_totals(drivers)), (teams, cs.career_totals(teams))):
        assert rows["position"].tolist() == [1, 2]      # the table itself is still shown
        assert rows["champion"].tolist() == [titles, 0]
        assert career["titles"].tolist() == [titles, 0]
        assert career["best_position"].fillna(0).tolist() == [titles, 2]
    margins = next(b for b in cs.records(teams) if b["key"] == "title_margin")
    assert len(margins["rows"]) == titles


def test_race_notes_name_a_leader_until_the_season_is_over():
    _, races, standings, _ = season(2026, 2)
    partial = race_rag.season_documents(standings, races, DRIVERS, planned(2026, 3))[0]["text"]
    assert "champion:" not in partial and "Leader after round 2: Ann Alpha" in partial
    assert "Drivers' champion: Ann Alpha" in race_rag.season_documents(standings, races, DRIVERS, planned(2026, 2))[0]["text"]


def test_stored_stats_are_recomputed_when_the_season_turns_out_to_be_over(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'stats.db'}")
    results, races, standings, _ = season(2026, 2)
    store.ensure_fresh((results, races, DRIVERS, planned(2026, 3), TEAMS, standings), engine)
    assert store.load(engine)[0]["champion"].sum() == 0
    store.ensure_fresh((results, races, DRIVERS, planned(2026, 2), TEAMS, standings), engine)
    assert store.load(engine)[0]["champion"].sum() == len(ds.SYSTEMS)


def test_the_importer_records_the_calendar_length(tmp_path, monkeypatch):
    for name, text in {
        "races.csv": "raceId,year,round,circuitId,name,date,time,url," + ",".join(f"s{i}" for i in range(10)) + "\n",
        "results.csv": "resultId,raceId," + ",".join(f"c{i}" for i in range(16)) + "\n",
        "driver_standings.csv": "driverStandingsId,raceId,driverId,points,position,positionText,wins\n",
        "constructor_standings.csv": "constructorStandingsId,raceId,constructorId,points,position,positionText,wins\n",
        "drivers.csv": 'driverId,driverRef\n1,"ann"\n',
        "constructors.csv": 'constructorId,constructorRef\n1,"one"\n',
        "circuits.csv": 'circuitId,circuitRef\n1,"monza"\n',
        "seasons.csv": 'year,url\n2024,"u"\n',
    }.items():
        (tmp_path / name).write_text(text)
    race = {"round": "1", "raceName": "GP 1", "date": "2026-03-01", "Circuit": {"circuitId": "monza"}}
    result = {"Driver": {"driverId": "ann"}, "Constructor": {"constructorId": "one"}, "position": "1",
              "positionText": "1", "status": "Finished"}

    def fake_get(path, **params):
        return {"StatusTable": {"Status": [{"status": "Finished", "statusId": "1"}]},
                "RaceTable": {"Races": [{**race, "round": str(r)} for r in (1, 2, 3)]},
                "StandingsTable": {"StandingsLists": []}}

    monkeypatch.setattr(jol, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(jol, "_get", fake_get)
    monkeypatch.setattr(jol, "_get_all", lambda *a: [{**race, "Results": [result]}])
    monkeypatch.setattr(sys, "argv", ["import_jolpica.py", "2026"])
    for _ in range(2):  # a second import replaces the row and keeps the column
        assert jol.main() == 0
    rows = list(csv.DictReader(open(tmp_path / "seasons.csv", encoding="utf-8")))
    assert [(r["year"], r["rounds"]) for r in rows] == [("2024", "\\N"), ("2026", "3")]
