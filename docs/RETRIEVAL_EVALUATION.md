# Retrieval and evidence evaluation

## Phase 11: deterministic offline evaluation

Run from the repository root:

```cmd
python scripts/evaluate_retrieval.py
```

The command evaluates a reviewed JSONL dataset and writes `artifacts/retrieval-evaluation.json`. Use `--k 3`, `--dataset <path>` or `--output <path>` to override defaults.

### Retrieval metrics

- **Precision@K:** relevant retrieved chunks in the first K positions divided by K.
- **Recall@K:** relevant retrieved chunks in the first K positions divided by the total number of judged relevant chunks.
- **MRR:** reciprocal rank of the first relevant retrieved chunk.
- **nDCG@K:** discounted gain of relevant chunks, normalized by the ideal ranking for the judged relevant set.

Metrics are macro-averaged across queries and also reported separately for vector, hybrid and graph channels. Each query's relevance judgments must be independently reviewed; do not generate expected labels from the retriever being evaluated.

### Citation metrics

- **Citation precision:** fraction of answer citation labels that resolve to evidence labels supplied for that answer.
- **Citation coverage:** fraction of independently required evidence labels that the answer cites.

Citation validity is not the same as semantic entailment. These metrics do not prove that a cited passage supports the adjacent claim.

### Dataset schema

Each JSONL row contains a unique case ID, retrieval channel, relevant chunk IDs, ranked retrieved chunk IDs, required citation labels, answer citation labels and the labels actually valid for that answer. Keep chunk identifiers and labels synthetic or anonymized in committed fixtures.

### Important limitations

This harness evaluates recorded retrieval outputs. It does not execute Qdrant, BM25 or Neo4j, and the committed fixture is a functional test dataset rather than a production benchmark. Replace or supplement it with anonymized, independently judged queries from the real corpus before making retrieval-quality claims.

LLM-judged faithfulness, answer relevancy, context precision/recall and answer correctness are deliberately not approximated by string heuristics. A separate RAGAS evaluation runner should use a reviewed reference dataset, configured evaluator model/embeddings, bounded cost and explicit opt-in execution. Latency and token cost should be measured on live runs and reported separately.
