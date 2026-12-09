-- Every session two drivers can be compared in, one row per (race, driver, session):
--   QUALIFYING  final qualifying classification
--   Q1, Q2, Q3  the session part, ranked by lap time (both drivers must have set a time to compare)
--   GRID        the starting slot after penalties (pit-lane starts left out)
--   RACE        the finishing order; `classified` says whether it counts as a finish
SELECT raceId, driverId, constructorId, 'RACE' AS session, positionOrder AS position,
       milliseconds / 1000.0 AS time_s, classified
FROM marts.race_results
UNION ALL
SELECT raceId, driverId, constructorId, 'GRID', grid, NULL, TRUE
FROM marts.race_results WHERE grid > 0
UNION ALL
SELECT raceId, driverId, constructorId, 'QUALIFYING', position, NULL, TRUE
FROM staging.qualifying WHERE position IS NOT NULL
UNION ALL
SELECT raceId, driverId, constructorId, session, session_rank, lap_time_s, TRUE
FROM marts.qualifying_laps
ORDER BY raceId, session, position
