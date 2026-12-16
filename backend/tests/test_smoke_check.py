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
