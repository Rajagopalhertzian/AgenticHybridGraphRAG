# Phase 13 — Live retrieval and answer evaluation capture

This opt-in utility runs reviewed question/reference cases against the running authenticated application and writes the returned answer plus its cited excerpts to a local RAGAS-compatible JSONL file. It uses the regular REST chat endpoint, so workspace membership and document ACL enforcement remain server-side.

## Input JSONL

Each line must be a JSON object with:
- `id`: unique case identifier
- `question`: evaluation question
- `reference`: independently reviewed expected answer
- optional `retrieval_mode`: `vector`, `graph`, or `hybrid` (default hybrid)
- optional `top_k`: integer 1–20 (default 6)
- optional `document_ids`: explicit document IDs to constrain the evaluation

Example (use anonymized references; don't commit sensitive corpora):
```json
{"id":"case-001","question":"What does the architecture use for vector retrieval?","reference":"The system uses Qdrant for dense vector retrieval.","retrieval_mode":"hybrid","top_k":6}
```

## Capture from Windows CMD

Start the application and authenticate in it or obtain a valid access token using the application's login flow. Keep token in an environment variable; never paste it into the dataset or command history.

```cmd
set AGENTIC_RAG_API_BASE=http://localhost:8001
set AGENTIC_RAG_WORKSPACE_ID=your-workspace-id
set AGENTIC_RAG_ACCESS_TOKEN=your-access-token
python scripts/capture_live_ragas.py --input backend\evaluation\live_questions.jsonl --capture --output backend\evaluation\captured_ragas.jsonl
```

The `--capture` switch explicitly enables live authenticated requests. The output includes generated answers and source excerpts from citations. Treat it as potentially confidential: review, anonymize, and keep local; do not commit it by default.

## Evaluate captured dataset

```cmd
set OPENAI_API_KEY=your-evaluator-key
python scripts/evaluate_ragas.py --run --dataset backend\evaluation\captured_ragas.jsonl --output artifacts\ragas-live-evaluation.json
```

This separates capture (application's own authorized retrieval/generation) from RAGAS judging (external evaluator model and embeddings). It does not claim to measure live latency or provider cost. Each capture case makes a chat call and may persist a conversation/audit record in the application.
