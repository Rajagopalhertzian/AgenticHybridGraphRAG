# LangGraph Query Orchestration

## Phase 6 scope

The query request now enters a request-scoped LangGraph preflight subgraph:

1. `input_guardrail` normalizes and validates the user question.
2. A conditional edge terminates invalid requests before planning.
3. `query_planner` creates the bounded deterministic QueryPlan.
4. `policy_gate` authorizes or refuses unsupported action/secret requests.

The existing `QueryService` remains the canonical execution and security boundary. It continues to derive workspace membership and document ACLs from the authenticated user, validate evidence against canonical SQL rows, retrieve from Qdrant/Neo4j, verify citations and persist conversations.

## Deliberate boundaries

- No checkpoint persistence yet; the graph state is request-scoped and ephemeral.
- No autonomous LLM planner or unrestricted tool execution.
- No new Search API or page.
- No identity, workspace or document permissions are accepted from graph state as authority.
- REST and MCP continue to use the same canonical QueryService.
- The graph is intentionally a small preflight subgraph in Phase 6. Retrieval, evidence evaluation, bounded retries and resumable approval are later phases.

## Verification

Run backend tests with:

```cmd
docker compose run --rm backend pytest -q
```

The focused test module is `tests/test_agentic_orchestration.py`.
