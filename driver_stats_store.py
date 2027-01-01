"""The per-season stats cache behind the Drivers section.

History does not change, so each (points system, season) block of
``driver_stats`` output is computed once and kept in the app database:

* ``driver_season_stats`` -- one row per driver per season per system
* ``teammate_battles``    -- teammate head-to-heads (one block per season)
* ``stats_digest``        -- the fingerprint each stored block was built from

:func:`ensure_fresh` compares every block's stored fingerprint with the one the
current data and rules produce, and recomputes only the blocks that differ.
Importing a new season therefore computes that season and nothing else; a rule
change in ``scoring.py`` or a ``STATS_VERSION`` bump recomputes what it affects.

On top of the database sits a per-process cache keyed on the loaded data
frames, so requests after the first one do not touch the database at all.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field

import pandas as pd
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine

import db
import driver_stats as ds

logger = logging.getLogger("f1_calculator.driver_stats_store")

# Digest key for the teammate-battle blocks, which no points system affects.
BATTLES = "battles"
BLOCKS: tuple[str, ...] = (*ds.SYSTEMS, BATTLES)

_SEASONS = db.DriverSeasonStat.__table__
_BATTLES = db.TeammateBattleStat.__table__
_DIGEST = db.StatsDigest.__table__


@dataclass
class DriverStats:
    """Everything the Drivers pages read, for every system at once."""

    seasons: pd.DataFrame
    battles: pd.DataFrame
    streaks: pd.DataFrame
    recomputed: dict[str, list[int]] = field(default_factory=dict)

    def for_system(self, system: str) -> pd.DataFrame:
        return self.seasons[self.seasons["system"] == system]


def _create_tables(engine: Engine) -> None:
    db.Base.metadata.create_all(bind=engine, tables=[_SEASONS, _BATTLES, _DIGEST])


def _stored_fingerprints(engine: Engine) -> dict[tuple[str, int], str]:
    with engine.connect() as conn:
        rows = conn.execute(select(_DIGEST.c.block, _DIGEST.c.year, _DIGEST.c.fingerprint))
        return {(block, int(year)): fp for block, year, fp in rows}


def _records(frame: pd.DataFrame, columns) -> list[dict]:
    """DataFrame rows as plain Python values: NaN becomes NULL, numpy ints become int."""
    clean = frame[list(columns)].astype(object).where(frame[list(columns)].notna(), None)
    return [
        {k: (v.item() if hasattr(v, "item") else v) for k, v in row.items()}
        for row in clean.to_dict("records")
    ]


def _replace_block(conn, table, block: str, years: list[int], frame: pd.DataFrame, columns) -> None:
    condition = table.c.year.in_(years)
    if "points_system" in table.c:
        condition = condition & (table.c.points_system == block)
    conn.execute(delete(table).where(condition))
    rows = _records(frame.rename(columns={"system": "points_system"}),
                    ["points_system" if c == "system" else c for c in columns])
    if rows:
        conn.execute(table.insert(), rows)


def ensure_fresh(data, engine: Engine | None = None) -> dict[str, list[int]]:
    """Bring the stored blocks up to date with ``data``; return what was recomputed.

    ``data`` is the six-frame tuple ``main.load_data()`` returns.
    """
    engine = engine or db.engine
    results, races, _, seasons, constructors, standings = data
    _create_tables(engine)

    digests = ds.season_digests(results, races, standings)
    complete = ds.complete_seasons(races, results, seasons)
    stored = _stored_fingerprints(engine)
    recomputed: dict[str, list[int]] = {}

    for block in BLOCKS:
        wanted = {year: ds.season_fingerprint(block, year, digest, year in complete) for year, digest in digests.items()}
        stale = sorted(year for year, fp in wanted.items() if stored.get((block, year)) != fp)
        gone = sorted(year for (b, year) in stored if b == block and year not in wanted)
        if not stale and not gone:
            continue

        if block == BATTLES:
            table, columns = _BATTLES, ds.BATTLE_COLUMNS
            frame = ds.teammate_battles(stale, results, races) if stale else pd.DataFrame(columns=columns)
        else:
            table, columns = _SEASONS, ds.SEASON_COLUMNS
            frame = (
                ds.driver_seasons(block, stale, results, races, constructors, standings, seasons)
                if stale else pd.DataFrame(columns=columns)
            )

        # One transaction per block: a crash part-way leaves the old digest in
        # place, so the next call simply recomputes the block again.
        with engine.begin() as conn:
            _replace_block(conn, table, block, stale + gone, frame, columns)
            conn.execute(delete(_DIGEST).where((_DIGEST.c.block == block) & _DIGEST.c.year.in_(stale + gone)))
            if stale:
                conn.execute(_DIGEST.insert(), [
                    {"block": block, "year": year, "fingerprint": wanted[year]} for year in stale
                ])
        recomputed[block] = stale
        logger.info("driver stats: %s recomputed %d season(s), dropped %d", block, len(stale), len(gone))

    return recomputed


def load(engine: Engine | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    engine = engine or db.engine
    with engine.connect() as conn:
        seasons = pd.read_sql_table(_SEASONS.name, conn).drop(columns=["id"])
        seasons = seasons.rename(columns={"points_system": "system"})
        battles = pd.read_sql_table(_BATTLES.name, conn).drop(columns=["id"])
    return seasons, battles


_lock = threading.Lock()
_cache: dict = {"key": None, "stats": None}


def get(data, engine: Engine | None = None) -> DriverStats:
    """The stats for ``data``, refreshed and loaded once per loaded dataset.

    Keyed on the identity of the results frame: ``main.load_data`` hands back
    the same cached objects until its cache is cleared, which is exactly when
    the data could have changed.
    """
    key = (id(data[0]), id(engine or db.engine))
    with _lock:
        if _cache["key"] == key:
            return _cache["stats"]
        recomputed = ensure_fresh(data, engine)
        seasons, battles = load(engine)
        results, races = data[0], data[1]
        stats = DriverStats(seasons, battles, ds.streaks(results, races), recomputed)
        _cache.update(key=key, stats=stats)
        return stats


def clear_cache() -> None:
    with _lock:
        _cache.update(key=None, stats=None)
