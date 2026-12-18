from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from urllib.error import URLError

_smoke_path = Path(__file__).resolve().parents[2] / "scripts" / "smoke_check.py"
_spec = spec_from_file_location("smoke_check", _smoke_path)
smoke_check = module_from_spec(_spec)
_spec.loader.exec_module(smoke_check)


def test_smoke_check_reports_timeout_without_exposing_details(monkeypatch):
    def timeout(*args, **kwargs):
        raise TimeoutError("internal host and secret details")

    monkeypatch.setattr(smoke_check, "urlopen", timeout)
    ok, detail = smoke_check.check("https://example.invalid", "/health/ready")

    assert ok is False
    assert detail == "request timed out"
    assert "secret" not in detail


def test_smoke_check_reports_connection_failure_without_exposing_reason(monkeypatch):
    def unavailable(*args, **kwargs):
        raise URLError("password=do-not-print")

    monkeypatch.setattr(smoke_check, "urlopen", unavailable)
    ok, detail = smoke_check.check("https://example.invalid", "/health/live")

    assert ok is False
    assert detail == "connection failed (URLError)"
    assert "password" not in detail


def test_smoke_check_distinguishes_invalid_json(monkeypatch):
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"not-json"

    monkeypatch.setattr(smoke_check, "urlopen", lambda *args, **kwargs: Response())
    ok, detail = smoke_check.check("https://example.invalid", "/health/ready")

    assert ok is False
    assert detail == "invalid JSON response"


def test_authenticated_smoke_check_never_returns_token(monkeypatch):
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return b'{"id":"user-123","email":"user@example.com"}'
    captured = {}
    def accepted(request, timeout):
        captured["authorization"] = request.get_header("Authorization")
        return Response()
    monkeypatch.setattr(smoke_check, "urlopen", accepted)
    ok, detail = smoke_check.check_authenticated("https://example.invalid", "secret-token")
    assert ok is True
    assert detail == "application token accepted"
    assert captured["authorization"] == "Bearer secret-token"
    assert "secret-token" not in detail


def test_authenticated_smoke_check_redacts_rejected_response(monkeypatch):
    import io
    from urllib.error import HTTPError
    def rejected(*args, **kwargs):
        raise HTTPError("https://example.invalid", 401, "Unauthorized", {}, io.BytesIO(b'{"detail":"secret"}'))
    monkeypatch.setattr(smoke_check, "urlopen", rejected)
    ok, detail = smoke_check.check_authenticated("https://example.invalid", "bad-token")
    assert ok is False
    assert detail == "authentication rejected (HTTP 401)"
    assert "secret" not in detail
