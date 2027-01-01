"""Loading the F1 datasets and building the points-adjusted results frame."""

import dataclasses
import hashlib
import os
import time
from functools import lru_cache
from typing import Optional

import pandas as pd

import driver_stats
import gcs_storage
import metrics
from config import data_path
import scoring
from middleware import get_logger

logger = get_logger("data")



DEFAULT_POINTS = scoring.DEFAULT_POINTS

# What "no points_system supplied" means. Not just the array: the modern era also
# pays a point for the fastest lap, so the default has to carry that modifier or
# every 2019-2024 season comes out short.
DEFAULT_RULES = scoring.resolve_points_system("modern")

# Note: Request models (StandingsRequest, SimulateSeasonRequest, etc.) are now in validators.py

# The six datasets every endpoint is built on. Table name == CSV basename.
DATA_TABLES = ('results', 'races', 'drivers', 'seasons', 'constructors', 'driver_standings')

# Read the DuckDB warehouse when it has been built. USE_WAREHOUSE=false skips it.
USE_WAREHOUSE = os.getenv("USE_WAREHOUSE", "true").lower() != "false"


def _load_from_bigquery(dataset_name: str, project_id: Optional[str] = None):
    """Read the F1 datasets out of Google Cloud BigQuery.

    Raises if the client fails or any table is empty so the caller can fall back.
    """
    from google.cloud import bigquery
    from lake.warehouse import csv_like
    client = bigquery.Client(project=project_id)
    frames = []
    prefix = f"`{project_id}.{dataset_name}`" if project_id else f"`{dataset_name}`"
    for table in DATA_TABLES:
        query = f"SELECT * FROM {prefix}.{table}"
        query_job = client.query(query)
        df = query_job.to_dataframe()
        if df.empty:
            raise ValueError(f"BigQuery table '{table}' is empty")
        # Published from the lake's staging Parquet (lake/bigquery.py), so give
        # it the same CSV-shaped dtypes the warehouse path does.
        frames.append(csv_like(df))
    return frames


def _load_from_warehouse():
    """Read the F1 datasets from the staging layer of data/warehouse.duckdb.

    The staging tables keep the CSV's columns and come back with the CSV's
    dtypes (lake/warehouse.py), so every caller sees the same frames.
    """
    from lake import warehouse
    return warehouse.read_tables(DATA_TABLES)


def _warehouse_enabled() -> bool:
    from lake import warehouse
    return USE_WAREHOUSE and warehouse.available()


def _load_from_csv():
    """Read the F1 datasets from the seed CSVs in DATA_DIR."""
    # Kaggle's exports use a literal \N for missing values.
    return [pd.read_csv(data_path(f'{table}.csv'), na_values=['\\N']) for table in DATA_TABLES]


@lru_cache(maxsize=1)
def _load_data_cached():
    """Load all necessary F1 datasets.

    Fallback sequence:
      1. Google Cloud BigQuery (if BIGQUERY_DATASET environment variable is set)
      2. The DuckDB warehouse built by ``python -m lake.build`` (if it exists
         and USE_WAREHOUSE is not false)
      3. The source CSVs in DATA_DIR (zero-configuration local / CI fallback)

    The SQL database is not a data source: it holds only caches (db.py).
    """
    bq_dataset = os.getenv("BIGQUERY_DATASET")
    if bq_dataset:
        try:
            frames = _load_from_bigquery(bq_dataset, os.getenv("GCP_PROJECT_ID"))
            logger.info(f"Loaded F1 datasets from Google Cloud BigQuery dataset '{bq_dataset}'")
            return frames
        except Exception as exc:
            logger.warning(f"BigQuery load failed ({exc}); falling back to the warehouse / CSVs")

    if _warehouse_enabled():
        try:
            frames = _load_from_warehouse()
            logger.info("Loaded F1 datasets from the DuckDB warehouse")
            return tuple(frames)
        except Exception as exc:
            logger.warning(f"DuckDB warehouse load failed ({exc}); falling back to the CSVs")

    results, races, drivers, seasons, constructors, driver_standings = _load_from_csv()
    logger.info("Loaded F1 datasets from the seed CSV files")
    return results, races, drivers, seasons, constructors, driver_standings



def load_data():
    """Cache-aware wrapper around the dataset load, for metrics.

    Whether the lru_cache served a call is invisible from the outside, so read
    it off cache_info(): a miss means the process actually re-read every table
    (results.csv is ~26k rows, and a cold load shows up in latency). The
    duration gauge records only misses -- a hit is a dict lookup and averaging
    it in would hide what the cold path costs.
    """
    misses_before = _load_data_cached.cache_info().misses
    started = time.perf_counter()
    frames = _load_data_cached()
    elapsed = time.perf_counter() - started
    was_hit = _load_data_cached.cache_info().misses == misses_before
    metrics.record_data_load(hit=was_hit, duration_seconds=elapsed)
    return frames


# Callers (and tests) that reach for load_data.cache_clear() still find it.
load_data.cache_clear = _load_data_cached.cache_clear
load_data.cache_info = _load_data_cached.cache_info

CONSTRUCTOR_STANDINGS_COLUMNS = ['constructorStandingsId', 'raceId', 'constructorId', 'points',
                                 'position', 'positionText', 'wins']


@lru_cache(maxsize=1)
def load_constructor_standings() -> pd.DataFrame:
    """The constructors' championship after every round, for the Constructors section.

    Kept apart from the six core tables on purpose: it is optional, and without
    it (no warehouse table, no CSV) official constructor positions are blank.
    """
    if _warehouse_enabled():
        try:
            from lake import warehouse
            return warehouse.read_tables(['constructor_standings'])[0]
        except Exception as exc:
            logger.info(f"constructor_standings not in the warehouse ({exc.__class__.__name__})")
    path = data_path('constructor_standings.csv')
    if path.is_file():
        return pd.read_csv(path, na_values=['\\N'])
    logger.warning("No constructor_standings in the warehouse or CSV: official constructor positions will be blank")
    return pd.DataFrame(columns=CONSTRUCTOR_STANDINGS_COLUMNS)

QUALIFYING_COLUMNS = ['qualifyId', 'raceId', 'driverId', 'constructorId', 'number', 'position', 'q1', 'q2', 'q3']


@lru_cache(maxsize=1)
def load_qualifying() -> pd.DataFrame:
    """Qualifying classification and Q1/Q2/Q3 times (1994 onwards), from the warehouse or the CSV.

    Empty, with the columns, when neither has it: qualifying is optional data.
    """
    if _warehouse_enabled():
        try:
            from lake import warehouse
            return warehouse.read_tables(['qualifying'])[0]
        except Exception as exc:
            logger.info(f"qualifying not in the warehouse ({exc.__class__.__name__}); reading the CSV")
    path = data_path('qualifying.csv')
    if path.is_file():
        return pd.read_csv(path, na_values=['\\N'])
    return pd.DataFrame(columns=QUALIFYING_COLUMNS)


@lru_cache(maxsize=1)
def load_driver_sessions() -> pd.DataFrame:
    """One row per (race, driver, session): QUALIFYING, Q1, Q2, Q3, GRID, RACE.

    The lake's marts.driver_sessions when the warehouse is built, otherwise the
    same frame assembled from results and qualifying (h2h_sessions.py).
    """
    import h2h_sessions
    if _warehouse_enabled():
        try:
            from lake import warehouse
            return warehouse.read_tables(['driver_sessions'], schema='marts')[0]
        except Exception as exc:
            logger.info(f"driver_sessions not in the warehouse ({exc.__class__.__name__}); building it")
    results = load_data()[0]
    return h2h_sessions.build_driver_sessions(results, load_qualifying())


def data_version() -> Optional[str]:
    """The lake's current data version (lake/versioning.py), or None before the first build."""
    from lake import warehouse
    return warehouse.data_version()

# The scoring rules themselves live in scoring.py, where they can be tested
# without booting the app -- see tests/test_points.py. Re-exported under the
# names the rest of this module already used.
adjust_points = scoring.adjust_points
calculate_standings = scoring.calculate_standings


@lru_cache(maxsize=16)
def _build_enriched_results(rules, season):
    """Score the results and join on driver, constructor and race metadata.

    Four endpoints used to carry a near-verbatim copy of this block, each one
    scoring and merging all 26k rows on every request only to filter to a single
    season immediately afterwards. Filtering first is the whole optimisation:
    a season is ~400 rows, so the three merges go from 26k-row joins to 400-row
    ones.

    Cached on (rules, season). ``rules`` is either a frozen ScoringRules or a
    tuple of points, both hashable; ``season`` of None means the full dataset,
    which the head-to-head cumulative chart still needs.
    """
    results, races, drivers, _, constructors, _ = load_data()

    if season is not None:
        season_race_ids = races.loc[races['year'] == season, 'raceId']
        results = results[results['raceId'].isin(season_race_ids)]

    adjusted = adjust_points(results, rules, races=races)

    adjusted = pd.merge(
        adjusted,
        drivers[['driverId', 'surname', 'forename']],
        on='driverId'
    )
    adjusted = pd.merge(
        adjusted,
        constructors[['constructorId', 'name']].rename(columns={'name': 'constructor_name'}),
        on='constructorId'
    )

    race_cols = ['raceId', 'year', 'name']
    if 'round' in races.columns:
        race_cols.append('round')

    return pd.merge(adjusted, races[race_cols], on='raceId')


def build_enriched_results(points_system=None, season=None):
    """Cache-fronted wrapper: normalises the points argument and hands back a copy.

    The copy matters -- callers slice, assign and sort the frame they get, and a
    mutation would otherwise be visible to every later request that hit the same
    cache entry.
    """
    if points_system is None:
        rules = DEFAULT_RULES
    elif isinstance(points_system, scoring.ScoringRules):
        rules = points_system
    else:
        rules = tuple(points_system)
    return _build_enriched_results(rules, season).copy()


# ---------------------------------------------------------------------------
# Season reports
# ---------------------------------------------------------------------------

def _report_cache_key(points_system, season: int) -> str:
    """What a cached season report depends on: the full scoring rules and the season's own data.

    Hashing the season's rows rather than using the lake's data version means the
    key also works without a lake, refreshes an in-progress season after every
    import, and leaves the reports of finished seasons valid.
    """
    if points_system is None:
        rules = DEFAULT_RULES
    elif isinstance(points_system, scoring.ScoringRules):
        rules = points_system
    else:
        rules = scoring.ScoringRules(points=tuple(points_system))
    # [10, 6] and [10.0, 6, 0] score identically, so they share a report.
    points = [float(p) for p in rules.points]
    while points and not points[-1]:
        points.pop()
    rules = dataclasses.replace(rules, points=tuple(points))

    results, races, _, _, _, standings = load_data()
    races = races[races["year"] == season]
    digest = driver_stats.season_digests(
        results[results["raceId"].isin(races["raceId"])], races,
        standings[standings["raceId"].isin(races["raceId"])],
    ).get(season)
    return hashlib.sha1(f"{rules!r}|{digest}".encode()).hexdigest()[:12]


def report_blob_name(season: int, points_system=None) -> str:
    """Where the report for ``season`` under ``points_system`` is cached (see gcs_storage)."""
    return gcs_storage.get_report_blob_name(
        season, scoring.points_system_label(points_system), _report_cache_key(points_system, season))
