# MCP HTTP and stdio credential isolation

The MCP adapter supports two distinct authentication paths:

- Streamable HTTP: the caller must send a workspace-scoped MCP JWT in the
  `Authorization: Bearer` header.
- stdio: the MCP host process may provide `MCP_ACCESS_TOKEN` in its environment.

The HTTP path must not inherit the stdio process token. A configured
`MCP_ACCESS_TOKEN` is server-side process identity for local stdio and is not a
fallback credential for network requests. Missing or non-Bearer HTTP
authorization is treated as unauthenticated.

Regression coverage is in `backend/tests/test_mcp_auth.py`:
- a valid HTTP bearer header takes precedence;
- absent and non-Bearer HTTP credentials return no token even when the stdio
  environment token exists;
- stdio context (no HTTP request object) continues to use the environment token.

This is an application authentication isolation safeguard. Keep the HTTP endpoint
behind TLS in deployed environments and do not expose stdio environment tokens
to client input.
