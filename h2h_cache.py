"""Two-level cache (Redis, then SQL) for head-to-head answers."""

import json
import os
from datetime import datetime, timedelta, timezone

import metrics
from db import HeadToHeadCache, SessionLocal



# Optional Redis

try:
    import redis
    REDIS_AVAILABLE = True
except Exception:
    REDIS_AVAILABLE = False


REDIS_CLIENT = None
if REDIS_AVAILABLE:
    redis_url = os.getenv('REDIS_URL', 'redis://localhost:6379/0')
    try:
        REDIS_CLIENT = redis.Redis.from_url(redis_url, decode_responses=True)
        REDIS_CLIENT.ping()
    except Exception:
        REDIS_CLIENT = None



# How long a cached head-to-head answer stays good. Redis always had an hour;
# the SQL rows had no expiry at all, so once the underlying data was re-seeded
# the SQL cache served the old answer forever.
H2H_CACHE_TTL_SECONDS = int(os.getenv('H2H_CACHE_TTL_SECONDS', str(60 * 60)))


def _payload_matches_current_schema(payload) -> bool:
    """Reject rows written before the current head-to-head response shape."""
    return (
        isinstance(payload, dict)
        and isinstance(payload.get('driver1_stats'), dict)
        and 'avg_finish' in payload['driver1_stats']
        and 'radar_scores' in payload['driver1_stats']
        and 'session_h2h' in payload
    )


def h2h_cache_get(cache_key, driver1_id, driver2_id, season, mode):
    """Read a cached head-to-head payload, or None.

    Redis first, then SQL. Both are best-effort -- a dead cache must not break
    the endpoint -- but "best-effort" used to mean five nested
    `except Exception: pass` blocks, so a broken backend was indistinguishable
    from a miss. Failures are now logged and counted.
    """
    if REDIS_CLIENT:
        try:
            cached = REDIS_CLIENT.get(cache_key)
            if cached:
                payload = json.loads(cached)
                if _payload_matches_current_schema(payload):
                    metrics.record_cache_event('redis', 'hit')
                    return payload
                metrics.record_cache_event('redis', 'stale')
            else:
                metrics.record_cache_event('redis', 'miss')
        except Exception as exc:
            metrics.record_cache_event('redis', 'error', exc)

    try:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=H2H_CACHE_TTL_SECONDS)
        with SessionLocal() as db:
            row = (
                db.query(HeadToHeadCache)
                .filter_by(driver1_id=driver1_id, driver2_id=driver2_id, season=season, mode=mode)
                .order_by(HeadToHeadCache.created_at.desc())
                .first()
            )
            if row is None or not row.response_json:
                metrics.record_cache_event('sql', 'miss')
                return None

            # created_at comes back naive on SQLite and aware on MySQL; normalise
            # before comparing or this raises instead of expiring anything.
            created_at = row.created_at
            if created_at is not None and created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            if created_at is None or created_at < cutoff:
                metrics.record_cache_event('sql', 'stale')
                return None

            payload = json.loads(row.response_json)
            if not _payload_matches_current_schema(payload):
                metrics.record_cache_event('sql', 'stale')
                return None
            metrics.record_cache_event('sql', 'hit')
            return payload
    except Exception as exc:
        metrics.record_cache_event('sql', 'error', exc)
    return None


def h2h_cache_put(cache_key, driver1_id, driver2_id, season, mode, response):
    """Write a head-to-head payload to both caches.

    The SQL side upserts on the key tuple. It used to INSERT on every miss and
    read back the newest row, so the table grew a row per request forever and
    nothing ever pruned it.
    """
    try:
        serialized = json.dumps(response)
    except Exception as exc:
        metrics.record_cache_event('sql', 'error', exc)
        return

    if REDIS_CLIENT:
        try:
            REDIS_CLIENT.set(cache_key, serialized, ex=H2H_CACHE_TTL_SECONDS)
            metrics.record_cache_event('redis', 'write')
        except Exception as exc:
            metrics.record_cache_event('redis', 'error', exc)

    try:
        with SessionLocal() as db:
            existing = (
                db.query(HeadToHeadCache)
                .filter_by(driver1_id=driver1_id, driver2_id=driver2_id, season=season, mode=mode)
                .order_by(HeadToHeadCache.created_at.desc())
                .all()
            )
            if existing:
                # Keep the newest row and refresh it in place; drop any duplicates
                # an earlier insert-per-miss build left behind.
                keeper, duplicates = existing[0], existing[1:]
                keeper.response_json = serialized
                keeper.created_at = datetime.now(timezone.utc)
                for duplicate in duplicates:
                    db.delete(duplicate)
            else:
                db.add(HeadToHeadCache(
                    driver1_id=driver1_id,
                    driver2_id=driver2_id,
                    season=season,
                    mode=mode,
                    response_json=serialized,
                    created_at=datetime.now(timezone.utc),
                ))
            db.commit()
            metrics.record_cache_event('sql', 'write')
    except Exception as exc:
        metrics.record_cache_event('sql', 'error', exc)
