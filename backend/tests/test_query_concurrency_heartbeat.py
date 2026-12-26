"""Lifecycle regression tests for distributed per-user query concurrency leases."""

import threading

import pytest

from app.core.config import settings
from app.services import query_concurrency


class RecordingRedis:
    def __init__(self):
        self.calls = []

    def eval(self, script, key_count, key, token, *args):
        self.calls.append((script, key_count, key, token, args))
        if "ZREMRANGEBYSCORE" in script:
            return 1
        return 1


def test_active_query_renews_lease_until_context_exits(monkeypatch):
    redis = RecordingRedis()
    renewed = threading.Event()

    monkeypatch.setattr(query_concurrency, "redis_connection", lambda: redis)
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "query_concurrency_lease_seconds", 3)

    def renew(_redis, _key, _token, _ttl_ms):
        renewed.set()
        return True

    monkeypatch.setattr(query_concurrency, "_renew_lease", renew)

    with query_concurrency.query_concurrency_slot("heartbeat-user"):
        assert renewed.wait(timeout=2.5), "active lease heartbeat did not run"

    # Acquire and release are performed by the context manager; renewal happened
    # while the context was active and the heartbeat stopped after exit.
    assert len(redis.calls) == 2
    acquire, release = redis.calls
    assert "ZREMRANGEBYSCORE" in acquire[0]
    assert "ZREM" in release[0]
    assert acquire[2] == release[2] == "agentic-query-slots:heartbeat-user"
    assert acquire[3] == release[3]


def test_lease_is_released_when_query_body_raises(monkeypatch):
    redis = RecordingRedis()
    monkeypatch.setattr(query_concurrency, "redis_connection", lambda: redis)
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "query_concurrency_lease_seconds", 30)

    with pytest.raises(RuntimeError, match="query failed"):
        with query_concurrency.query_concurrency_slot("exception-user"):
            raise RuntimeError("query failed")

    assert len(redis.calls) == 2
    assert "ZREM" in redis.calls[-1][0]
    assert redis.calls[0][3] == redis.calls[-1][3]


def test_heartbeat_stops_when_lease_renewal_reports_lost_lease():
    stop = threading.Event()
    calls = []

    class Redis:
        pass

    def renew(_redis, _key, _token, _ttl_ms):
        calls.append(1)
        stop.set()
        return False

    # Stop is set by the first failed renewal; the heartbeat must not spin.
    original = query_concurrency._renew_lease
    try:
        query_concurrency._renew_lease = renew
        query_concurrency._renew_while_active(
            Redis(), "lease-key", "lease-token", 3000, stop
        )
    finally:
        query_concurrency._renew_lease = original

    assert calls == [1]
