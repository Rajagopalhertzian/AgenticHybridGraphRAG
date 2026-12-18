# Operational observability — Phase 16

The API exposes Prometheus metrics at `GET /metrics` (Prometheus exposition format). Scrape this endpoint from a trusted monitoring network; it is intentionally not linked from the tenant-facing workspace UI.

## HTTP signals

- `hybridgraphrag_http_requests_total{method,route,status}`: request counts.
- `hybridgraphrag_http_request_duration_seconds{method,route}`: HTTP latency histogram.
- Structured request logs include request ID, normalized route, method, status and latency. Exception logs contain the exception type, not its message.

## Canonical query signals

The REST chat route and MCP query path share `QueryService.execute`, so both contribute:

- `hybridgraphrag_queries_total{mode,outcome}`: successful and failed queries by bounded retrieval mode.
- `hybridgraphrag_query_duration_seconds{mode}`: end-to-end canonical query latency.
- `hybridgraphrag_query_evidence_sources{mode}`: count of authorized citations returned.
- `hybridgraphrag_query_estimated_context_tokens{mode}`: context token estimate based on character count.
- `hybridgraphrag_query_estimated_answer_tokens{mode}`: answer token estimate based on character count.
- `hybridgraphrag_query_evidence_quality_total{mode,quality}`: evidence-quality outcomes.

Labels are deliberately bounded to retrieval mode, outcome and evidence-quality category. Do not add workspace IDs, user IDs, document IDs, questions, model output, or arbitrary exception strings as metric labels.

## Token and cost interpretation

Token values are estimates (characters divided by four), not provider-reported token usage. The current Groq generation wrapper does not expose verified usage/billing data to the query service. Consequently this phase does not publish dollar cost or claim exact token accounting. Add cost reporting only after capturing provider usage metadata and applying a versioned model-pricing source.

## Health and operations

- `GET /health/live`: process liveness.
- `GET /health/ready`: readiness across PostgreSQL, Redis, Qdrant and Neo4j.
- `GET /metrics`: Prometheus scrape endpoint.

Keep `/metrics` behind trusted network access or an authenticated metrics gateway in production. Configure Prometheus scrape intervals and retention according to deployment capacity. Alert on sustained HTTP 5xx rates, query error rates, p95 query latency, dependency readiness failures and worker queue backlog. Establish service-level objectives only after collecting representative baseline traffic.

## Limitations

Metrics are process-local Prometheus client metrics. In a multi-worker or multi-replica deployment, configure Prometheus multiprocess collection or scrape/aggregate each process appropriately; do not interpret one process's counters as cluster-wide totals. Queue backlog and provider spend are not measured by this phase.
