from app.core.config import settings
from app.mcp_server import transport_security


def test_mcp_http_transport_enables_dns_rebinding_protection():
    assert transport_security.enable_dns_rebinding_protection is True


def test_mcp_http_transport_uses_configured_host_and_origin_allowlists():
    expected_hosts = [
        value.strip()
        for value in settings.mcp_allowed_hosts.split(",")
        if value.strip()
    ]
    expected_origins = [
        value.strip()
        for value in settings.cors_origins.split(",")
        if value.strip()
    ]

    assert expected_hosts
    assert expected_origins
    assert transport_security.allowed_hosts == expected_hosts
    assert transport_security.allowed_origins == expected_origins
