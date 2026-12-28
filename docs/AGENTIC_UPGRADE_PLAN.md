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

Status: in progress; automated hardening and cross-protocol regression coverage are implemented. The deployment smoke-check script is added; a live deployment check is still required.

Completed and CI-verified:
- Add a Redis-backed per-user concurrency lease around model-backed QueryService execution. The lease is shared across REST and MCP workers, renews while the request is active, expires after the configured safety window if a worker dies, and returns 429 when the user's slots are full. Production fails closed if Redis cannot enforce the budget. Defaults: 3 concurrent queries per user and a 300-second renewable lease.
- Reduce retrieval traces to aggregate candidate counts and evidence-quality metadata; raw vector/lexical candidates and graph excerpts are no longer copied into the trace.
- Add restricted-document regression coverage for evidence retrieval and chat generation, and verify traces do not contain the question or canonical source excerpt.
- Add provider timeout and throttling failure tests; both are normalized to the safe provider-unavailable response.

Completed in the initial hardening pass:
- Normalize model-provider exceptions to a stable HTTP 503 response. Provider exception messages are not returned to REST/MCP callers, and failed generation does not persist a conversation or success audit event.
- Revalidate MCP workspace membership for every authenticated session; a previously issued workspace token stops working after membership revocation.
- Request exception logs record correlation ID, method and exception class only; raw exception messages and traceback payloads are not written to application logs.
- The unauthenticated readiness endpoint reports dependency state (`ok`/`error`) without returning raw database, Redis, Qdrant or Neo4j exception details.
- Add a separate Redis-backed per-user HTTP request budget (60/minute by default) alongside the existing per-IP limit. MCP HTTP requests pass through the same FastAPI middleware.
- Add regression tests for provider failure/no persistence, revoked MCP membership, exception-message redaction, per-user rate limiting and cross-workspace document filters in the shared QueryService.
- Add MCP adapter regression coverage proving restricted documents are denied by metadata/excerpt tools and excluded from evidence retrieval and answer generation.
- Add a deployment smoke-check script for liveness, dependency readiness (PostgreSQL, Redis, Qdrant and Neo4j) and Prometheus metrics.

Remaining before Phase 5 acceptance:
- Run `python scripts/smoke_check.py --base-url <deployment-url>` against a live deployment with its configured PostgreSQL, Redis, Qdrant and Neo4j services; verify the deployment's Groq credentials by completing an authenticated, evidence-backed chat request.
- Run and review the new MCP adapter regression test covering restricted-document metadata, excerpts, retrieval and answer generation; shared QueryService ACL tests remain the canonical policy tests.
- Validate lease heartbeat behavior under a live multi-worker deployment and confirm the configured Redis timeout/worker shutdown behavior.


CI uses Node.js 24-compatible GitHub Actions releases (`checkout@v5`, `setup-node@v6`, `setup-python@v6`) to avoid the Node.js 20 runtime deprecation warnings.

## Phase 24 — Cross-tenant security acceptance

**Implemented and CI verified. Live deployment security acceptance remains separate.**

- Restrict workspace audit-log reads to workspace owners and admins; HTTP regressions verify member denial, owner access and admin access.
- Revalidate current source-document ACLs before evaluation-run results, live and historical golden-dataset evidence, and persisted assistant conversation answers are returned.
- Persist source-document provenance for new assistant messages; hide answers after source ACL revocation and fail closed for legacy messages without verifiable provenance.
- Enforce strict MCP argument bounds, re-check workspace membership for every MCP connection, and prevent inaccessible duplicate-document metadata disclosure.
- Keep conversation listings scoped to workspaces where the authenticated user still has membership; conversation ownership alone does not preserve workspace access after membership revocation.
- REST and MCP document reads, retrieval evidence, graph traversal, and workspace-scoped vector/graph cleanup use server-derived workspace and document authorization boundaries.
- CI acceptance includes HTTP regressions for restricted document reads, upload deduplication, evaluation and dataset evidence, audit-log roles, conversation membership revocation and conversation source-ACL revocation; MCP tests cover membership revocation and restricted-document access across all read-only tools.
- CI is necessary but does not certify production security. Deployment, migrations, runtime configuration, multi-worker behavior and live tenant-isolation checks remain operational acceptance tasks.

## Phase 25 — Production security and deployment acceptance

**In progress; first implementation slice submitted for CI verification. Live deployment acceptance remains blocked until a reachable deployment URL and runtime access are available.**

- Add baseline HTTP response headers (X-Content-Type-Options, X-Frame-Options, Referrer-Policy, and restrictive Permissions-Policy) through application middleware, with regression coverage. This does not claim TLS enforcement, HSTS, or a Content Security Policy; those require confirmed reverse-proxy and frontend deployment contracts.
- CORS hardening: validate explicit HTTP(S) origins, reject wildcard/null/path/credential origins, require HTTPS non-local origins in production, and restrict browser methods to GET/POST/PATCH/DELETE and headers to Authorization/Content-Type. MCP allowed origins are derived from the same validated origin list. Regression tests reject unapproved methods and headers.
- MCP host hardening: validate comma-separated host/IP allowlists, normalize and deduplicate entries, reject malformed host/port values, and reject wildcard-port or loopback/test hosts in production. Document exact-host deployment configuration and add settings regression coverage.
- Trusted reverse-proxy boundary: explicitly enable Uvicorn proxy-header handling with an exact-IP allowlist; default to trusting no forwarded-header peers; reject CIDRs, hostnames, ports and wildcard trust; document proxy header sanitization and network isolation; add configuration tests.
- Trusted proxy boundary is implemented and CI-verified. Production migration/startup integrity is implemented and CI-verified: production no longer uses ORM create_all, checks the expected Alembic head, and fails closed on incomplete startup recovery.
- Redis query-slot lease reliability is under CI verification: add a disposable Redis service and real-Redis integration tests for exclusive acquisition, lease expiry, renewal, stale-token-safe release, and concurrent acquisition. Live multi-worker deployment validation remains operational acceptance.
- Operational acceptance remains separate from CI: run authenticated REST and read-only MCP smoke tests against the deployed service, verify migrations and dependency health, and test tenant isolation and lease renewal across API workers.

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

## Phase 6 — LangGraph orchestration foundation

**Implemented and CI verified.**

- Added pinned `langgraph==1.0.5`.
- Added request-scoped `query_preflight` StateGraph with input guardrail, conditional invalid-input termination, deterministic query planning and policy gate.
- Routed both chat execution and MCP evidence retrieval through the same preflight graph.
- Kept QueryService as the canonical workspace/document authorization, retrieval, evidence validation, generation and persistence boundary.
- Added bounded graph recursion configuration and unit tests for valid routing, invalid-input termination, action refusal, risk-signal propagation and planner limits.
- No checkpoint persistence, LLM-based planner, autonomous tool execution or frontend activity stream is claimed in this phase; those remain later phases.
- See [LangGraph orchestration design](LANGGRAPH_ORCHESTRATION.md).

## Phase 7 — conditional retrieval and evidence evaluation graph

**Implemented and CI verified in workflow run #181 (full test suite).**

- Added a request-scoped LangGraph retrieval graph with separate vector, hybrid and graph retrieval nodes.
- The graph routes from the immutable QueryPlan strategy; unsupported/none strategy skips retrieval.
- QueryService injects a server-side retrieval callback that performs workspace membership checks, document ACL filtering, canonical SQL evidence reconstruction and context bounding before evidence enters graph state.
- Added an evidence evaluator node. Vector/hybrid retrieval can perform at most one bounded retry when no usable authorized evidence is found, increasing top_k up to 12. Graph-only retrieval is not repeated without a meaningful expansion.
- Added aggregate execution events for retrieval node, evidence evaluator and retry; events contain counts and status, not question text or source excerpts. Retrieval trace state stores aggregate candidate counts rather than raw retriever candidate payloads.
- Chat execution and MCP evidence retrieval now consume the same retrieval graph output; MCP still returns evidence only and never invokes answer generation.
- Added tests for vector routing/retry, hybrid routing, graph no-retry and none-strategy skip.
- Graph state is request-scoped and ephemeral; checkpointing and durable event streaming remain future phases.


## Phase 8 — Agent execution activity UI

**Implemented and CI verified in workflow run #181 (frontend build and full backend test suite).**

- Knowledge Chat displays request-scoped orchestration traces: intent, retrieval strategy, risk, execution steps, evidence assessment, retry count and answer verification.
- Includes citations and a collapsible raw trace. This is not durable agent memory or autonomous background execution.


## Phase 9 — Production reliability

**Implemented; CI verified in workflow run #140.**

- Renew the Redis-backed per-user query concurrency lease while a request is active. Renewal uses Redis server time and only extends an existing lease; a missing lease is never recreated. If a worker exits or crashes, the lease expires naturally.
- Keep the same distributed slot budget for REST and MCP because both execute through QueryService.
- Improve deployment smoke-check diagnostics: distinguish timeouts, connection failures, invalid JSON and HTTP failures while never printing response bodies, environment values or exception messages.
- Add regression tests for lease renewal and safe smoke-check failure categories.
- Live multi-worker heartbeat and deployment smoke checks remain deployment acceptance tasks; CI tests do not substitute for those checks.


## Phase 10 — Agentic evaluation framework

**Routing evaluation implemented; CI verified in workflow run #140.**

- Added a version-controlled 13-case JSONL golden dataset covering document Q&A, summaries, comparisons, graph relationship/path questions, unsupported tool/secret requests, suspicious instruction markers and explicit retrieval-mode overrides.
- Added deterministic evaluator for intent, retrieval strategy, risk and exact-match accuracy.
- Added CLI report generation at `artifacts/agentic-routing-evaluation.json`; non-zero exit on exact-match failures.
- Added tests for golden baseline, per-dimension metric calculation, malformed JSONL and empty datasets.
- Evaluation is independent of Groq and live infrastructure.
- Retrieval relevance, groundedness, citation correctness, answer quality and latency are not claimed by this routing-only slice; they require separate datasets and evaluation runs.


## Phase 11 — Retrieval and evidence evaluation

**Implemented; CI verification pending.**

- Added an offline evaluator for recorded ranked retrieval outputs against independently reviewed relevant chunk IDs.
- Reports macro Precision@K, Recall@K, MRR and nDCG@K overall and by vector, hybrid and graph retrieval channel.
- Adds citation precision against valid answer evidence labels and citation coverage against independently required citation labels.
- Added an eight-case functional JSONL fixture and regression tests for metric behavior, invalid K, malformed and empty datasets.
- Added `scripts/evaluate_retrieval.py` and `docs/RETRIEVAL_EVALUATION.md`.
- This phase does not execute live retrievers or claim production retrieval quality. The fixture is a functional baseline; production evaluation requires anonymized corpus queries and independent relevance judgments.
- LLM-judged faithfulness, answer relevancy, context precision/recall and answer correctness remain a separate RAGAS runner requiring a reviewed reference dataset and explicitly configured evaluator model/embeddings. Latency and token cost must be measured on live runs.


## Phase 12 — RAGAS model-judged evaluation

**Implemented; CI verification pending.**

- Added validated JSONL loader for reviewed evaluation rows: unique case ID, question, application response, retrieved context excerpts and reference answer.
- Added an opt-in RAGAS 0.4.4 runner using collections metrics: Faithfulness, Answer Relevancy, Context Precision, Context Recall, Answer Correctness and Noise Sensitivity.
- Uses configured OpenAI evaluator model plus `text-embedding-3-small`; evaluator calls have a 45-second timeout and automatic retries disabled.
- Added a small synthetic functional fixture, schema/duplicate/malformed-data tests, CLI and report output under `artifacts/ragas-evaluation.json`.
- API calls require explicit `--run` and `OPENAI_API_KEY`; CI tests schema only and do not incur model or embedding charges.
- This fixture is not a product benchmark. Use independently reviewed, anonymized recorded outputs for quality conclusions. Scores are LLM judgments and should be compared only with fixed datasets, evaluator configuration and metric versions.


## Phase 13 — Live retrieval and answer evaluation capture

**Implemented; CI verification pending.**

- Added an opt-in capture utility that sends reviewed evaluation questions to the authenticated REST chat endpoint for a selected workspace.
- Capture requests use the same canonical QueryService, server-derived user identity, workspace membership checks and document ACL validation as ordinary chat.
- Converts returned answer and citation quotes into the Phase 12 RAGAS JSONL schema; repeated quotes are deduplicated and cases without cited context are rejected.
- Input requires unique IDs, question, independently reviewed reference, bounded retrieval mode/top_k and optional explicit document filter.
- Authentication token is read only from environment; no token is written to dataset/report output. Errors avoid printing response bodies or credentials.
- Output is local and may contain confidential source excerpts; docs instruct users to review/anonymize and not commit captured corpora by default.
- Added transformation tests and `docs/LIVE_EVALUATION_CAPTURE.md`.
- Capture performs live chat requests that may persist conversation and audit records. The capture and RAGAS scoring stages are separate; external evaluator API usage remains opt-in via Phase 12 `--run`.


## Phase 14 — Workspace feedback analytics

**Implemented and CI verified.**

- Added authenticated workspace-level aggregate feedback endpoint for existing helpful/not-helpful response ratings.
- Reports overall counts, helpful-rate and daily aggregate trend within a bounded 1–90 day window.
- Enforces workspace membership; returns 404 for non-members.
- Does not expose individual user/message identifiers or free-text feedback reasons.
- Added unit tests for count math, empty windows and unknown rating handling.
- Documented endpoint and interpretation in `docs/FEEDBACK_ANALYTICS.md`.
- This is a descriptive human feedback signal; it does not replace independently labeled retrieval/answer evaluation.


## Phase 15 — Feedback analytics UI

**Implemented; CI verification pending.**

- Added a Feedback analytics workspace navigation view consuming the authenticated Phase 14 aggregate summary API.
- Provides selectable 7/30/90-day reporting windows, total/helpful/not-helpful counts, helpful rate and a daily activity bar visualization.
- The UI displays aggregate data only and does not surface individual feedback identities or free-text reasons.
- Empty-window state is handled explicitly; loading and API errors use the existing app feedback patterns.
- Added responsive dashboard styling.


## Phase 16 — Operational observability

**Implemented; CI verification pending.**

- Extended the existing Prometheus instrumentation with canonical query counts, success/error outcomes, query latency, evidence-source counts, estimated context/answer token volumes and evidence-quality counters.
- Instrumented the shared QueryService boundary so REST and MCP query calls use the same metrics path.
- Restricts metric labels to bounded retrieval modes, outcomes and evidence-quality categories; excludes tenant/user/document IDs, questions, source text and arbitrary exception values.
- Added tests for bounded labels and aggregate metric recording.
- Documented scraping, health checks, alerting considerations, token-estimation limitations and multi-process caveats in `docs/OPERATIONAL_OBSERVABILITY.md`.
- Dollar cost is intentionally not reported because verified provider usage and pricing data are not currently exposed by the generation path.


## Phase 17 — Final acceptance and release validation

**Implementation and CI acceptance checks complete in workflow run #181; live deployment acceptance remains pending.**

- Fix and verify the frontend TypeScript/Vite build after the feedback analytics integration.
- Extend the deployment smoke check with an optional authenticated API identity check. The token is supplied through `AGENTIC_HYBRID_GRAPHRAG_TOKEN` or `--token`; it is never printed or written to output.
- Keep the smoke check non-destructive: liveness, dependency readiness, metrics reachability and authenticated identity only. It does not upload documents, persist chat messages or call paid model APIs.
- Retain automated tests for workspace isolation, document ACLs, MCP workspace-scoped JWTs, membership revocation, read-only MCP tool registration, restricted-document exclusion, guardrail routing/output behavior, and bounded metrics labels.
- CI acceptance: workflow run #181 passed frontend-build and backend-checks; backend completed compileall and the full pytest suite, including authenticated smoke-check tests.
- Remaining operator acceptance: deploy the current main commit; apply migrations; confirm API and worker health; run the smoke-check script against the deployment with AGENTIC_HYBRID_GRAPHRAG_TOKEN; verify MCP bearer token and allowed-host/origin settings; perform evidence-backed REST chat and read-only MCP checks in a non-production workspace; validate Redis lease heartbeat with multiple API workers.
- Phase 5 live deployment and multi-worker checks are prerequisites for final release sign-off. No production deployment URL or live runtime access is configured here, so these checks remain pending rather than being marked passed.
- CI does not prove production security, multi-worker lease behavior, retrieval quality, model grounding, provider billing accuracy or deployment availability; those require live, representative validation.


## Phase 18 — Ontology-aware safe graph traversal

**Implementation added; CI verification pending.**

- Introduced deterministic traversal limits: depth 1–3, result count 1–50, up to 10 normalized entity terms, and bounded explicit document filters.
- Graph search uses a fixed Neo4j relationship pattern; user-controlled terms and document identifiers are passed as parameters, not interpolated into Cypher.
- Direct claims are explicitly scoped to the target workspace and document ACL set supplied by QueryService.
- Expanded paths require every path node to belong to the target workspace and every claim on the path to belong to the authorized document set. Empty ACL scopes return without opening Neo4j.
- Expansion is capped at three claim hops and results are deduplicated and bounded.
- Added unit coverage for request policy boundaries and mocked query construction, including workspace/document filters and injection-shaped entity terms.
- QueryService continues to validate graph evidence against canonical SQL document/chunk state and the user's read permission before evidence reaches generation.
- Live Neo4j ACL/path integration testing remains a deployment acceptance item; CI query-mock tests do not prove live database behavior.


## Phase 19 — Live Neo4j traversal and ACL integration

**Implementation added; CI verification pending.**

- Added a disposable Neo4j 5.26 service to backend CI and enabled live graph integration tests during the backend pytest run.
- Added an end-to-end graph-store test that writes a multi-hop claim chain, runs the actual bounded Cypher traversal, and verifies that expanded results include only claims from the explicitly authorized document set.
- The same test seeds a restricted-document edge and a second workspace with a colliding entity name, asserting neither restricted evidence nor cross-workspace claims appear in results.
- Test data uses unique workspace/document identifiers and is removed in a cleanup path; local test runs remain opt-in via NEO4J_INTEGRATION_TESTS=1.
- This validates live Neo4j query behavior in CI; it does not replace deployed-environment ACL, credential, backup, or multi-worker acceptance.


## Phase 20 — Workspace-scoped graph cleanup

**Implementation added; CI verification pending.**

- Require workspace identity for graph cleanup operations and pass the outbox task's workspace ID into Neo4j deletion.
- Scope claim deletion by both workspace ID and document ID, including chunk-level cleanup.
- Scope orphan-entity collection to the same workspace; cleanup must never mutate another tenant's graph.
- Extend the live Neo4j integration test to reuse a document identifier across two workspaces, delete one tenant's chunk, and verify the other tenant's claim remains queryable.
- Preserve the transactional cleanup outbox and its retry semantics.



## Phase 21 — Cross-store document deletion lifecycle

**Implementation added; CI verification pending.**

- Replace synchronous best-effort Qdrant/Neo4j deletion in the document DELETE route with durable cleanup-outbox records.
- Capture every SQL chunk ID across all document generations and enqueue vector plus workspace-scoped graph cleanup in the same SQL transaction as document deletion.
- Commit the authoritative SQL deletion before attempting source-file removal; never swallow an external index deletion failure without a durable retry record.
- Add HTTP-level regression coverage asserting document deletion creates both workspace-scoped cleanup tasks with the complete chunk-ID set.


## Phase 22 — Retrieval and citation evaluation integrity

**Implemented and CI verified in workflow run #261.**

- Deduplicate retrieved and relevant chunk IDs before computing precision, recall, MRR and nDCG so duplicate vector/lexical results cannot inflate ranking scores.
- Validate metric inputs and reject boolean/non-integer cutoffs and malformed identifiers.
- Count citation coverage only when a required citation is both emitted by the answer and valid against the case's retrieved evidence.
- Add regression tests for duplicate retrieval IDs, malformed metric inputs and invalid required citations.


## Phase 23 — Adversarial input normalization and guardrail regression

**Implementation added; CI verification pending.**

- Normalize common invisible Unicode splitters (zero-width space/non-joiner/joiner, BOM and soft hyphen) after NFKC so they cannot trivially split known prompt-injection marker phrases before deterministic detection.
- Preserve ordinary script shaping/joining characters; this is targeted canonicalization, not broad Unicode deletion.
- Keep injection detection as a defense-in-depth risk signal only. It does not authorize or deny workspace/document access, and it is not a complete prompt-injection classifier.
- Add a regression test for full-width Unicode plus zero-width marker obfuscation and extend the golden guardrail dataset.
- Require the complete backend suite, guardrail golden evaluator, quality gate, frontend build and Compose validation before merge.


## Phase 24 — Cross-tenant security acceptance

**Implementation in progress; CI verification pending.**

- Treat content-hash deduplication as an optimization, never as an authorization shortcut.
- Ensure upload deduplication does not disclose the identifier or processing state of a restricted document to a workspace member who lacks read permission.
- Add HTTP-level regressions for inaccessible restricted duplicates and authorized workspace-visible duplicates.
- Harden MCP numeric and document-filter arguments against Python bool-as-int coercion, non-integer values, empty identifiers and oversized filters.
- Enforce strict integer validation for excerpt page numbers and character limits in the canonical QueryService, so every adapter receives the same boundary checks.
- Add parameterized MCP and service-level regressions for malformed values.
- Restrict evaluation-run list, detail, export, cancel and comparison operations to the run creator; workspace membership alone must not disclose persisted answers or source excerpts.
- Re-check current read access to every source document recorded on a run before returning its results, so later ACL revocation also blocks access.
- Add HTTP-level regressions proving another workspace member cannot enumerate, inspect, export, cancel or compare a run that contains restricted-document evidence.
- Re-check current document read ACLs for every chunk referenced by live golden cases and immutable dataset-version snapshots before returning, exporting, mutating, or evaluating a dataset.
- Add HTTP regressions proving restricted reference answers and chunk IDs remain inaccessible to workspace members after ACL revocation, including historical versions.
- Restrict workspace audit-log reads to workspace owners and explicitly assigned admins; ordinary membership must not expose ACL-change history, resource identifiers or administrative metadata.
- Add HTTP regressions proving members are denied while workspace owners and admins can inspect audit events.
- Continue the acceptance pass across REST, MCP, retrieval evidence, graph traversal and workspace-scoped cleanup. A passing CI suite is necessary but does not replace live deployment verification.


- Persist canonical source-document IDs on each new assistant conversation message and re-check current document ACLs before returning that answer in conversation history.
- Hide legacy assistant messages without provenance and omit new answers if any contributing document is deleted, moved outside the conversation workspace, or no longer readable by the caller.
- Add an HTTP regression for permission grant, history visibility, permission revocation, and fail-closed legacy history behavior.
