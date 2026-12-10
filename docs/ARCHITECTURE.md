# HybridGraphRAG architecture

## Request and retrieval path

React/TypeScript workspace → FastAPI authenticated API → workspace/document ACL filter → dense Qdrant retrieval and/or Neo4j claim/path retrieval → BM25 + dense reciprocal-rank fusion → evidence-grounded Groq generation → source citations and persisted conversation.

The API reports the retrieval mode, vector/lexical candidates, fused results, graph claims/path provenance, final evidence count, approximate context tokens and request latency. Graph claims are checked against live indexed chunk rows before being used or cited, so stale derived-index entries cannot independently authorize evidence.

## Document ingestion

Upload and duplicate detection → PostgreSQL document/job record → Redis/RQ durable queue → worker stages:

1. Parse PDF and record page count
2. Chunk and persist source-linked chunks
3. Embed and upsert Qdrant vectors
4. Extract canonical entities/claims and persist Neo4j provenance
5. Mark the document indexed only after successful completion

Stage and progress values are worker-reported. RQ retries are bounded and scheduled; job IDs are persisted and queued/processing records are reconciled after API restart. Re-indexing removes prior chunk/vector/claim artifacts before rebuilding. A failure is visible with an error and retry action.

## Data stores

- PostgreSQL is canonical for accounts, workspaces, ACLs, source files' metadata, chunks, conversations, audit events, Golden Dataset versions, evaluation runs and per-case results.
- Qdrant stores dense vectors with workspace/document metadata filters.
- Neo4j stores workspace-scoped entities and claim relations linked to source document and chunk IDs.
- Redis backs RQ queues, retry scheduling and API rate limiting.
- Compose stores original PDFs on a mounted local upload directory. Modal requires a durable external file/object store; container-local paths are not sufficient for production persistence.

## Evaluation path

Golden Dataset version snapshot → asynchronous evaluation worker → each question run independently through Vector, Graph and Hybrid modes → deterministic retrieval metrics plus RAGAS judge metrics → persisted case evidence, score/status, latency and run metadata.

RAGAS metrics use the configured Groq model as judge and FastEmbed for embedding-dependent metrics. Unavailable/error/not-applicable metrics remain explicitly marked. Runs record dataset snapshot/version, model, prompt version, retrieval parameters, build version and document ACL scope.

## Security and operations

- Server-side workspace membership and document ACL checks on retrieval and resource APIs.
- Restricted document grants and audit events.
- JWT authentication, request IDs, structured request logs, Redis-backed per-client rate limiting and Prometheus HTTP metrics.
- Alembic startup migration, liveness/readiness probes and Docker Compose worker.
- Modal API and worker entrypoints use external persistent services and secrets.

## Reliability boundary

This architecture includes durable local job handling and automated tests, but deployment readiness depends on live infrastructure validation, real service credentials, durable file storage, RAGAS quota/cost controls and operational worker supervision. Chat is currently request/response rather than token-streamed; global graph community summarization and candidate-question generation are not implemented.
