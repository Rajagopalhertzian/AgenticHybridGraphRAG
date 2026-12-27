# Roadmap

## Implemented foundations
- FastAPI application, JWT authentication, workspace membership and document ACLs.
- PDF ingestion, parsing, chunking, embeddings, Qdrant dense retrieval and BM25/RRF hybrid retrieval.
- Optional Neo4j claim extraction and graph retrieval.
- React UI and Docker Compose development stack.
- Durable worker dispatch and recoverable ingestion/evaluation job handling.
- Durable document index generations with active-generation filtering and staged activation. Cross-store writes use compensating cleanup rather than distributed transactions.
- Transactional cleanup outbox with retry/backoff, expired-lease recovery and dead-letter state.
- Workspace-admin cleanup health, task inspection and audited dead-letter replay.
- Retention-safe generation garbage collection: active generations are excluded; external cleanup is persisted before SQL history is purged; pending/dead cleanup blocks deletion.
- Typed graph ontology foundation: bounded canonical entity names, allowlisted entity types and predicates, normalized claim validation before Neo4j writes.\n- Entity identity foundation: workspace-scoped case-folded canonical keys, explicit alias normalization, source mention provenance, and fail-closed handling of ambiguous legacy identities and alias collisions.

## Remaining milestones
1. LlamaParse adapter, OCR and parser fallback.
2. Full organization/member management and production migration review.
3. Complete typed graph ontology and entity resolution: review/backfill legacy identity collisions, add ontology-aware safe traversal templates, and expose audited alias resolution.
4. Leiden community detection and versioned community reports.
5. Adaptive query routing and global GraphRAG map-reduce.
6. Citation validation, graph explorer and full conversation APIs.
7. RAGAS/custom benchmark, Langfuse and Prometheus.
8. Security hardening, load testing and Modal deployment validation.
