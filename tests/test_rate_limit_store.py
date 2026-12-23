"""The shared fixed-window counter store behind both rate limiters."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from middleware import RateLimitMiddleware
from rate_limit_store import CounterStore, MemoryCounter


class _FakeRedis:
    """Just enough of redis-py's pipeline for INCR + EXPIRE."""

    def __init__(self, fail=False):
        self.data, self.fail = {}, fail

    def pipeline(self):
        outer = self

        class _Pipe:
            def __init__(self):
                self.ops = []

            def incr(self, key):
                self.ops.append(key)

            def expire(self, key, ttl):
                pass

            def execute(self):
                if outer.fail:
                    raise ConnectionError("redis down")
                key = self.ops[0]
                outer.data[key] = outer.data.get(key, 0) + 1
                return [outer.data[key], True]

        return _Pipe()


def test_memory_counter_stays_bounded_under_a_flood_of_client_ids():
    counter = MemoryCounter(max_keys=100)
    for i in range(10_000):
        counter.incr(f"rl:per_minute:client{i}:0", 60, now=1000.0)
    assert len(counter) <= 100


def test_memory_counter_resets_when_the_window_expires():
    counter = MemoryCounter()
    assert counter.incr("k", 60, now=0.0) == 1
    assert counter.incr("k", 60, now=10.0) == 2
    assert counter.incr("k", 60, now=61.0) == 1


def test_window_start_is_part_of_the_key():
    store = CounterStore()
    assert store.hit("rl:x", "c", 60, now=119)[0] == 1
    assert store.hit("rl:x", "c", 60, now=119)[0] == 2
    count, reset = store.hit("rl:x", "c", 60, now=120)
    assert (count, reset) == (1, 60)


def test_redis_counts_are_shared_across_limiter_instances():
    """Two workers pointed at one Redis share one budget, not one each."""
    redis = _FakeRedis()
    app = FastAPI()

    @app.get("/api/thing")
    def thing():
        return {"ok": True}

    a = RateLimitMiddleware(app, requests_per_minute=3, burst_limit=100, store=CounterStore(redis))
    b = RateLimitMiddleware(app, requests_per_minute=3, burst_limit=100, store=CounterStore(redis))
    results = [lim._check_rate_limit("203.0.113.9")[0] for lim in (a, b, a, b)]
    assert results == [True, True, True, False]


def test_redis_outage_falls_back_to_memory():
    store = CounterStore(_FakeRedis(fail=True))
    assert store.incr("k", 60) == 1
    assert store.incr("k", 60) == 2


def test_middleware_rejects_past_the_per_minute_limit():
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware, requests_per_minute=2, burst_limit=100, store=CounterStore())

    @app.get("/api/thing")
    def thing():
        return {"ok": True}

    client = TestClient(app)
    first = client.get("/api/thing")
    assert first.headers["X-RateLimit-Remaining"] == "1"
    assert first.headers["X-RateLimit-Backend"] == "memory"
    assert client.get("/api/thing").status_code == 200
    blocked = client.get("/api/thing")
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
