-- Qualifying, one row per (race, driver, session part) with a set lap time.
-- Before the knockout format (2006) there was one session; its time sits in q1.
WITH long AS (
    SELECT raceId, driverId, constructorId, 'Q1' AS session, q1 AS lap_text FROM staging.qualifying
    UNION ALL
    SELECT raceId, driverId, constructorId, 'Q2', q2 FROM staging.qualifying
    UNION ALL
    SELECT raceId, driverId, constructorId, 'Q3', q3 FROM staging.qualifying
),
parsed AS (
    SELECT *,
        CASE WHEN lap_text LIKE '%:%'
             THEN TRY_CAST(split_part(lap_text, ':', 1) AS INTEGER) * 60
                  + TRY_CAST(split_part(lap_text, ':', 2) AS DOUBLE)
             ELSE TRY_CAST(lap_text AS DOUBLE) END AS lap_time_s
    FROM long
)
SELECT
    raceId, driverId, constructorId, session, lap_time_s,
    rank() OVER (PARTITION BY raceId, session ORDER BY lap_time_s) AS session_rank,
    (lap_time_s / min(lap_time_s) OVER (PARTITION BY raceId, session) - 1) * 100 AS gap_to_fastest_pct
FROM parsed
WHERE lap_time_s > 0
ORDER BY raceId, session, session_rank
