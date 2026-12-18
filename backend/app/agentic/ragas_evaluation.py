from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_REQUIRED_FIELDS = {"id", "user_input", "response", "retrieved_contexts", "reference"}


def load_ragas_dataset(path: str | Path) -> list[dict[str, Any]]:
    """Load a reviewed RAGAS dataset and validate its single-turn schema."""
    dataset_path = Path(path)
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    with dataset_path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL at line {line_number}") from exc
            if not isinstance(row, dict) or not _REQUIRED_FIELDS.issubset(row):
                raise ValueError(f"Missing required fields at line {line_number}")
            case_id = row["id"]
            if not isinstance(case_id, str) or not case_id.strip() or case_id in seen_ids:
                raise ValueError(f"id must be non-empty and unique at line {line_number}")
            for field in ("user_input", "response", "reference"):
                if not isinstance(row[field], str) or not row[field].strip():
                    raise ValueError(f"{field} must be a non-empty string for case {case_id}")
            contexts = row["retrieved_contexts"]
            if not isinstance(contexts, list) or any(
                not isinstance(context, str) or not context.strip() for context in contexts
            ):
                raise ValueError(f"retrieved_contexts must be a list of non-empty strings for case {case_id}")
            if not contexts:
                raise ValueError(f"retrieved_contexts must not be empty for case {case_id}")
            seen_ids.add(case_id)
            rows.append({field: row[field] for field in _REQUIRED_FIELDS})
    if not rows:
        raise ValueError("Evaluation dataset contains no cases")
    return rows


async def evaluate_ragas_dataset(
    rows: list[dict[str, Any]], *, model: str, api_key: str
) -> dict[str, Any]:
    """Run opt-in RAGAS collections metrics with OpenAI judge and embeddings."""
    if not model.strip() or not api_key.strip():
        raise ValueError("Evaluator model and API key are required")

    from openai import AsyncOpenAI
    from ragas.embeddings.base import embedding_factory
    from ragas.llms import llm_factory
    from ragas.metrics.collections import (
        AnswerCorrectness, AnswerRelevancy, ContextPrecision, ContextRecall,
        Faithfulness, NoiseSensitivity,
    )

    client = AsyncOpenAI(api_key=api_key, timeout=45.0, max_retries=0)
    judge = llm_factory(model, client=client, temperature=0.0)
    embeddings = embedding_factory(
        provider="openai", model="text-embedding-3-small", client=client
    )
    metrics = {
        "faithfulness": Faithfulness(llm=judge),
        "answer_relevancy": AnswerRelevancy(llm=judge, embeddings=embeddings),
        "context_precision": ContextPrecision(llm=judge),
        "context_recall": ContextRecall(llm=judge),
        "answer_correctness": AnswerCorrectness(llm=judge, embeddings=embeddings),
        "noise_sensitivity": NoiseSensitivity(llm=judge),
    }

    scored_rows = []
    score_values: dict[str, list[float]] = {name: [] for name in metrics}
    for row in rows:
        case_scores = {}
        metric_input = {key: row[key] for key in ("user_input", "response", "retrieved_contexts", "reference")}
        for name, metric in metrics.items():
            result = await metric.ascore(**metric_input)
            value = float(result.value)
            case_scores[name] = {"score": value, "reason": result.reason}
            score_values[name].append(value)
        scored_rows.append({"id": row["id"], "scores": case_scores})

    summary = {
        name: round(sum(values) / len(values), 4)
        for name, values in score_values.items()
    }
    await client.close()
    return {
        "dataset_cases": len(rows),
        "evaluator_model": model,
        "embedding_model": "text-embedding-3-small",
        "metrics": summary,
        "results": scored_rows,
    }
