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

Status: implemented and verified by the successful Phase 3 CI run.

- Extract the REST chat flow into one QueryService.
- Ensure workspace membership and document ACL checks happen before retrieval and before evidence reaches the model.
- Keep caller identity and authorized document IDs server-derived.
- Return typed answer, plan, evidence, citations, refusal and trace metadata.
- Revalidate each evidence record against current document/chunk state. Vector payload text and metadata are not trusted: evidence is rebuilt from canonical SQL chunks; graph claims are checked against authorized documents/chunks and accompanied by canonical source excerpts.
- Add cross-workspace, restricted-document, stale-citation and adversarial prompt tests. Added focused unit coverage for restricted documents, stale chunks, vector-payload spoofing, and workspace membership.
- REST chat delegates to QueryService; MCP will reuse it rather than duplicate retrieval logic.

## Phase 3 — Read-only MCP

Status: implemented and verified by the successful CI run.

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

Status: implemented and verified by successful CI.

- QueryService now follows a bounded classify → plan → retrieve → assess evidence → answer → verify output sequence.
- Evidence assessment runs only on canonical, ACL-validated SQL chunk text and graph claims. If no usable evidence exists, generation is skipped and a deterministic insufficient-evidence response is returned.
- A deterministic context budget caps model input at 24,000 characters, with per-source excerpt limits and a bounded graph path list.
- Groq generation has a 30-second request timeout, zero automatic retries and an 1,800 completion-token cap.
- Output verification caps answer text at 12,000 characters, strips citation labels that do not map to retrieved evidence, and downgrades uncited or invalidly cited answers to `partially_supported`.
- Evidence sufficiency, citation verification reason codes and the fixed execution stages are recorded in the retrieval trace; validation happens before conversation persistence.
- Comparison decomposition is intentionally deferred until evaluation demonstrates a measurable benefit. No multi-agent framework is introduced.

## Phase 5 — Hardening and release

Status: in progress; initial hardening changes committed and CI-verified.

Completed and CI-verified:
- Add a Redis-backed per-user concurrency lease around model-backed QueryService execution. The lease is shared across REST and MCP workers, expires after the configured safety window, and returns 429 when the user's slots are full. Production fails closed if Redis cannot enforce the budget. Defaults: 3 concurrent queries per user and a 300-second lease.
- Reduce retrieval traces to aggregate candidate counts and evidence-quality metadata; raw vector/lexical candidates and graph excerpts are no longer copied into the trace.
- Add restricted-document regression coverage for evidence retrieval and chat generation, and verify traces do not contain the question or canonical source excerpt.
- Add provider timeout and throttling failure tests; both are normalized to the safe provider-unavailable response.

Completed in the initial hardening pass:
- Normalize model-provider exceptions to a stable HTTP 503 response. Provider exception messages are not returned to REST/MCP callers, and failed generation does not persist a conversation or success audit event.
- Revalidate MCP workspace membership for every authenticated session; a previously issued workspace token stops working after membership revocation.
- Request exception logs record correlation ID, method and exception class only; raw exception messages and traceback payloads are not written to application logs.
- Add a separate Redis-backed per-user HTTP request budget (60/minute by default) alongside the existing per-IP limit. MCP HTTP requests pass through the same FastAPI middleware.
- Add regression tests for provider failure/no persistence, revoked MCP membership, exception-message redaction, per-user rate limiting and cross-workspace document filters in the shared QueryService.

Remaining before Phase 5 acceptance:
- Add provider timeout/rate-limit-specific tests and deployment smoke checks against configured service dependencies.
- Apply the same QueryService ACL boundary to REST and MCP operations; add restricted-document regression tests for metadata, excerpts, retrieval and chat evidence.
- Add provider timeout/rate-limit-specific tests and deployment smoke checks against configured service dependencies.
- Keep traces aggregate-only: candidate counts and evidence-quality metadata, not raw candidate payloads, question text or source excerpts. Regression coverage verifies the trace boundary.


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
