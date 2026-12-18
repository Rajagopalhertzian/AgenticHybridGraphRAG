# RAGAS model-judged evaluation

## Phase 12

This runner evaluates **recorded** question/answer/context/reference samples. It does not connect to the app, ingest documents, or call Qdrant/Neo4j retrieval automatically. First gather answers and retrieved contexts from an authorized, representative run, then review/anonymize them and save them in the JSONL schema below.

## Dataset schema

Every JSONL row must have:
- `id`: unique non-empty case ID
- `user_input`: question
- `response`: application answer
- `retrieved_contexts`: non-empty array of source excerpts returned to the answer generator
- `reference`: independently reviewed expected answer

The committed `backend/evaluation/golden_ragas.jsonl` is a tiny functional fixture, not a benchmark and not a claim of product quality. Replace or augment it with independently reviewed and anonymized samples. Do not commit credentials, user-private source text, or sensitive information.

## Explicitly opt-in run

Windows CMD (from repository root):

```cmd
set OPENAI_API_KEY=your-key
set RAGAS_EVALUATOR_MODEL=gpt-4o-mini
python scripts/evaluate_ragas.py --run
```

Or specify dataset/model/output:

```cmd
python scripts/evaluate_ragas.py --run --dataset backend\evaluation\your_reviewed_dataset.jsonl --model gpt-4o-mini --output artifacts\ragas-report.json
```

The `--run` flag is required because model and embedding calls incur external API cost. Evaluator credentials are read from environment only. Evaluator timeout is 45 seconds and retries are disabled. Each dataset row scores six metrics:
- **Faithfulness:** answer claims grounded in retrieved context.
- **Answer relevancy:** answer relevance to user input.
- **Context precision:** retrieved context relevance/ranking.
- **Context recall:** coverage of reference information by retrieved context.
- **Answer correctness:** response correctness against reference.
- **Noise sensitivity:** answer sensitivity to irrelevant context.

The report records mean score per metric and per-case score/reason. Metric scores are model judgments, not deterministic ground truth. Compare runs using the same dataset, evaluator model, and prompt/metric versions; separately track retrieval metrics, latency, and cost. CI only validates schema and imports; it does not make external API calls.
