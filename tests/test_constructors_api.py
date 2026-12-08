"""The Constructors API: records, team histories and race logs."""

import pytest
from fastapi.testclient import TestClient

from main import app

# Every test here reads the local datasets in data/ (not in git).
pytestmark = pytest.mark.needs_data

client = TestClient(app)


def _board(payload, key):
    return next(b for b in payload["boards"] if b["key"] == key)


def test_official_records():
    data = client.get("/api/constructor-records").json()
    assert _board(data, "titles")["rows"][0]["ref"] == "ferrari"
    assert _board(data, "wins")["rows"][0]["ref"] == "ferrari"
    assert data["systems"][0]["key"] == "official"


def test_rescored_records_carry_the_official_figure():
    data = client.get("/api/constructor-records", params={"system": "modern"}).json()
    top = _board(data, "titles")["rows"][0]
    assert top["official"] is not None


def test_unknown_system_or_team_is_rejected():
    assert client.get("/api/constructor-records", params={"system": "nope"}).status_code == 422
    assert client.get("/api/constructor/not_a_team").status_code == 404


def test_search_list_puts_the_busiest_teams_first():
    teams = client.get("/api/constructors").json()["constructors"]
    assert teams[0]["ref"] == "ferrari"
    assert {"ref", "name", "first_year", "last_year", "races"} <= set(teams[0])


def test_profile_season_table_has_the_line_up():
    data = client.get("/api/constructor/mercedes").json()
    seasons = {s["year"]: s for s in data["seasons"]}
    s2016 = seasons[2016]
    assert s2016["position"] == 1 and s2016["wins"] == 19 and s2016["poles"] == 20
    first, second = s2016["drivers"][:2]
    assert (first["ref"], first["position"]) == ("rosberg", 1)  # the champion leads
    assert (second["ref"], second["position"]) == ("hamilton", 2)
    assert first["champion"] is True
    assert "wins" in s2016["led"]
    assert data["career"]["driver_titles"] >= 7


def test_profile_shows_mclaren_2007_exclusion():
    data = client.get("/api/constructor/mclaren").json()
    s2007 = next(s for s in data["seasons"] if s["year"] == 2007)
    assert s2007["official_position_text"] == "E"


def test_rescored_profile_keeps_official_alongside():
    data = client.get("/api/constructor/mclaren", params={"system": "modern"}).json()
    s2007 = next(s for s in data["seasons"] if s["year"] == 2007)
    assert s2007["position"] == 1 and s2007["official_position_text"] == "E"


def test_season_log_has_every_car():
    data = client.get("/api/constructor/red_bull/season/2025").json()
    assert data["races"][0]["round"] == 1
    assert all(len(r["cars"]) == 2 for r in data["races"])
    assert {c["ref"] for r in data["races"] for c in r["cars"]} >= {"max_verstappen", "lawson", "tsunoda"}
