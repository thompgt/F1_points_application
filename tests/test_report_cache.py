"""The season-report cache: what its key depends on, and what never goes into it.

Runs on a tiny synthetic season, without data/, an LLM or the network.
"""

from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import cloud_llm
import f1_data
import mcp_server
import season_simulator
from main import app
from routers import simulation


def dataset(rounds=1):
    races = pd.DataFrame({"raceId": range(1, rounds + 1), "year": 1988, "round": range(1, rounds + 1),
                          "name": [f"GP {r}" for r in range(1, rounds + 1)], "date": "1988-04-03"})
    results = pd.DataFrame([
        {"resultId": race * 10 + d, "raceId": race, "driverId": d, "constructorId": 1, "grid": d, "position": d,
         "positionText": str(d), "positionOrder": d, "points": 0, "laps": 60, "rank": d}
        for race in races["raceId"] for d in (1, 2)])
    drivers = pd.DataFrame({"driverId": [1, 2], "surname": ["Prost", "Senna"], "forename": ["Alain", "Ayrton"]})
    constructors = pd.DataFrame({"constructorId": [1], "name": ["McLaren"]})
    standings = pd.DataFrame({"raceId": [1], "driverId": [1], "points": [9], "position": [1]})
    return results, races, drivers, pd.DataFrame({"year": [1988]}), constructors, standings


@pytest.fixture
def season(monkeypatch, tmp_path):
    """A client over the synthetic season; ``season.data`` can be swapped, ``season.summary`` is the LLM's answer."""
    class Season:
        data = dataset()
        summary = {"success": True, "text": "A fine season."}
        client = TestClient(app)

        def report(self, points, **extra):
            resp = self.client.post("/api/simulate-season",
                                    json={"season_year": 1988, "points_system": points, **extra})
            assert resp.status_code == 200, resp.text
            return resp.content.decode()

        def exports(self):
            return sorted(p.name for p in Path("exports").glob("*.pdf"))

    s = Season()

    def write_pdf(self, year, standings, system, summary, images, charts, path):
        Path(path).write_text(f"{summary} {[row['adjusted_points'] for row in standings['standings']]}")
        return True

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GCS_BUCKET_NAME", raising=False)
    monkeypatch.setattr(f1_data, "load_data", lambda: s.data)
    monkeypatch.setattr(cloud_llm, "generate_ai_text", lambda **kw: s.summary)
    for chart in ("create_cumulative_points_chart", "create_points_distribution_chart",
                  "create_constructors_cumulative_chart"):
        monkeypatch.setattr(simulation, chart, lambda *a: "{}")
    simulator = season_simulator.SeasonSimulator
    monkeypatch.setattr(simulator, "query_season_context", lambda self, *a: "")
    monkeypatch.setattr(simulator, "scrape_season_images", lambda self, *a, **kw: [])
    monkeypatch.setattr(simulator, "create_pdf_report", write_pdf)
    f1_data._build_enriched_results.cache_clear()
    yield s
    f1_data._build_enriched_results.cache_clear()


def test_two_custom_systems_get_their_own_reports(season):
    assert season.report([10, 5, 1]).endswith("[10.0, 5.0]")
    assert season.report([50, 1]).endswith("[50.0, 1.0]")
    assert len(season.exports()) == 2


def test_the_same_rules_are_served_from_the_cache(season):
    season.report([10, 5, 1])
    season.summary = {"success": True, "text": "Rewritten."}
    assert season.report([10, 5, 1, 0]).startswith("A fine season.")


def test_a_newly_imported_round_gets_a_fresh_report(season):
    season.report([10, 5])
    season.data = dataset(rounds=2)
    f1_data._build_enriched_results.cache_clear()
    assert season.report([10, 5]).endswith("[20.0, 10.0]")


def test_another_seasons_data_leaves_the_key_alone(season):
    before = f1_data.report_blob_name(1988, [10, 5])
    results, races, drivers, seasons, constructors, standings = dataset(rounds=2)
    races.loc[races["raceId"] == 2, "year"] = 1989
    season.data = results, races, drivers, seasons, constructors, standings
    assert f1_data.report_blob_name(1988, [10, 5]) == before


def test_a_report_without_its_ai_summary_is_returned_but_not_cached(season):
    season.summary = {"success": False, "text": None, "error": "no provider"}
    assert season.report([10, 5]).startswith("Error generating AI summary")
    assert season.exports() == []
    season.summary = {"success": True, "text": "A fine season."}
    assert season.report([10, 5]).startswith("A fine season.")


def test_a_failed_regeneration_keeps_the_good_report(season):
    season.report([10, 5])
    season.summary = {"success": False, "text": None, "error": "no provider"}
    season.report([10, 5], force_regenerate=True)
    assert season.report([10, 5]).startswith("A fine season.")


@pytest.mark.parametrize("posted, lookup", [
    (None, {}),
    (None, {"points_system_name": "2019-2024"}),
    ([10, 6, 4, 3, 2, 1], {"points_system_name": "1991-2002"}),
    ([8, 6, 4, 3, 2], {"points_system_name": "1950"}),
    ([50, 1], {"points_system": [50, 1]}),
])
def test_the_mcp_lookup_finds_the_report_the_api_wrote(season, posted, lookup):
    assert mcp_server.get_season_report_url(1988, **lookup)["available"] is False
    season.report(posted)
    found = mcp_server.get_season_report_url(1988, **lookup)
    assert found["available"] is True and found["filename"] in season.exports()


def test_the_mcp_lookup_rejects_an_unknown_system_name():
    with pytest.raises(ValueError, match="Unknown points system"):
        mcp_server.get_season_report_url(1988, "1981-1990")
