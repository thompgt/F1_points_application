"""Offline tests for scripts/import_qualifying.py (Jolpica is faked)."""

import csv
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import import_jolpica as jol  # noqa: E402
import import_qualifying as iq  # noqa: E402


def _entry(ref, team, pos, q1, q2=None, q3=None):
    out = {"Driver": {"driverId": ref}, "Constructor": {"constructorId": team},
           "number": str(pos), "position": str(pos), "Q1": q1}
    if q2:
        out["Q2"] = q2
    if q3:
        out["Q3"] = q3
    return out


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    (tmp_path / "races.csv").write_text('"raceId","year","round"\n10,2024,1\n11,2024,2\n20,2023,1\n')
    (tmp_path / "drivers.csv").write_text('"driverId","driverRef"\n1,"max"\n2,"lando"\n')
    (tmp_path / "constructors.csv").write_text('"constructorId","constructorRef"\n9,"red_bull"\n1,"mclaren"\n')
    monkeypatch.setattr(jol, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iq, "DATA_DIR", str(tmp_path))
    return tmp_path


def _fake(seasons):
    return lambda path, table, rows_key: seasons[int(path.split("/")[0])]


def _rows(path):
    return list(csv.DictReader(open(path, encoding="utf-8")))


def test_imports_rows_onto_existing_ids_and_nulls_missing_sessions(data_dir, monkeypatch):
    monkeypatch.setattr(jol, "_get_all", _fake({2024: [
        {"round": "1", "QualifyingResults": [_entry("max", "red_bull", 1, "1:30.0", "1:29.5", "1:29.1"),
                                             _entry("lando", "mclaren", 2, "1:30.2")]},
    ]}))
    assert iq.main(["2024"]) == 0
    text = (data_dir / "qualifying.csv").read_text()
    assert text.splitlines()[0] == iq.HEADER
    assert "\\N" in text.splitlines()[2]  # Lando's missing Q2/Q3
    rows = _rows(data_dir / "qualifying.csv")
    assert [(r["raceId"], r["driverId"], r["constructorId"], r["q3"]) for r in rows] == [
        ("10", "1", "9", "1:29.1"), ("10", "2", "1", "\\N")]


def test_rerun_replaces_only_that_season(data_dir, monkeypatch):
    seasons = {
        2023: [{"round": "1", "QualifyingResults": [_entry("max", "red_bull", 1, "1:31.0")]}],
        2024: [{"round": "1", "QualifyingResults": [_entry("max", "red_bull", 1, "1:30.0")]}],
    }
    monkeypatch.setattr(jol, "_get_all", _fake(seasons))
    iq.main(["2023", "2024"])
    seasons[2024] = [{"round": "2", "QualifyingResults": [_entry("lando", "mclaren", 1, "1:28.0")]}]
    iq.main(["2024"])
    rows = _rows(data_dir / "qualifying.csv")
    assert sorted((r["raceId"], r["q1"]) for r in rows) == [("11", "1:28.0"), ("20", "1:31.0")]
    assert len({r["qualifyId"] for r in rows}) == 2


def test_unknown_driver_or_round_is_skipped_not_invented(data_dir, monkeypatch):
    monkeypatch.setattr(jol, "_get_all", _fake({2024: [
        {"round": "1", "QualifyingResults": [_entry("newbie", "mclaren", 1, "1:30.0")]},
        {"round": "9", "QualifyingResults": [_entry("max", "red_bull", 1, "1:30.0")]},
    ]}))
    assert iq.main(["2024"]) == 1
    assert _rows(data_dir / "qualifying.csv") == []
