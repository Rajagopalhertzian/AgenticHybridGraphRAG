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
