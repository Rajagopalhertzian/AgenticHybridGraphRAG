# AgenticHybridGraphRAG

Agentic hybrid vector + knowledge-graph retrieval workspace built with FastAPI, React/TypeScript, PostgreSQL, Qdrant, Neo4j, Redis/RQ, Groq and FastEmbed.

## Capabilities implemented

### Reliability and document lifecycle
- Workspace membership and document-level read/write ACLs, restricted-document grants and audit history.
- PDF upload with duplicate detection, durable Redis/RQ ingestion, bounded retries, job recovery and re-indexing.
- Worker-reported parsing, chunking, embedding and graph-extraction stages; progress is not simulated.
- Document details, page/chunk/entity/relation counts, indexing duration, retry, re-index, preview, rename and delete.
- Alembic startup migration and health/readiness endpoints.

### Knowledge Chat and graph
- Vector, Graph and Hybrid retrieval modes with workspace, indexed-document and ACL filters.
- Hybrid dense + BM25 reciprocal-rank fusion; bounded graph traversal and source-linked claims.
- Live database chunk validation prevents stale vector/graph artifacts from being cited after a re-index or deletion.
- Conversation history, rename/delete, citations, evidence inspection, retrieval trace and answer feedback.
- Graph Explorer with entity search, one-to-three-hop depth, source provenance and JSON export.

### Golden Dataset and evaluation
- Persistent workspace datasets and test cases with reference answers/chunks, required entities/relations, answerability, category and difficulty.
- JSONL/CSV import and export; dataset versions increment when cases change.
- Asynchronous, cancellable and persisted independent Vector, Graph and Hybrid runs.
- Deterministic Precision@K, Recall@K, MRR@K, nDCG@K and annotated graph entity/relation metrics.
- RAGAS Faithfulness, Answer Relevancy, Context Precision/Recall, Answer Correctness and Noise Sensitivity using Groq as judge and the local FastEmbed model for embeddings.
- Each metric stores its actual score or an explicit error/not-applicable state. No synthetic score placeholders.
- Run metadata includes dataset version, model, prompt version, retriever settings, build identifier, latency, evidence and JSON/CSV report export.

### MCP integration
- Four read-only tools for knowledge Q&A, evidence retrieval and authorized document metadata/excerpts.
- Streamable HTTP endpoint mounted at `/mcp` and local stdio transport.
- Existing application bearer JWT authentication, workspace membership checks, document ACLs, bounded outputs and audit events; MCP calls reuse QueryService.
- No arbitrary SQL, shell, filesystem, write or administrative tools.

See [MCP setup and security guide](docs/MCP.md).

## Operations
- Redis rate limiting, request IDs, structured request logs and Prometheus metrics at `/metrics`.
- Docker Compose includes API, RQ worker and Redis.
- Modal API and a separately run Modal worker entrypoint are provided.
- CI runs backend compile/tests and a frontend production build using Node.js 24-compatible GitHub Actions. `python scripts/smoke_check.py --base-url <API_BASE_URL>` checks live liveness, configured dependency readiness and metrics endpoints.

## Local setup

From the repository root:

1. Copy `.env.example` to `.env`.
2. Set a real `GROQ_API_KEY`. Use a model currently enabled for your Groq account; the example is `openai/gpt-oss-120b`.
3. Replace `SECRET_KEY` with a unique random value of at least 32 characters before using `ENVIRONMENT=production`.
4. Start the stack:

```bash
docker compose up --build -d
docker compose ps
```

The backend runs `alembic upgrade head` before serving. The RQ worker consumes ingestion and evaluation queues. Check:

- UI: http://localhost:5173
- API docs: http://localhost:8001/docs
- Liveness: http://localhost:8001/health/live
- Readiness: http://localhost:8001/health/ready
- Metrics: http://localhost:8001/metrics

Register, create a workspace, upload a PDF and wait for its actual status to reach `indexed`. Add manually verified cases to a Golden Dataset before running evaluation.

## Modal deployment

The API and worker need the same external persistent services and environment settings. The Modal secret `graphintel-secrets` must include production values for `DATABASE_URL`, `GROQ_API_KEY`, `GROQ_MODEL`, `QDRANT_URL`, `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`, and an externally reachable `REDIS_URL`. Do not use the Compose-only hostname `redis` from Modal.

Deploy the API and worker code from the repository root:

```bash
modal deploy modal_app.py
modal deploy modal_worker.py
```

Start a worker invocation in a separate terminal:

```bash
modal run modal_worker.py
```

The RQ worker invocation is bounded by Modal's 24-hour execution window; restart it after that window. Validate external networking, durable upload/object storage, secrets, worker availability and smoke tests in the target Modal environment before relying on the deployment.

## Agentic upgrade

See [the phased implementation plan](docs/AGENTIC_UPGRADE_PLAN.md) for routing, guardrails, MCP scope and release acceptance criteria. Phases 1–4 (policy, canonical QueryService, read-only MCP, bounded evidence assessment and output verification) are implemented and CI-verified. Phase 5 hardening is in progress: provider failures are normalized, revoked MCP workspace membership is rechecked, request exception logs redact raw exception messages, authenticated HTTP requests have a Redis-backed per-user budget in addition to the per-IP limit, model-backed queries use a cross-worker per-user concurrency lease, and MCP ACL regression tests cover restricted-document access. A deployment smoke-check script is available; live environment validation remains outstanding.

## Architecture

**System design diagram:** [Open architecture diagram (Mermaid)](docs/architecture/HybridGraphRAG-system-architecture.md) · [Editable Eraser architecture](https://app.eraser.io/workspace/wEgeGSZ47vWUYA56hfTd?diagram=13bpwmT7UkD9ZFvXPvP8&layout=canvas) · [Ingestion/query sequence diagram](https://app.eraser.io/workspace/wEgeGSZ47vWUYA56hfTd?diagram=cbMLC7T_DKfrPhN9ei4-&layout=canvas)


- PostgreSQL: users, workspaces, document/job metadata, chunks, conversations, ACLs, datasets and evaluation records.
- Qdrant: dense embeddings with workspace/document payload filters.
- Neo4j: workspace-scoped entities, claims and chunk provenance.
- Redis/RQ: durable ingestion and evaluation queues, delayed retry scheduling and API rate limits.
- FastEmbed: local vector embeddings and RAGAS evaluation embeddings.
- Groq: grounded answer generation, graph extraction and RAGAS judge.
- Local mounted upload directory: source PDFs for Compose. Modal requires a separately configured durable storage path; local container storage is not a production object store.

## Deployment operations and release checklist

### Compose operations

The Compose stack is intended for local development and acceptance testing. Its published database ports and bundled development credentials are **not production defaults**. For a production deployment:
- Keep PostgreSQL, Redis, Qdrant and Neo4j on private networks; do not publish their ports to the public host.
- Set unique, high-entropy credentials and a production `SECRET_KEY`; store secrets in the deployment secret manager, not in committed `.env` files.
- Configure TLS at the ingress/reverse proxy, restrict CORS to the deployed frontend origin, and set the MCP host allowlist to exact trusted hostnames.
- Use managed/persistent services and durable object storage for uploaded source PDFs. Back up database state and upload objects together, and periodically test restore procedures.
- Use resource limits, monitoring/alerts, log retention, and a controlled update/rollback process appropriate to the target environment.

Useful local operational commands:

```bash
# Inspect service state and recent logs
docker compose ps
docker compose logs --tail=200 backend worker

# Recreate services after configuration or image changes
docker compose up --build -d

# Run the API smoke check against the local API
python scripts/smoke_check.py --base-url http://localhost:8001

# Stop services while preserving named volumes
docker compose down

# DESTRUCTIVE: removes named database/vector/graph volumes
# Do not run unless intentionally resetting all persisted data.
docker compose down -v
```

### Release acceptance checklist

Before calling a deployment release-ready, verify all of the following in the target environment:

1. CI backend tests, frontend production build, and Compose configuration validation pass on the exact release commit.
2. `/health/live` and `/health/ready` respond successfully; readiness reflects configured dependency availability.
3. Register/login, workspace membership, ACL-denied access, document upload/indexing, and deletion are exercised with real service dependencies.
4. Knowledge Chat Vector, Graph and Hybrid modes return grounded citations; test inaccessible and deleted/re-indexed source chunks.
5. MCP Streamable HTTP auth is checked with valid, expired, invalid, and workspace-mismatched credentials; confirm restricted-document ACLs are honored.
6. Queue retry/recovery, evaluation execution/cancellation, Redis-backed limits and concurrency lease behavior are validated under representative load.
7. Backups, restore, TLS, secret rotation, private service networking, monitoring and rollback are documented and exercised.

Passing repository CI is evidence of automated correctness checks; it is not equivalent to live deployment acceptance. Live checks require a running environment and deployment-specific credentials/configuration.

## Current limitations / validation boundary

This implementation is a substantial runnable engineering release, but it is not a claim of fully validated production operation. The repository CI and automated regression checks must pass before merge, and the deployed stack still needs live end-to-end tests against real Postgres/Qdrant/Neo4j/Redis/Groq credentials.

- RAGAS judging makes multiple LLM calls per question and can consume API quota; run small reviewed datasets first. Cost/token accounting is not yet exact.
- Chat responses are request/response (not token-streaming).
- Candidate-question generation and approval workflow, full graph community detection/global GraphRAG summarization, document version snapshots and automatic regression thresholds remain future work.
- Modal worker and persistent file storage require environment-specific operational validation.

See `docs/API_EXAMPLES.md` for API request examples. Never use development secrets in production.
