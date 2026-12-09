"""The lake: raw -> staging -> marts on a tiny synthetic dataset (no data/ needed)."""

import json

import duckdb
import pytest

from lake import versioning, warehouse
from lake.build import Paths, build, rollback

CSVS = {
    "seasons.csv": "year,url\n2024,u\n",
    "circuits.csv": "circuitId,circuitRef,name,location,country,lat,lng,alt,url\n1,x,X,L,C,1.0,2.0,10,u\n",
    "races.csv": "raceId,year,round,circuitId,name,date,time,url\n"
                 "1,2024,1,1,\"First GP\",\"2024-03-01\",\\N,u\n",
    "drivers.csv": "driverId,driverRef,number,code,forename,surname,dob,nationality,url\n"
                   "1,a,1,AAA,Ann,Alpha,\"1990-01-01\",X,u\n2,b,\\N,BBB,Bob,Beta,\"1991-01-01\",X,u\n",
    "constructors.csv": "constructorId,constructorRef,name,nationality,url\n1,t,Team,X,u\n",
    "results.csv": "resultId,raceId,driverId,constructorId,number,grid,position,positionText,positionOrder,"
                   "points,laps,time,milliseconds,fastestLap,rank,fastestLapTime,fastestLapSpeed,statusId\n"
                   "1,1,1,1,1,2,1,\"1\",1,25,50,\"1:30:00.000\",5400000,10,1,\"1:30.000\",\"200.0\",1\n"
                   "2,1,2,1,2,1,\\N,\"R\",2,0,20,\\N,\\N,\\N,\\N,\\N,\\N,5\n",
    "qualifying.csv": "qualifyId,raceId,driverId,constructorId,number,position,q1,q2,q3\n"
                      "1,1,2,1,2,1,\"1:20.000\",\"1:19.500\",\"1:19.000\"\n"
                      "2,1,1,1,1,2,\"1:20.100\",\"1:19.800\",\\N\n",
    "driver_standings.csv": "driverStandingsId,raceId,driverId,points,position,positionText,wins\n1,1,1,25,1,\"1\",1\n",
}


@pytest.fixture
def paths(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    for name, text in CSVS.items():
        (src / name).write_text(text)
    return Paths(src, tmp_path / "lake", tmp_path / "warehouse.duckdb")


def _q(paths, sql):
    con = duckdb.connect(str(paths.warehouse), read_only=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_build_creates_every_layer(paths):
    result = build(paths, batch="20240101T000000Z")
    assert result["raw"]["results"]["status"] == "ingested"
    assert result["raw"]["lap_times"]["status"] == "absent"
    assert (paths.raw / "results" / "batch=20240101T000000Z" / "results.parquet").is_file()
    assert (paths.staging(result["version"]) / "results.parquet").is_file()
    assert (paths.marts(result["version"]) / "driver_sessions.parquet").is_file()
    assert _q(paths, "SELECT version FROM meta.data_version") == [(result["version"],)]
    # raw keeps \N verbatim; staging turns it into NULL and types the column
    assert _q(paths, "SELECT position FROM raw.results WHERE resultId = '2'") == [("\\N",)]
    assert _q(paths, "SELECT position FROM staging.results WHERE resultId = 2") == [(None,)]


def test_marts_capture_every_comparable_session(paths):
    build(paths)
    rows = dict(_q(paths, "SELECT session, count(*) FROM marts.driver_sessions GROUP BY 1"))
    assert rows == {"RACE": 2, "GRID": 2, "QUALIFYING": 2, "Q1": 2, "Q2": 2, "Q3": 1}
    assert _q(paths, "SELECT driverId, classified FROM marts.race_results ORDER BY 1") == [(1, True), (2, False)]
    q1 = _q(paths, "SELECT driverId, lap_time_s FROM marts.qualifying_laps WHERE session = 'Q1' ORDER BY 2")
    assert q1 == [(2, 80.0), (1, 80.1)]


def test_rebuilding_the_same_data_reuses_the_version(paths):
    first = build(paths)
    second = build(paths)
    assert second["version"] == first["version"]
    assert not second["rebuilt"]
    assert second["raw"]["results"]["status"] == "unchanged"


def test_changed_source_gets_a_new_version_and_can_roll_back(paths):
    first = build(paths, batch="20240101T000000Z")
    (paths.source_dir / "drivers.csv").write_text(CSVS["drivers.csv"].replace("Alpha", "Alphonse"))
    second = build(paths, batch="20240102T000000Z")
    assert second["version"] != first["version"]
    assert _q(paths, "SELECT surname FROM staging.drivers WHERE driverId = 1") == [("Alphonse",)]
    assert len(_q(paths, "SELECT * FROM raw.drivers")) == 4  # both batches kept

    rollback(first["version"], paths)
    assert _q(paths, "SELECT surname FROM staging.drivers WHERE driverId = 1") == [("Alpha",)]
    assert versioning.current(paths.versions) == first["version"]
    history = json.loads(paths.versions.read_text())["history"]
    assert [h["version"] for h in history] == [first["version"], second["version"]]


def test_staging_reads_back_with_csv_dtypes(paths):
    build(paths)
    results, races = warehouse.read_tables(["results", "races"], path=paths.warehouse)
    assert str(results["grid"].dtype) == "int64"
    assert str(results["position"].dtype) == "float64"  # has a NULL, like read_csv
    assert races["date"].tolist() == ["2024-03-01"]


def test_version_depends_on_sources_and_code():
    a = versioning.compute_version({"t": {"sha256": "1"}}, code="c1")
    assert a == versioning.compute_version({"t": {"sha256": "1"}}, code="c1")
    assert a != versioning.compute_version({"t": {"sha256": "2"}}, code="c1")
    assert a != versioning.compute_version({"t": {"sha256": "1"}}, code="c2")
