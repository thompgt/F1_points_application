import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import ai_rate_limit
from ai_rate_limit import AIRateLimiter, Cap


class _FakeRequest:
    def __init__(self, host):
        self.client = type("Client", (), {"host": host})()
        self.headers = {}


def _limiter(per_minute=2, per_day=100, global_per_day=1000, redis=None):
    return AIRateLimiter([
        Cap("ai_per_minute", per_minute, 60, True),
        Cap("ai_per_day", per_day, 86400, True),
        Cap("ai_global_per_day", global_per_day, 86400, False),
    ], redis)


def test_a_client_is_cut_off_after_its_per_minute_limit():
    limiter = _limiter(per_minute=2)
    limiter.check(_FakeRequest("203.0.113.1"))
    limiter.check(_FakeRequest("203.0.113.1"))
    with pytest.raises(HTTPException) as exc:
        limiter.check(_FakeRequest("203.0.113.1"))
    assert exc.value.status_code == 429
    assert 0 < int(exc.value.headers["Retry-After"]) <= 60


def test_one_clients_limit_does_not_block_another():
    limiter = _limiter(per_minute=1)
    limiter.check(_FakeRequest("203.0.113.1"))
    limiter.check(_FakeRequest("203.0.113.2"))


def test_the_global_daily_cap_applies_across_clients():
    limiter = _limiter(per_minute=10, global_per_day=2)
    limiter.check(_FakeRequest("203.0.113.1"))
    limiter.check(_FakeRequest("203.0.113.2"))
    with pytest.raises(HTTPException) as exc:
        limiter.check(_FakeRequest("203.0.113.3"))
    assert "busy for today" in exc.value.detail


def test_a_client_over_its_own_limit_does_not_spend_the_shared_budget():
    limiter = _limiter(per_minute=1, global_per_day=2)
    limiter.check(_FakeRequest("203.0.113.1"))
    for _ in range(5):
        with pytest.raises(HTTPException):
            limiter.check(_FakeRequest("203.0.113.1"))
    limiter.check(_FakeRequest("203.0.113.2"))  # global budget still has room


def test_a_broken_redis_falls_back_to_counting_in_memory():
    class Broken:
        def pipeline(self):
            raise ConnectionError("redis down")

    limiter = _limiter(per_minute=1, redis=Broken())
    limiter.check(_FakeRequest("203.0.113.1"))
    with pytest.raises(HTTPException):
        limiter.check(_FakeRequest("203.0.113.1"))


def test_the_chat_endpoint_returns_429_once_the_limit_is_hit(monkeypatch):
    from main import app

    monkeypatch.setenv("ENABLE_AI_RATE_LIMITING", "true")
    monkeypatch.setattr(ai_rate_limit, "_limiter", _limiter(per_minute=1))
    client = TestClient(app)
    first = client.post("/api/chat", json={"message": "hello"})
    assert first.status_code != 429
    second = client.post("/api/chat", json={"message": "hello"})
    assert second.status_code == 429
    assert "Retry-After" in second.headers
