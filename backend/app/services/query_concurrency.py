"""Per-user distributed concurrency budget for model-backed queries."""
from contextlib import contextmanager
import threading
import uuid

from fastapi import HTTPException

from app.core.config import settings
from app.services.jobs import redis_connection

_ACQUIRE = """
local now = redis.call('TIME')
local now_ms = now[1] * 1000 + math.floor(now[2] / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now_ms)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
redis.call('ZADD', KEYS[1], now_ms + tonumber(ARGV[3]), ARGV[1])
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[3]))
return 1
"""
_RENEW = """
local now = redis.call('TIME')
local now_ms = now[1] * 1000 + math.floor(now[2] / 1000)
local expires_at = redis.call('ZSCORE', KEYS[1], ARGV[1])
if not expires_at or tonumber(expires_at) <= now_ms then
  redis.call('ZREM', KEYS[1], ARGV[1])
  return 0
end
redis.call('ZADD', KEYS[1], now_ms + tonumber(ARGV[2]), ARGV[1])
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[2]))
return 1
"""
_RELEASE = "redis.call('ZREM', KEYS[1], ARGV[1])"


def _renew_lease(redis, key: str, token: str, ttl_ms: int) -> bool:
    """Extend only an existing lease; never recreate a lease lost by this worker."""
    return bool(redis.eval(_RENEW, 1, key, token, ttl_ms))


def _renew_while_active(redis, key: str, token: str, ttl_ms: int, stop: threading.Event) -> None:
    """Keep a live request's lease fresh while allowing dead workers to expire naturally."""
    interval = max(1.0, ttl_ms / 3000)
    while not stop.wait(interval):
        try:
            if not _renew_lease(redis, key, token, ttl_ms):
                return
        except Exception:
            # Retry on the next heartbeat. The existing Redis TTL remains the crash fallback.
            continue


@contextmanager
def query_concurrency_slot(user_id: str):
    """Reserve a distributed per-user slot and renew it until the request completes."""
    token = uuid.uuid4().hex
    key = f"agentic-query-slots:{user_id}"
    ttl_ms = max(30, settings.query_concurrency_lease_seconds) * 1000
    try:
        redis = redis_connection()
        acquired = redis.eval(
            _ACQUIRE, 1, key, token,
            max(1, settings.max_concurrent_queries_per_user), ttl_ms,
        )
    except Exception:
        # Development/test can run without Redis; production must fail closed.
        if settings.environment.lower() == "production":
            raise HTTPException(503, "Query capacity service unavailable") from None
        yield
        return
    if not acquired:
        raise HTTPException(429, "Too many concurrent queries for this user; retry shortly")

    stop = threading.Event()
    heartbeat = threading.Thread(
        target=_renew_while_active,
        args=(redis, key, token, ttl_ms, stop),
        name="query-slot-heartbeat",
        daemon=True,
    )
    heartbeat.start()
    try:
        yield
    finally:
        stop.set()
        heartbeat.join(timeout=2)
        try:
            redis.eval(_RELEASE, 1, key, token)
        except Exception:
            # The renewed lease expires automatically if a worker dies or Redis is unavailable.
            pass
