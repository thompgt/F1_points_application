"""Fixed-window request counters shared by both rate limiters.

Counts live in Redis when REDIS_URL points at a reachable server, so every
Cloud Run instance and uvicorn worker shares one budget per client. Without
Redis (local dev, CI) each process counts on its own in a bounded dict.

A counter key is ``<prefix>:<who>:<window_start>``: the window start is part
of the key, so each window is a fresh counter and an INCR + EXPIRE pipeline is
the whole protocol -- no Lua, no sorted sets, O(1) memory per client per window.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Optional

logger = logging.getLogger("f1_api.rate_limit_store")

# The in-memory fallback never holds more than this many live keys. Past it,
# expired windows are swept; if every key is still live (a flood of distinct
# client ids) the oldest-expiring half is dropped, so memory stays bounded
# whatever an attacker sends.
MAX_MEMORY_KEYS = int(os.getenv("RATE_LIMIT_MAX_KEYS", "50000"))


class MemoryCounter:
    """Fixed-window counters in this process, bounded to MAX_MEMORY_KEYS."""

    def __init__(self, max_keys: int = MAX_MEMORY_KEYS):
        self.max_keys = max_keys
        self._counts: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._counts)

    def _evict(self, now: float) -> None:
        self._counts = {k: v for k, v in self._counts.items() if v[1] > now}
        if len(self._counts) >= self.max_keys:
            keep = sorted(self._counts.items(), key=lambda kv: kv[1][1])[len(self._counts) // 2:]
            self._counts = dict(keep)

    def incr(self, key: str, ttl: int, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        with self._lock:
            if len(self._counts) >= self.max_keys:
                self._evict(now)
            count, expires = self._counts.get(key, (0, now + ttl))
            if expires <= now:
                count, expires = 0, now + ttl
            self._counts[key] = (count + 1, expires)
            return count + 1


class CounterStore:
    """INCR in Redis, falling back to this process's MemoryCounter on any error."""

    def __init__(self, redis_client=None, memory: Optional[MemoryCounter] = None):
        self.redis = redis_client
        self.memory = memory or MemoryCounter()

    @property
    def backend(self) -> str:
        return "redis" if self.redis is not None else "memory"

    def incr(self, key: str, ttl: int) -> int:
        if self.redis is not None:
            try:
                pipe = self.redis.pipeline()
                pipe.incr(key)
                pipe.expire(key, ttl)
                return int(pipe.execute()[0])
            except Exception as exc:
                # A Redis outage must not take the API down: count locally.
                logger.warning("Rate limit: Redis unavailable, counting in memory",
                               extra={"error": str(exc)})
        return self.memory.incr(key, ttl)

    def hit(self, prefix: str, who: str, window: int, now: Optional[float] = None) -> tuple[int, int]:
        """Count one request in the current ``window``-second bucket.

        Returns ``(count_including_this_one, seconds_until_the_window_resets)``.
        """
        now_i = int(time.time() if now is None else now)
        start = now_i - now_i % window
        count = self.incr(f"{prefix}:{who}:{start}", window)
        return count, max(1, start + window - now_i)


def default_redis_client():
    """The shared Redis client from h2h_cache, or None when Redis is absent.

    Imported lazily: h2h_cache pulls in db.py, and middleware must stay
    importable without a database.
    """
    try:
        from h2h_cache import REDIS_CLIENT
        return REDIS_CLIENT
    except Exception:
        return None
