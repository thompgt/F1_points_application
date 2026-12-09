import config  # noqa: F401  (loads .env before DATABASE_URL is read below)

from sqlalchemy import create_engine, Column, Float, Integer, String, Text, DateTime, inspect
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.sql import func
import logging
import os

# The SQL database holds caches only (head-to-head answers, driver stats); the F1
# data itself comes from the DuckDB warehouse or the CSVs (f1_data.py). A local
# SQLite file is the default; set DATABASE_URL to a PostgreSQL URL (e.g.
# Supabase) to share the caches between instances.
DATABASE_URL = os.getenv('DATABASE_URL') or os.getenv('CACHE_DB_URL') or 'sqlite:///cache.db'

# If using Postgres on platforms like Supabase, ensure SSL requirement is preserved
if DATABASE_URL.startswith('postgres://'):
    # requirements.txt installs psycopg3 (psycopg[binary]), not psycopg2
    DATABASE_URL = DATABASE_URL.replace('postgres://', 'postgresql+psycopg://', 1)

# MySQL is retired: its driver is no longer installed. An old .env that still
# points at it falls back to the SQLite cache instead of failing at startup.
if DATABASE_URL.startswith('mysql'):
    logging.getLogger('f1_api.db').warning(
        "DATABASE_URL points at MySQL, which is no longer supported; using sqlite:///cache.db. "
        "Remove DATABASE_URL from .env or set it to a PostgreSQL URL.")
    DATABASE_URL = 'sqlite:///cache.db'

connect_args = {}
engine_kwargs = {}
if DATABASE_URL.startswith('sqlite'):
    connect_args = {"check_same_thread": False}
else:
    # Server databases close idle connections; without these a pooled
    # connection resurfaces as an error on the next request.
    engine_kwargs = {"pool_pre_ping": True, "pool_recycle": 1800}

engine = create_engine(DATABASE_URL, connect_args=connect_args, **engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()

class HeadToHeadCache(Base):
    __tablename__ = 'head_to_head_cache'
    id = Column(Integer, primary_key=True, index=True)
    driver1_id = Column(Integer, index=True)
    driver2_id = Column(Integer, index=True)
    season = Column(Integer, index=True, nullable=True)
    mode = Column(String(32), default='season')
    response_json = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class Race(Base):
    __tablename__ = 'races_db'
    id = Column(Integer, primary_key=True, index=True)
    raceId = Column(Integer, index=True, unique=True)
    name = Column(String(128))
    year = Column(Integer, index=True)
    round = Column(Integer)
    date = Column(String(32))
    circuitId = Column(Integer)


def store_races(race_list):
    db = SessionLocal()
    try:
        for race in race_list:
            # Check if race already exists
            existing = db.query(Race).filter_by(raceId=race['raceId']).first()
            if not existing:
                db.add(Race(
                    raceId=race['raceId'],
                    name=race.get('name',''),
                    year=race.get('year'),
                    round=race.get('round'),
                    date=race.get('date',''),
                    circuitId=race.get('circuitId')
                ))
        db.commit()
    finally:
        db.close()


class DriverSeasonStat(Base):
    """One driver's season under one points system (see driver_stats.SEASON_COLUMNS).

    A derived cache, rebuilt per (system, year) by driver_stats_store whenever
    that season's fingerprint in ``stats_digest`` no longer matches.
    """
    __tablename__ = 'driver_season_stats'
    id = Column(Integer, primary_key=True)
    # 'system' is a reserved word in some SQL dialects.
    points_system = Column(String(32), index=True, nullable=False)
    year = Column(Integer, index=True, nullable=False)
    driverId = Column(Integer, index=True, nullable=False)
    teams = Column(String(255))
    primary_constructorId = Column(Integer)
    entries = Column(Integer)
    starts = Column(Integer)
    wins = Column(Integer)
    podiums = Column(Integer)
    poles = Column(Integer)
    front_rows = Column(Integer)
    top10s = Column(Integer)
    dnfs = Column(Integer)
    fastest_laps = Column(Integer)
    laps = Column(Integer)
    avg_grid = Column(Float)
    avg_finish = Column(Float)
    best_finish = Column(Float)
    points = Column(Float)
    position = Column(Float)
    position_text = Column(String(8))
    champion = Column(Integer)
    team_points_share = Column(Float)
    rounds = Column(Integer)


class TeammateBattleStat(Base):
    """Race and grid head-to-head between two teammates in one season."""
    __tablename__ = 'teammate_battles'
    id = Column(Integer, primary_key=True)
    year = Column(Integer, index=True, nullable=False)
    driverId = Column(Integer, index=True, nullable=False)
    teammateId = Column(Integer, nullable=False)
    constructorId = Column(Integer)
    races = Column(Integer)
    ahead = Column(Integer)
    both_classified = Column(Integer)
    ahead_classified = Column(Integer)
    grid_races = Column(Integer)
    grid_ahead = Column(Integer)


class StatsDigest(Base):
    """Which input each stored (system, season) block was computed from."""
    __tablename__ = 'stats_digest'
    block = Column(String(32), primary_key=True)  # a points system, or 'battles'
    year = Column(Integer, primary_key=True)
    fingerprint = Column(String(40), nullable=False)
    computed_at = Column(DateTime(timezone=True), server_default=func.now())


class RaceTelemetry(Base):
    __tablename__ = 'race_telemetry'
    id = Column(Integer, primary_key=True, index=True)
    race_id = Column(Integer, index=True)
    payload = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


def init_db():
    # races_db previously had no `year` column (a prior bug queried it by
    # `round`, which meant the cache never matched). create_all() won't add
    # columns to an already-existing table, so drop and let it recreate --
    # this table is purely a cache repopulated from the CSVs on demand.
    inspector = inspect(engine)
    if inspector.has_table(Race.__tablename__):
        existing_columns = {col['name'] for col in inspector.get_columns(Race.__tablename__)}
        if 'year' not in existing_columns:
            Race.__table__.drop(bind=engine)

    Base.metadata.create_all(bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
