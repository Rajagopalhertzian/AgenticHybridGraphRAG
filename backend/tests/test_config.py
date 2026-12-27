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
            mcp_allowed_hosts="api.example.com",
        )


def test_production_accepts_explicit_https_cors_origin():
    settings = Settings(
        _env_file=None,
        environment="production",
        secret_key="a" * 48,
        cors_origins="https://app.example.com",
        mcp_allowed_hosts="api.example.com",
    )
    assert settings.cors_origins == "https://app.example.com"
    assert settings.mcp_allowed_hosts == "api.example.com"


@pytest.mark.parametrize(
    "hosts",
    [
        "*",
        "https://api.example.com",
        "api.example.com/path",
        "user:pass@api.example.com",
        "api.example.com:99999",
        "api..example.com",
        "",
    ],
)
def test_mcp_allowed_hosts_reject_malformed_entries(hosts):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, mcp_allowed_hosts=hosts)


def test_mcp_allowed_hosts_normalize_and_deduplicate_entries():
    settings = Settings(
        _env_file=None,
        mcp_allowed_hosts="API.Example.com:443, api.example.com:443, localhost:*",
    )
    assert settings.mcp_allowed_hosts == "api.example.com:443,localhost:*"


@pytest.mark.parametrize(
    "hosts",
    [
        "localhost",
        "127.0.0.1",
        "api.example.com:*",
        "testserver",
    ],
)
def test_production_rejects_local_or_wildcard_mcp_hosts(hosts):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            environment="production",
            secret_key="a" * 48,
            cors_origins="https://app.example.com",
            mcp_allowed_hosts=hosts,
        )


def test_production_accepts_explicit_mcp_hostname_and_port():
    settings = Settings(
        _env_file=None,
        environment="production",
        secret_key="a" * 48,
        cors_origins="https://app.example.com",
        mcp_allowed_hosts="api.example.com:8443",
    )
    assert settings.mcp_allowed_hosts == "api.example.com:8443"
