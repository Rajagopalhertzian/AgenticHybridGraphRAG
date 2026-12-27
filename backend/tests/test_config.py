"""Configuration validation tests for deployment trust boundaries."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


@pytest.mark.parametrize(
    "origins",
    [
        "*",
        "null",
        "http://localhost:5173/path",
        "https://example.com?next=evil",
        "https://user:password@example.com",
        "ftp://example.com",
        "https://example.com:99999",
    ],
)
def test_cors_origins_reject_non_origin_values(origins):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, cors_origins=origins)


def test_cors_origins_normalize_and_deduplicate_explicit_origins():
    settings = Settings(
        _env_file=None,
        cors_origins="https://APP.example.com, https://app.example.com, http://localhost:5173",
    )
    assert settings.cors_origins == "https://app.example.com,http://localhost:5173"


def test_production_rejects_http_and_localhost_cors_origins():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            environment="production",
            secret_key="a" * 48,
            cors_origins="http://localhost:5173",
        )


def test_production_accepts_explicit_https_cors_origin():
    settings = Settings(
        _env_file=None,
        environment="production",
        secret_key="a" * 48,
        cors_origins="https://app.example.com",
    )
    assert settings.cors_origins == "https://app.example.com"
