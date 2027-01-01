"""Source tables the lake ingests: their primary key and the types staging casts to.

Columns not listed under ``types`` stay VARCHAR in staging. Keys are what staging
de-duplicates on (the last ingested row wins), so a re-imported race replaces the
old rows instead of doubling them.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Table:
    name: str
    key: tuple[str, ...]
    types: dict[str, str] = field(default_factory=dict)
    required: bool = True   # the lake refuses to build without it


INT, DBL, DATE = "INTEGER", "DOUBLE", "DATE"

TABLES: tuple[Table, ...] = (
    Table("seasons", ("year",), {"year": INT, "rounds": INT}),
    Table("circuits", ("circuitId",), {"circuitId": INT, "lat": DBL, "lng": DBL, "alt": INT}),
    Table("races", ("raceId",), {"raceId": INT, "year": INT, "round": INT, "circuitId": INT, "date": DATE}),
    Table("drivers", ("driverId",), {"driverId": INT, "number": INT, "dob": DATE}),
    Table("constructors", ("constructorId",), {"constructorId": INT}),
    Table("results", ("resultId",), {
        "resultId": INT, "raceId": INT, "driverId": INT, "constructorId": INT, "number": INT, "grid": INT,
        "position": INT, "positionOrder": INT, "points": DBL, "laps": INT, "milliseconds": INT,
        "fastestLap": INT, "rank": INT, "fastestLapSpeed": DBL, "statusId": INT}),
    Table("qualifying", ("qualifyId",), {
        "qualifyId": INT, "raceId": INT, "driverId": INT, "constructorId": INT, "number": INT, "position": INT},
        required=False),
    Table("driver_standings", ("driverStandingsId",), {
        "driverStandingsId": INT, "raceId": INT, "driverId": INT, "points": DBL, "position": INT, "wins": INT}),
    Table("constructor_standings", ("constructorStandingsId",), {
        "constructorStandingsId": INT, "raceId": INT, "constructorId": INT, "points": DBL, "position": INT, "wins": INT},
        required=False),
    Table("constructor_results", ("constructorResultsId",), {
        "constructorResultsId": INT, "raceId": INT, "constructorId": INT, "points": DBL}, required=False),
    Table("lap_times", ("raceId", "driverId", "lap"), {
        "raceId": INT, "driverId": INT, "lap": INT, "position": INT, "milliseconds": INT}, required=False),
)

BY_NAME = {t.name: t for t in TABLES}
