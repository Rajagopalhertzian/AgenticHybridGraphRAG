# Roadmap

## Included now
- FastAPI application, initial JWT auth and workspace owner membership
- PDF upload, page extraction and chunking
- FastEmbed embeddings and Qdrant dense search
- BM25 lexical search and RRF fusion
- Groq grounded generation
- Optional Neo4j claim extraction/storage
- React starter UI and Docker Compose

## Next milestones
1. Durable Modal worker dispatch and recoverable job ledger.
2. LlamaParse adapter, OCR and parser fallback.
3. Alembic migrations and full organization/member management.
4. Durable document index generations with active-generation filtering and staged activation (implemented; cross-store writes remain compensating rather than distributed-atomic).\n5. Transactional cleanup outbox with retry/backoff, expired-lease recovery and dead-letter state (implemented; operator alerting and dead-letter administration remain follow-up work).
6. Typed graph ontology, entity resolution and safe traversal templates.
7. Leiden community detection and versioned community reports.
8. Adaptive query routing and global GraphRAG map-reduce.
9. Citation validation, graph explorer and full conversation APIs.
10. RAGAS/custom benchmark, Langfuse and Prometheus.
11. Security hardening and Modal deployment validation.
