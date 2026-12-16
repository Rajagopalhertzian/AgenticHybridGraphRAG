# AgenticHybridGraphRAG — Evaluation

## Phase 10: deterministic routing evaluation

The first evaluation slice measures the deterministic query preflight pipeline. It does not call Groq, PostgreSQL, Qdrant, Neo4j or Redis, so it is repeatable in CI and can run without credentials.

### Golden dataset

`backend/evaluation/golden_routing.jsonl` contains representative query cases with expected intent, retrieval strategy and risk level. Add a new case whenever routing behavior changes or a routing regression is found. Keep expected values reviewed rather than deriving them from the planner under test.

### Run locally

From the repository root:

```cmd
python scripts/evaluate_agentic.py
```

The command writes a JSON report to `artifacts/agentic-routing-evaluation.json` and exits non-zero if any case fails exact match. Override paths with `--dataset` and `--output`.

### Metrics

- **Intent accuracy:** fraction of cases with the expected intent.
- **Strategy accuracy:** fraction with the expected retrieval strategy.
- **Risk accuracy:** fraction with the expected risk level.
- **Exact-match accuracy:** fraction where all three dimensions match.

A perfect score on this small, curated dataset is a regression baseline, not evidence of production-level routing quality. Expand the dataset with anonymized, representative queries and independently reviewed labels before using these metrics as a release gate.

### Evaluation boundaries and next slices

This phase does not claim retrieval relevance, faithfulness, answer correctness or latency quality. Those require query/evidence/reference-answer datasets and live or recorded retrieval/generation runs. They should be evaluated separately, with RAGAS metrics only where the available reference data and metric semantics support them.
