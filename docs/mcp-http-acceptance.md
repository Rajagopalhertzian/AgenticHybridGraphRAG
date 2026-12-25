# MCP Streamable HTTP acceptance

This check exercises the mounted MCP HTTP endpoint using the MCP Python SDK:
protocol initialization, tool discovery, an unauthenticated tool-call rejection,
and a successful workspace-scoped authenticated metadata call.

## Prerequisites

1. Start the application and dependencies using Docker Compose.
2. Register/login through the REST API and issue a workspace MCP token using
   `POST /api/v1/workspaces/{workspace_id}/mcp-token`.
3. Choose a document ID readable by that user within the token's workspace.

PowerShell example:

```powershell
$env:MCP_HTTP_URL = "http://localhost:8001/mcp"
$env:MCP_TEST_TOKEN = "<workspace-scoped MCP token>"
$env:MCP_TEST_DOCUMENT_ID = "<readable document id>"
cd backend
python scripts/accept_mcp_http.py
```

The script fails non-zero when either the unauthenticated tool call is not
rejected or the authenticated metadata call fails. It does not print the token.

## Security expectations

- MCP tool arguments must not include user, tenant, workspace, or token identity
  overrides; the workspace scope comes from the signed MCP JWT.
- General REST access tokens are not valid MCP tokens.
- Workspace membership is rechecked during tool execution.
- Document metadata and excerpts must pass document-level ACL checks.
- The registered tools are read-only.

This is a live acceptance script, not a CI integration test: CI does not have
deployment credentials or a real indexed document. Run it against a deployed
local stack after each transport, auth, or ACL change.
