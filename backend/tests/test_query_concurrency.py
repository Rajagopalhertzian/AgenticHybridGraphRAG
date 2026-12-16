import pytest
from fastapi import HTTPException

from app.core.config import settings
from app.services import query_concurrency


class FakeRedis:
    def __init__(self, acquired=1):
        self.acquired = acquired
        self.calls = []

    def eval(self, script, key_count, key, token, *args):
        self.calls.append((script, key_count, key, token, args))
        if "ZREMRANGEBYSCORE" in script or "ZSCORE" in script:
            return self.acquired
        return 1


def test_query_slot_acquires_and_releases_distributed_lease(monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(query_concurrency, "redis_connection", lambda: redis)
    monkeypatch.setattr(settings, "environment", "test")
    with query_concurrency.query_concurrency_slot("user-1"):
        assert len(redis.calls) == 1
        assert redis.calls[0][2] == "agentic-query-slots:user-1"
        assert redis.calls[0][4] == (
            settings.max_concurrent_queries_per_user,
            settings.query_concurrency_lease_seconds * 1000,
        )
    assert len(redis.calls) == 2
    assert "ZREM" in redis.calls[1][0]


def test_query_slot_rejects_when_user_capacity_is_full(monkeypatch):
    monkeypatch.setattr(query_concurrency, "redis_connection", lambda: FakeRedis(acquired=0))
    monkeypatch.setattr(settings, "environment", "test")
    with pytest.raises(HTTPException) as exc:
        with query_concurrency.query_concurrency_slot("busy-user"):
            pytest.fail("slot should not be granted")
    assert exc.value.status_code == 429


def test_query_slot_fails_closed_when_redis_is_unavailable_in_production(monkeypatch):
    def unavailable():
        raise OSError("redis password must not leak")

    monkeypatch.setattr(query_concurrency, "redis_connection", unavailable)
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(HTTPException) as exc:
        with query_concurrency.query_concurrency_slot("user-1"):
            pytest.fail("production must not bypass the concurrency budget")
    assert exc.value.status_code == 503
    assert "redis password" not in str(exc.value.detail)


def test_query_slot_fails_open_only_outside_production(monkeypatch):
    monkeypatch.setattr(
        query_concurrency, "redis_connection",
        lambda: (_ for _ in ()).throw(OSError()),
    )
    monkeypatch.setattr(settings, "environment", "test")
    with query_concurrency.query_concurrency_slot("test-user"):
        assert True



def test_query_slot_renewal_extends_only_an_existing_lease():
    redis = FakeRedis(acquired=1)

    renewed = query_concurrency._renew_lease(
        redis, "agentic-query-slots:user-1", "lease-token", 90_000
    )

    assert renewed is True
    script, key_count, key, token, args = redis.calls[0]
    assert "ZSCORE" in script
    assert "expires_at" in script
    assert "ZADD" in script
    assert key_count == 1
    assert key == "agentic-query-slots:user-1"
    assert token == "lease-token"
    assert args == (90_000,)


def test_query_slot_renewal_does_not_recreate_a_missing_lease():
    redis = FakeRedis(acquired=0)

    renewed = query_concurrency._renew_lease(
        redis, "agentic-query-slots:user-1", "expired-token", 90_000
    )

    assert renewed is False
