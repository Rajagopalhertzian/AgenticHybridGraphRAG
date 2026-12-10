# AgenticHybridGraphRAG — Implementation Plan

This repository is an independent implementation derived from the HybridGraphRAG baseline. The original repository is not modified.

## Scope constraints

- Keep the existing FastAPI + React application and its PostgreSQL, Qdrant, Neo4j, Redis/RQ, Groq and evaluation stack.
- Keep dense/BM25 hybrid retrieval and GraphRAG retrieval as the only knowledge retrieval paths.
- Do not add a separate Search page, Search API or duplicate search index.
- Add MCP as the only external protocol integration. MCP tools must call the same authorized application services as REST.
- Begin with read-only MCP capabilities. No arbitrary SQL, shell, filesystem or general HTTP tools.

## Phase 1 — Policy and routing foundation

Status: implemented and verified by the successful baseline CI run.

- Typed query intent, retrieval strategy, risk and bounded execution plan.
- Deterministic routing for document Q&A, summaries, comparisons and relationship questions.
- Input normalization, length/control-character validation and prompt-injection marker telemetry.
- Explicit refusal for credential disclosure and action requests while tools are disabled.
- Server-side caps for top-k and graph traversal depth.
- Citation-label validation against source records assembled by the server.
- Unit tests for planner, policy, input checks and citation labels.

Important boundary: injection-marker detection is heuristic only. It is not treated as a security boundary and never replaces ACL enforcement.

## Phase 2 — Canonical query service and evidence boundary

Status: implemented; CI verification tracked in the current Actions run.

- Extract the REST chat flow into one QueryService.
- Ensure workspace membership and document ACL checks happen before retrieval and before evidence reaches the model.
- Keep caller identity and authorized document IDs server-derived.
- Return typed answer, plan, evidence, citations, refusal and trace metadata.
- Revalidate each evidence record against current document/chunk state. Vector payload text and metadata are not trusted: evidence is rebuilt from canonical SQL chunks; graph claims are checked against authorized documents/chunks and accompanied by canonical source excerpts.
- Add cross-workspace, restricted-document, stale-citation and adversarial prompt tests. Added focused unit coverage for restricted documents, stale chunks, vector-payload spoofing, and workspace membership.
- REST chat delegates to QueryService; MCP will reuse it rather than duplicate retrieval logic.

## Phase 3 — Read-only MCP

Status: implementation committed; CI verification pending.

- Add the official MCP Python SDK with a pinned compatible version.
- Provide Streamable HTTP for remote clients and stdio for local development.
- Expose only narrowly scoped tools:
  - ask_knowledge_base
  - retrieve_evidence
  - get_document_metadata
  - get_document_excerpt
- Derive user/workspace identity from authenticated server context; never trust a caller-supplied user ID or tenant ID.
- Reuse QueryService and existing ACL checks for every operation.
- Add tool schemas, bounded result limits, audit events and MCP-specific authorization tests. Request execution inherits the API's rate limiting; provider and per-user execution budgets remain Phase 5 hardening.
- No standalone Search interface or API.

Implementation: `backend/app/mcp_server.py`, `backend/app/services/query_service.py`, and [MCP setup/security guide](MCP.md). HTTP uses the FastAPI-mounted Streamable HTTP endpoint at `/mcp`; stdio uses `python -m app.mcp_server` with `MCP_ACCESS_TOKEN` in the process environment. The existing application JWT authenticates the caller. A workspace ID is only a selector and is validated against the authenticated user's membership.

## Phase 4 — Bounded orchestration and output verification

- Use a small typed state machine: classify → plan → retrieve → assess evidence → answer.
- Add bounded comparison decomposition only where evaluation shows value.
- Validate output structure, citation references and evidence sufficiency before persistence.
- Enforce step, token, time and retry budgets.
- Preserve deterministic RAG fallback; no multi-agent framework unless a measured requirement justifies it.

## Phase 5 — Hardening and release

- Add security regression suites for tenant isolation across REST and MCP.
- Add model/provider failure tests, rate/concurrency limits and per-user budgets.
- Add structured traces for policy decisions, route choice, retrieval and evidence validation without logging secrets or raw sensitive content.
- Add deployment and operator documentation, CI gates and end-to-end smoke tests.

## Acceptance criteria

1. No document from another workspace or unauthorized restricted document can reach model context, citations, REST responses or MCP results.
2. The model cannot grant permissions or expand tool capabilities.
3. All retrieval parameters and graph traversal are server-bounded.
4. MCP and REST use the same authorization and evidence path.
5. Unsupported action requests are refused; initial MCP tools are read-only.
6. Citations resolve to evidence actually returned by authorized retrieval.
7. Injection-like content in user input or documents cannot override server policy.
8. Tests cover tenant isolation, prompt injection, tool misuse, stale evidence and malformed outputs.

## Implementation notes

This is a staged engineering plan, not a claim of production security certification. Prompt-injection classifiers are defense-in-depth signals only. Authorization must remain deterministic and server-side.
