# MCP HTTP transport security

The MCP Streamable HTTP endpoint enables DNS-rebinding protection and derives its
host and origin allowlists from the service configuration:

- `MCP_ALLOWED_HOSTS`: comma-separated HTTP Host values (include ports or
  wildcard-port entries only where deployment requires them).
- `CORS_ORIGINS`: comma-separated browser origins permitted by the application.

The development defaults are intentionally local. For a deployment, replace
these with the exact public API hostnames and trusted browser origins. Do not
use broad wildcard host/origin values as a shortcut. Reverse proxies should
preserve the expected Host header, and the MCP endpoint should be exposed only
through the authenticated application ingress.

Automated tests verify DNS-rebinding protection is enabled and that the runtime
transport uses the configured allowlists. This configuration test does not
replace an acceptance test against the deployed ingress/proxy.
