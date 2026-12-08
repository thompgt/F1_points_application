"""Stricter rate limits for the endpoints that call an AI model.

The general limiter in middleware.py allows 60 requests a minute to anything.
That is fine for chart data but not for endpoints where every request costs
model time or money. This adds three caps on top, checked per request:

* per client, per minute  -- stops one visitor hammering the button
* per client, per day     -- stops one visitor using up the budget
* all clients, per day    -- a hard ceiling on total AI calls (cost cap)

Counts live in Redis when it is reachable, so every Cloud Run instance shares
them. Without Redis each process counts on its own, which still protects a
single instance but lets N instances allow N times the limit.

Windows are fixed (this minute, this UTC day), not sliding: a client can get
up to twice the per-minute limit across a minute boundary. That is acceptable
for a cost guard and keeps Redis to one INCR per cap.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass

from fastapi import HTTPException, Request

from h2h_cache import REDIS_CLIENT
from metrics import rate_limit_rejections_total
from middleware import _parse_trusted_proxies, get_logger, resolve_client_id

logger = get_logger("ai_rate_limit")


@dataclass(frozen=True)
class Cap:
    name: str        # metric label and part of the counter key
    limit: int
    window: int      # seconds
    per_client: bool


def _caps_from_env() -> list[Cap]:
    return [
        Cap("ai_per_minute", int(os.getenv("AI_RATE_LIMIT_PER_MINUTE", "5")), 60, True),
        Cap("ai_per_day", int(os.getenv("AI_RATE_LIMIT_PER_DAY", "50")), 86400, True),
        Cap("ai_global_per_day", int(os.getenv("AI_RATE_LIMIT_GLOBAL_PER_DAY", "1000")), 86400, False),
    ]


class _MemoryCounter:
    """Fixed-window counters in this process, pruned as windows expire."""

    def __init__(self):
        self._counts: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def incr(self, key: str, ttl: int) -> int:
        now = time.time()
        with self._lock:
            if len(self._counts) > 10_000:
                self._counts = {k: v for k, v in self._counts.items() if v[1] > now}
            count, expires = self._counts.get(key, (0, now + ttl))
            if expires <= now:
                count, expires = 0, now + ttl
            self._counts[key] = (count + 1, expires)
            return count + 1


class AIRateLimiter:
    def __init__(self, caps: list[Cap], redis_client=None, trusted_proxies: str | None = None):
        self.caps = caps
        self.redis = redis_client
        self.memory = _MemoryCounter()
        self.trusted_proxies = _parse_trusted_proxies(trusted_proxies)

    def _incr(self, key: str, ttl: int) -> int:
        if self.redis is not None:
            try:
                pipe = self.redis.pipeline()
                pipe.incr(key)
                # The window start is part of the key, so refreshing the
                # expiry on every hit never stretches a window.
                pipe.expire(key, ttl)
                return int(pipe.execute()[0])
            except Exception as exc:
                # Don't let a Redis outage take the AI features down with it:
                # fall back to this process's own count.
                logger.warning("AI rate limit: Redis unavailable, counting in memory",
                               extra={"error": str(exc)})
        return self.memory.incr(key, ttl)

    def check(self, request: Request) -> None:
        """Count this request against every cap; raise 429 if one is exceeded.

        Per-client caps are checked first, so a client that is over its own
        limit doesn't also use up the shared daily budget.
        """
        client = resolve_client_id(request, self.trusted_proxies)
        now = int(time.time())
        for cap in sorted(self.caps, key=lambda c: not c.per_client):
            window_start = now - now % cap.window
            who = client if cap.per_client else "all"
            count = self._incr(f"ai_rl:{cap.name}:{who}:{window_start}", cap.window)
            if count > cap.limit:
                retry_after = window_start + cap.window - now
                rate_limit_rejections_total.labels(limit=cap.name).inc()
                logger.warning("AI rate limit hit", extra={
                    "limit": cap.name, "client": client, "count": count, "max": cap.limit,
                })
                raise HTTPException(
                    status_code=429,
                    detail=("The AI features are busy for today, please try again later."
                            if not cap.per_client else
                            "Too many AI requests, please wait a moment and try again."),
                    headers={"Retry-After": str(retry_after)},
                )


_limiter: AIRateLimiter | None = None


def get_limiter() -> AIRateLimiter:
    global _limiter
    if _limiter is None:
        _limiter = AIRateLimiter(_caps_from_env(), REDIS_CLIENT, os.getenv("TRUSTED_PROXIES", ""))
    return _limiter


def ai_rate_limit(request: Request) -> None:
    """FastAPI dependency: add to any route that calls an AI model."""
    if os.getenv("ENABLE_AI_RATE_LIMITING", "true").lower() != "true":
        return
    get_limiter().check(request)
