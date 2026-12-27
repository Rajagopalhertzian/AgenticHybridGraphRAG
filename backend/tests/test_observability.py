import asyncio
from types import SimpleNamespace

import pytest


def test_request_exception_logs_type_without_exception_message(caplog):
    from app.core.observability import observability_middleware

    request = SimpleNamespace(
        headers={},
        state=SimpleNamespace(),
        method="POST",
        scope={"route": SimpleNamespace(path="/api/v1/workspaces/{workspace_id}/chat")},
        url=SimpleNamespace(path="/api/v1/workspaces/ws/chat"),
    )

    async def fail(_request):
        raise RuntimeError("sensitive-provider-token")

    with pytest.raises(RuntimeError):
        asyncio.run(observability_middleware(request, fail))

    assert "request_exception" in caplog.text
    assert "RuntimeError" in caplog.text
    assert "sensitive-provider-token" not in caplog.text


def test_authenticated_requests_enforce_per_user_budget(monkeypatch):
    from app.core.config import settings
    from app.core.security import create_access_token
    import app.core.observability as observability

    class Pipeline:
        def __init__(self):
            self.keys = []
        def incr(self, key):
            self.keys.append(key)
        def expire(self, key, seconds):
            pass
        def execute(self):
            return [1, 1, 61, 1]

    class Redis:
        def pipeline(self):
            return Pipeline()

    monkeypatch.setattr(observability, "redis_connection", lambda: Redis())
    monkeypatch.setattr(settings, "api_rate_limit_per_minute", 120)
    monkeypatch.setattr(settings, "api_user_rate_limit_per_minute", 60)
    request = SimpleNamespace(
        url=SimpleNamespace(path="/api/v1/workspaces/ws/chat"),
        client=SimpleNamespace(host="192.0.2.10"),
        headers={"authorization": f"Bearer {create_access_token('budget-user')}"},
    )
    called = False

    async def next_handler(_request):
        nonlocal called
        called = True
        return None

    response = asyncio.run(observability.rate_limit_middleware(request, next_handler))
    assert response.status_code == 429
    assert called is False


def test_query_metrics_use_bounded_labels_and_record_aggregate_values():
    import app.core.observability as observability

    before = observability.QUERY_REQUESTS.labels("other", "success")._value.get()
    observability.record_query_metrics(
        mode="tenant-secret-id", outcome="success", latency_seconds=0.25,
        sources=3, context_tokens=120, answer_tokens=42, quality="user-specific-value",
    )
    assert observability.QUERY_REQUESTS.labels("other", "success")._value.get() == before + 1
    exposition = observability.metrics_response().body.decode()
    assert 'mode="other",outcome="success"' in exposition
    assert "tenant-secret-id" not in exposition
    assert "user-specific-value" not in exposition
    assert 'mode="other",quality="unknown"' in exposition


def test_security_headers_middleware_sets_baseline_headers_and_preserves_existing_values():
    from starlette.responses import Response
    from app.core.observability import security_headers_middleware

    request = SimpleNamespace()

    async def next_handler(_request):
        response = Response("ok")
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        return response

    response = asyncio.run(security_headers_middleware(request, next_handler))

    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert response.headers["Permissions-Policy"] == "camera=(), microphone=(), geolocation=()"
