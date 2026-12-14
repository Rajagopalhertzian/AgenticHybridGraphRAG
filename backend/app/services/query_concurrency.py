"""Per-user distributed concurrency budget for model-backed queries."""
from contextlib import contextmanager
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
_RELEASE = "redis.call('ZREM', KEYS[1], ARGV[1])"


@contextmanager
def query_concurrency_slot(user_id: str):
    """Reserve a short-lived per-user slot; Redis enforces the limit across workers."""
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
    try:
        yield
    finally:
        try:
            redis.eval(_RELEASE, 1, key, token)
        except Exception:
            # The lease expires automatically if a worker dies or Redis is unavailable.
            pass
