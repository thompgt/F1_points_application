"""Tests for the CSV export routes."""

import csv
import io

import pytest
from fastapi.testclient import TestClient

from main import app
from routers.export import to_csv

client = TestClient(app)


def _rows(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text)))


def test_to_csv_keeps_flat_columns_in_order_and_drops_nested():
    text = to_csv([{"a": 1, "chart": {"x": 1}, "b": None}, {"a": 2, "c": "x,y"}])
    assert text.splitlines()[0] == "a,b,c"
    rows = _rows(text)
    assert rows[0] == {"a": "1", "b": "", "c": ""}
    assert rows[1]["c"] == "x,y"


def test_to_csv_of_nothing_is_empty():
    assert to_csv([]).strip() == ""


def test_standings_export_rejects_bad_points():
    assert client.get("/api/export/standings.csv?season=2021&points=25,x").status_code == 422


def test_standings_export_rejects_out_of_range_season():
    assert client.get("/api/export/standings.csv?season=1900").status_code == 422


@pytest.mark.needs_data
def test_standings_export_is_a_csv_download():
    resp = client.get("/api/export/standings.csv?season=2021&points=25,18,15,12,10,8,6,4,2,1")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert 'filename="standings_2021_custom.csv"' in resp.headers["content-disposition"]
    rows = _rows(resp.text)
    assert rows[0]["Position"] == "1" and "surname" in rows[0]


@pytest.mark.needs_data
def test_race_export_has_one_row_per_classified_driver():
    race_id = client.get("/api/races?season=2021").json()["races"][0]
    race_id = race_id.get("raceId") or race_id.get("race_id")
    resp = client.get(f"/api/export/race/{race_id}.csv")
    assert resp.status_code == 200
    rows = _rows(resp.text)
    assert rows and rows[0]["positionOrder"] == "1"


@pytest.mark.needs_data
def test_race_export_unknown_race_is_404():
    assert client.get("/api/export/race/99999999.csv").status_code == 404
