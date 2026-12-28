"""Real-Redis integration coverage for distributed query-slot lease scripts.

Set REDIS_INTEGRATION_TESTS=1 to enable; CI runs these against its Redis service.
"""
import os
import time
import uuid

import pytest
from redis import Redis

from app.core.config import settings
from app.services.query_concurrency import _ACQUIRE, _RENEW, _RELEASE, _renew_lease


@pytest.fixture
def redis_client():
    if os.getenv("REDIS_INTEGRATION_TESTS") != "1":
        pytest.skip("real Redis lease integration tests are opt-in")
    client = Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=3)
    try:
        client.ping()
    except Exception:
        client.close()
        pytest.skip("Redis integration service is unavailable")
    yield client
    client.close()


@pytest.fixture
def lease_key(redis_client):
    key = f"test-agentic-query-slots:{uuid.uuid4().hex}"
    yield key
    redis_client.delete(key)


def _acquire(redis, key, token, limit=1, ttl_ms=5000):
    return redis.eval(_ACQUIRE, 1, key, token, limit, ttl_ms)


def test_real_redis_only_grants_one_live_slot(redis_client, lease_key):
    second_client = Redis.from_url(settings.redis_url)
    first_token, second_token = uuid.uuid4().hex, uuid.uuid4().hex
    try:
        assert _acquire(redis_client, lease_key, first_token) == 1
        assert _acquire(second_client, lease_key, second_token) == 0
    finally:
        redis_client.eval(_RELEASE, 1, lease_key, first_token)
        second_client.close()


def test_real_redis_expired_lease_can_be_acquired_by_another_worker(redis_client, lease_key):
    old_token, new_token = uuid.uuid4().hex, uuid.uuid4().hex
    assert _acquire(redis_client, lease_key, old_token, ttl_ms=120) == 1
    time.sleep(0.22)
    assert _acquire(redis_client, lease_key, new_token, ttl_ms=5000) == 1
    assert redis_client.zscore(lease_key, old_token) is None
    assert redis_client.zscore(lease_key, new_token) is not None
    redis_client.eval(_RELEASE, 1, lease_key, new_token)


def test_real_redis_renewal_extends_only_the_existing_token(redis_client, lease_key):
    token = uuid.uuid4().hex
    assert _acquire(redis_client, lease_key, token, ttl_ms=1500) == 1
    initial_expiry = float(redis_client.zscore(lease_key, token))
    assert _renew_lease(redis_client, lease_key, token, 5000) is True
    renewed_expiry = float(redis_client.zscore(lease_key, token))
    assert renewed_expiry > initial_expiry

    missing_token = uuid.uuid4().hex
    assert _renew_lease(redis_client, lease_key, missing_token, 5000) is False
    redis_client.eval(_RELEASE, 1, lease_key, token)


def test_real_redis_stale_owner_cannot_release_new_owner(redis_client, lease_key):
    stale_token, current_token = uuid.uuid4().hex, uuid.uuid4().hex
    assert _acquire(redis_client, lease_key, stale_token, ttl_ms=120) == 1
    time.sleep(0.22)
    assert _acquire(redis_client, lease_key, current_token, ttl_ms=5000) == 1

    redis_client.eval(_RELEASE, 1, lease_key, stale_token)
    assert redis_client.zscore(lease_key, current_token) is not None
    assert redis_client.zscore(lease_key, stale_token) is None
    redis_client.eval(_RELEASE, 1, lease_key, current_token)


def test_real_redis_concurrent_acquisition_has_single_winner(redis_client, lease_key):
    from concurrent.futures import ThreadPoolExecutor

    tokens = [uuid.uuid4().hex for _ in range(16)]
    with ThreadPoolExecutor(max_workers=len(tokens)) as executor:
        results = list(executor.map(lambda token: _acquire(redis_client, lease_key, token), tokens))

    assert sum(results) == 1
    winner = tokens[results.index(1)]
    assert redis_client.zscore(lease_key, winner) is not None
    redis_client.eval(_RELEASE, 1, lease_key, winner)
