-- One row per (race, driver) result, joined to the race, driver and team.
-- `classified` follows the FIA meaning: a numeric positionText. A car that
-- retired but covered 90% of the distance is classified; a DNF/DSQ/DNS is not.
SELECT
    r.resultId, r.raceId, ra.year AS season, ra.round, ra.name AS race_name, ra.date AS race_date, ra.circuitId,
    r.driverId, d.forename, d.surname, d.code AS driver_code,
    r.constructorId, c.name AS constructor_name,
    r.grid, r.position, r.positionText, r.positionOrder, r.points, r.laps, r.milliseconds, r.statusId,
    regexp_full_match(coalesce(r.positionText, ''), '[0-9]+') AS classified
FROM staging.results r
JOIN staging.races ra USING (raceId)
JOIN staging.drivers d USING (driverId)
JOIN staging.constructors c USING (constructorId)
ORDER BY season, ra.round, r.positionOrder
