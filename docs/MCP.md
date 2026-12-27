# MCP integration

AgenticHybridGraphRAG exposes a read-only Model Context Protocol endpoint backed by the same authorized services as the REST API.

## Transports

- **Streamable HTTP:** `http://localhost:8001/mcp` when running the Docker Compose stack. This endpoint is mounted into the existing FastAPI application.
- **stdio:** run `python -m app.mcp_server` from the `backend` directory for a local MCP host. The local process reads `MCP_ACCESS_TOKEN` from its environment.

The server uses the official MCP Python SDK pinned to `mcp==1.28.1` (stable v1 line). HTTP uses stateless Streamable HTTP with JSON responses.

## Authentication

MCP reuses the application's signed bearer JWT. First authenticate with `POST /api/v1/auth/login`. Use that REST bearer token to exchange for a workspace-scoped MCP token by calling `POST /api/v1/workspaces/{workspace_id}/mcp-token`. The exchange endpoint verifies workspace membership. Send the returned MCP token on every HTTP MCP request:

```http
Authorization: Bearer <workspace_scoped_mcp_token>
```

Example token exchange (replace both values):

```bat
curl -X POST "http://localhost:8001/api/v1/workspaces/YOUR_WORKSPACE_ID/mcp-token" -H "Authorization: Bearer YOUR_REST_ACCESS_TOKEN"
```

The response contains the workspace-scoped `access_token` used for MCP.

The MCP server resolves both user and workspace from the signed, workspace-scoped MCP token and rechecks membership on every tool call. Tool arguments do not accept user IDs, workspace/tenant IDs, or tokens. Document access is filtered through the existing ACLs.

For stdio, set the workspace-scoped MCP token in the MCP host process environment (never in tool arguments):

Run the stdio process from the repository root so it loads the root `.env`. Because the MCP process runs on the host while Compose services run in containers, override their service DNS names with the published localhost ports.

**Windows CMD**
```bat
set PYTHONPATH=backend
set DATABASE_URL=postgresql+psycopg://graphintel:graphintel@localhost:5432/graphintel
set QDRANT_URL=http://localhost:6335
set NEO4J_URI=bolt://localhost:7687
set REDIS_URL=redis://localhost:6380/0
set MCP_ACCESS_TOKEN=YOUR_WORKSPACE_SCOPED_MCP_TOKEN
python -m app.mcp_server
```

**PowerShell**
```powershell
$env:PYTHONPATH = "backend"
$env:DATABASE_URL = "postgresql+psycopg://graphintel:graphintel@localhost:5432/graphintel"
$env:QDRANT_URL = "http://localhost:6335"
$env:NEO4J_URI = "bolt://localhost:7687"
$env:REDIS_URL = "redis://localhost:6380/0"
$env:MCP_ACCESS_TOKEN = "YOUR_WORKSPACE_SCOPED_MCP_TOKEN"
python -m app.mcp_server
```

Tokens expire according to `ACCESS_TOKEN_EXPIRE_MINUTES`; obtain a new REST login token and exchange it again when needed.

## Host and origin allowlists

Set `MCP_ALLOWED_HOSTS` to a comma-separated list of explicit Host header values. Development defaults include local hosts and the SDK-supported `hostname:*` port pattern:

```env
MCP_ALLOWED_HOSTS=localhost,localhost:*,127.0.0.1,127.0.0.1:*,testserver,testserver:*
```

For a deployed API, configure the exact public API hostname (and port only when non-default), for example:

```env
ENVIRONMENT=production
MCP_ALLOWED_HOSTS=api.example.com
CORS_ORIGINS=https://app.example.com
```

Production configuration rejects wildcard ports, loopback IPs, localhost/test hosts, malformed host values and non-HTTPS browser origins. Do not copy the development host list into production. If the service is exposed on a non-default public port, include that exact port, such as `api.example.com:8443`.

Browser-based MCP clients must also have their origin included in `CORS_ORIGINS`; the MCP transport uses that same validated origin allowlist. Requests without an Origin header are accepted by the transport for native MCP clients; Host validation remains enabled independently.

## Tools

| Tool | Purpose | Bounds |
|---|---|---|
| `ask_knowledge_base` | Answer a question with authorized citations | top_k 1–12; graph_depth 1–2 |
| `retrieve_evidence` | Return source evidence without an answer-model call | top_k 1–12; graph_depth 1–2; at most 12 results per evidence channel and 2,000 chars per excerpt |
| `get_document_metadata` | Return allowlisted metadata for an authorized document | No file path, raw content or secret fields |
| `get_document_excerpt` | Return canonical indexed SQL chunk text | 1–5,000 characters; optional page filter |

All tools are read-only with respect to user content. They do not upload, delete, modify, share or execute anything. Audit events are written for evidence and document reads. All retrieval and document access operations call QueryService or the same ACL enforcement used by REST.

## Local smoke test

1. Start the stack: `docker compose up --build -d`.
2. Register or log in through the REST API and copy the returned `access_token`.
3. Exchange the REST token for a scoped token with `POST /api/v1/workspaces/{workspace_id}/mcp-token` and `Authorization: Bearer <REST token>`.
4. Connect an MCP client to `http://localhost:8001/mcp` using `Authorization: Bearer <scoped MCP token>`.
5. Call `get_document_metadata` with a document ID in the token's workspace, then call `retrieve_evidence` with a question.
6. Confirm a restricted document without an explicit grant returns not found, and that the REST token or a token scoped to a different workspace cannot access MCP tools.

For stdio, use the host environment overrides above and launch `python -m app.mcp_server` from the repository root.

## Security boundary

- Authentication comes from a workspace-scoped JWT in the HTTP Authorization header or stdio process environment, never tool arguments.
- Workspace identity is embedded in the signed MCP token; the server rechecks membership and document permissions for every call.
- General REST login tokens are rejected by MCP; workspace-scoped MCP tokens are rejected by REST.
- Retrieved text is rebuilt from canonical SQL chunk records, not trusted from vector-store payloads.
- Tool output is bounded; no arbitrary SQL, shell, filesystem, URL-fetch, write or administrative tools are registered.
- Host and Origin allowlists defend the MCP transport boundary; they do not replace TLS, secret management, trusted reverse-proxy configuration or network policy.
