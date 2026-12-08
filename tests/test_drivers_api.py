"""The Drivers API: records, profiles, race logs and career head-to-heads."""

import pytest
from fastapi.testclient import TestClient

from main import app

# Every test here reads the local datasets in data/ (not in git).
pytestmark = pytest.mark.needs_data

client = TestClient(app)


def _board(payload, key):
    return next(b for b in payload["boards"] if b["key"] == key)


def test_official_records_have_the_seven_title_tie():
    resp = client.get("/api/driver-records")
    assert resp.status_code == 200
    data = resp.json()
    leaders = {r["ref"] for r in _board(data, "titles")["rows"] if r["rank"] == 1}
    assert leaders == {"hamilton", "michael_schumacher"}
    assert data["systems"][0]["key"] == "official"


def test_rescored_records_carry_the_official_figure_alongside():
    data = client.get("/api/driver-records", params={"system": "modern"}).json()
    top = _board(data, "points")["rows"][0]
    assert top["ref"] == "hamilton"
    assert top["official"] < top["value"]  # 25-18-15 inflates every era before 2010


def test_unknown_or_custom_system_is_rejected():
    assert client.get("/api/driver-records", params={"system": "custom"}).status_code == 422
    assert client.get("/api/driver/hamilton", params={"system": "nope"}).status_code == 422


def test_profile_season_table_and_totals():
    data = client.get("/api/driver/hamilton").json()
    years = [s["year"] for s in data["seasons"]]
    assert years[0] == 2007 and years == sorted(years)
    titles = [s["year"] for s in data["seasons"] if s["champion"]]
    assert titles == [2008, 2014, 2015, 2017, 2018, 2019, 2020]
    assert data["career"]["titles"] == 7
    assert data["career"]["wins"] == sum(s["wins"] for s in data["seasons"])
    rosberg = next(t for t in data["teammate_totals"] if t["teammate_ref"] == "rosberg")
    assert (rosberg["first_year"], rosberg["last_year"]) == (2013, 2016)


def test_profile_marks_seasons_the_driver_led():
    data = client.get("/api/driver/max_verstappen").json()
    s2023 = next(s for s in data["seasons"] if s["year"] == 2023)
    assert "wins" in s2023["led"] and "points" in s2023["led"]


def test_unknown_driver_is_404():
    assert client.get("/api/driver/not_a_driver").status_code == 404


def test_season_log_lists_every_round_with_the_teammate():
    data = client.get("/api/driver/hamilton/season/2016").json()
    assert len(data["races"]) == 21
    assert {r["teammate_ref"] for r in data["races"]} == {"rosberg"}
    assert [r["round"] for r in data["races"]] == list(range(1, 22))


def test_versus_counts_both_ways():
    data = client.get("/api/driver/hamilton/versus/rosberg").json()
    assert data["races_together"] > 150  # 2007-2016
    assert sum(data["ahead"]) == data["races_together"]
    assert data["races_as_teammates"] == 78
    assert client.get("/api/driver/hamilton/versus/hamilton").status_code == 422
