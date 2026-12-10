# MCP integration

AgenticHybridGraphRAG exposes a read-only Model Context Protocol endpoint backed by the same authorized services as the REST API.

## Transports

- **Streamable HTTP:** `http://localhost:8001/mcp` when running the Docker Compose stack. This endpoint is mounted into the existing FastAPI application.
- **stdio:** run `python -m app.mcp_server` from the `backend` directory for a local MCP host. The local process reads `MCP_ACCESS_TOKEN` from its environment.

The server uses the official MCP Python SDK pinned to `mcp==1.28.1` (stable v1 line). HTTP uses stateless Streamable HTTP with JSON responses.

## Authentication

MCP reuses the application's signed bearer JWT. Obtain a token by calling `POST /api/v1/auth/login`, then send it on every HTTP MCP request:

```http
Authorization: Bearer <access_token>
```

The MCP server resolves the user from the signed token and the application database. Tool arguments do not accept user IDs, tenant IDs, or tokens. A `workspace_id` argument is only a selector: QueryService checks that the authenticated user is a workspace member and filters all documents through the existing document ACLs.

For stdio, set the token in the MCP host process environment (never in the tool arguments):

**Windows CMD**
```bat
set MCP_ACCESS_TOKEN=<access_token>
python -m app.mcp_server
```

**PowerShell**
```powershell
$env:MCP_ACCESS_TOKEN = "<access_token>"
python -m app.mcp_server
```

Tokens expire according to `ACCESS_TOKEN_EXPIRE_MINUTES`; obtain a new token by logging in again.

## Host and origin allowlists

Set `MCP_ALLOWED_HOSTS` to a comma-separated list of exact Host header values and optional `:*` port patterns. Local defaults are:

```env
MCP_ALLOWED_HOSTS=localhost,localhost:*,127.0.0.1,127.0.0.1:*,api.example.com
```

For a deployed API, replace `api.example.com` with the actual public hostname. Browser-based MCP clients must also have their origin included in `CORS_ORIGINS`; the MCP transport uses that same origin allowlist. Requests without an Origin header are accepted, as is typical for native MCP clients.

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
3. Connect an MCP client to `http://localhost:8001/mcp` using the bearer token.
4. Call `get_document_metadata` with a document ID visible to that user.
5. Call `retrieve_evidence` with a workspace ID the user belongs to.
6. Confirm a restricted document without an explicit grant returns not found, and a workspace the user does not belong to is rejected.

For stdio, set `MCP_ACCESS_TOKEN` and launch `python -m app.mcp_server` from `backend`.

## Security boundary

- Authentication comes from the HTTP Authorization header or the stdio process environment, never tool arguments.
- Workspace membership and document permissions are checked server-side for every call.
- Retrieved text is rebuilt from canonical SQL chunk records, not trusted from vector-store payloads.
- Tool output is bounded; no arbitrary SQL, shell, filesystem, URL-fetch, write or administrative tools are registered.
- The MCP endpoint is not a replacement for TLS, secret management, reverse-proxy controls or deployment-specific network policy.
