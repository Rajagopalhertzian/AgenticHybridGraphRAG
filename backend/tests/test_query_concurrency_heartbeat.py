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
        return 1


def test_context_acquires_and_releases_lease(monkeypatch):
    redis = RecordingRedis()
    monkeypatch.setattr(query_concurrency, "redis_connection", lambda: redis)
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "query_concurrency_lease_seconds", 30)

    with query_concurrency.query_concurrency_slot("heartbeat-user"):
        pass

    assert len(redis.calls) == 2
    acquire, release = redis.calls
    assert "ZREMRANGEBYSCORE" in acquire[0]
    assert "ZREM" in release[0]
    assert acquire[2] == release[2] == "agentic-query-slots:heartbeat-user"
    assert acquire[3] == release[3]


def test_active_heartbeat_renews_lease(monkeypatch):
    stop = threading.Event()
    renewed = threading.Event()

    def renew(_redis, _key, _token, _ttl_ms):
        renewed.set()
        stop.set()
        return True

    monkeypatch.setattr(query_concurrency, "_renew_lease", renew)
    query_concurrency._renew_while_active(
        object(), "lease-key", "lease-token", 3000, stop
    )

    assert renewed.is_set()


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


def test_heartbeat_stops_when_lease_renewal_reports_lost_lease(monkeypatch):
    stop = threading.Event()
    calls = []

    def renew(_redis, _key, _token, _ttl_ms):
        calls.append(1)
        stop.set()
        return False

    monkeypatch.setattr(query_concurrency, "_renew_lease", renew)
    query_concurrency._renew_while_active(
        object(), "lease-key", "lease-token", 3000, stop
    )

    assert calls == [1]
