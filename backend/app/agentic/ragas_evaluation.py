from __future__ import annotations

import asyncio
import json
import os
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
            unknown_fields = set(row) - _REQUIRED_FIELDS
            if unknown_fields:
                fields = ", ".join(sorted(unknown_fields))
                raise ValueError(f"Unknown fields at line {line_number}: {fields}")
            case_id = row["id"]
            if not isinstance(case_id, str) or not case_id.strip():
                raise ValueError(f"id must be non-empty and unique at line {line_number}")
            case_id = case_id.strip()
            if case_id in seen_ids:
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
            rows.append({field: (case_id if field == "id" else row[field]) for field in _REQUIRED_FIELDS})
    if not rows:
        raise ValueError("Evaluation dataset contains no cases")
    return rows


async def _ascore_with_retry(metric: Any, metric_inputs: dict[str, Any], *, metric_name: str) -> Any:
    """Retry transient provider rate limits, connection failures, and timeouts."""
    max_attempts = 3
    base_delay_seconds = 5.0

    def is_transient(exc: BaseException) -> bool:
        seen: set[int] = set()
        pending: list[BaseException] = [exc]
        while pending:
            current = pending.pop()
            if id(current) in seen:
                continue
            seen.add(id(current))
            name = type(current).__name__.lower()
            message = str(current).lower()
            if (
                "ratelimit" in name
                or "rate limit" in message
                or "error code: 429" in message
                or "apiconnectionerror" in name
                or "connecterror" in name
                or "connection error" in message
                or "connection reset" in message
                or "timed out" in message
            ):
                return True
            for nested in (getattr(current, "__cause__", None), getattr(current, "__context__", None)):
                if isinstance(nested, BaseException):
                    pending.append(nested)
            last_exception = getattr(current, "last_exception", None)
            if isinstance(last_exception, BaseException):
                pending.append(last_exception)
        return False

    for attempt in range(1, max_attempts + 1):
        try:
            return await metric.ascore(**metric_inputs)
        except Exception as exc:
            if attempt == max_attempts or not is_transient(exc):
                raise
            delay = base_delay_seconds * (2 ** (attempt - 1))
            print(
                f"RAGAS metric '{metric_name}' hit a transient API/network error; "
                f"retrying in {delay:.0f}s (attempt {attempt}/{max_attempts - 1}).",
                flush=True,
            )
            await asyncio.sleep(delay)
    raise RuntimeError(f"Retry loop ended unexpectedly for metric '{metric_name}'")


async def evaluate_ragas_dataset(
    rows: list[dict[str, Any]], *, model: str, api_key: str, provider: str = "groq"
) -> dict[str, Any]:
    """Run RAGAS collection metrics with a configurable OpenAI-compatible judge."""
    if not model.strip() or not api_key.strip():
        raise ValueError("Evaluator model and API key are required")

    from fastembed import TextEmbedding
    from ragas.embeddings.base import BaseRagasEmbedding
    from openai import AsyncOpenAI
    from ragas.llms import llm_factory
    from ragas.metrics.collections import (
        AnswerCorrectness, AnswerRelevancy, ContextPrecision, ContextRecall,
        Faithfulness, NoiseSensitivity,
    )

    class FastEmbedRagasEmbedding(BaseRagasEmbedding):
        """RAGAS-native adapter backed by the project's FastEmbed dependency."""

        def __init__(self, model_name: str = "BAAI/bge-small-en-v1.5") -> None:
            super().__init__()
            self.model_name = model_name
            self.model = TextEmbedding(model_name=model_name)

        def embed_text(self, text: str, **kwargs: Any) -> list[float]:
            return next(self.model.embed([text])).tolist()

        def embed_texts(self, texts: list[str], **kwargs: Any) -> list[list[float]]:
            return [embedding.tolist() for embedding in self.model.embed(texts)]

        async def aembed_text(self, text: str, **kwargs: Any) -> list[float]:
            return await asyncio.to_thread(self.embed_text, text)

        async def aembed_texts(self, texts: list[str], **kwargs: Any) -> list[list[float]]:
            return await asyncio.to_thread(self.embed_texts, texts)

    # Both providers expose OpenAI-compatible endpoints. RAGAS 0.4.4's
    # Instructor adapter expects an AsyncOpenAI client instance.
    if provider not in {"groq", "nvidia"}:
        raise ValueError("provider must be 'groq' or 'nvidia'")
    base_url = (
        "https://integrate.api.nvidia.com/v1"
        if provider == "nvidia"
        else "https://api.groq.com/openai/v1"
    )
    client = AsyncOpenAI(
        api_key=api_key,
        base_url=base_url,
        # Nemotron can take longer to produce RAGAS structured metric outputs.
        # Override with RAGAS_API_TIMEOUT_SECONDS when needed.
        timeout=float(os.getenv("RAGAS_API_TIMEOUT_SECONDS", "180")),
        max_retries=0,
    )
    # Nemotron 3.5 is a reasoning model: reasoning and visible JSON share
    # max_tokens. Keep reasoning bounded so structured metric output has room.
    # NVIDIA NIM supports max_tokens up to 32768 for this model.
    judge_kwargs: dict[str, Any] = {
        "temperature": 0.0,
        "max_tokens": int(os.getenv("RAGAS_MAX_TOKENS", "16384")),
    }
    if provider == "nvidia":
        judge_kwargs["extra_body"] = {
            "reasoning_budget": int(os.getenv("RAGAS_REASONING_BUDGET", "4096")),
        }
    judge = llm_factory(
        model,
        provider="openai",
        client=client,
        **judge_kwargs,
    )
    embeddings = FastEmbedRagasEmbedding()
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
    try:
        for row in rows:
            case_scores = {}
            # RAGAS collections metrics have distinct ascore() signatures.
            # Only pass the fields each metric consumes; Faithfulness and
            # AnswerRelevancy, in particular, do not accept a reference answer.
            metric_inputs = {
                "faithfulness": {
                    "user_input": row["user_input"],
                    "response": row["response"],
                    "retrieved_contexts": row["retrieved_contexts"],
                },
                "answer_relevancy": {
                    "user_input": row["user_input"],
                    "response": row["response"],
                },
                "context_precision": {
                    "user_input": row["user_input"],
                    "retrieved_contexts": row["retrieved_contexts"],
                    "reference": row["reference"],
                },
                "context_recall": {
                    "user_input": row["user_input"],
                    "retrieved_contexts": row["retrieved_contexts"],
                    "reference": row["reference"],
                },
                "answer_correctness": {
                    "user_input": row["user_input"],
                    "response": row["response"],
                    "reference": row["reference"],
                },
                "noise_sensitivity": {
                    "user_input": row["user_input"],
                    "response": row["response"],
                    "retrieved_contexts": row["retrieved_contexts"],
                    "reference": row["reference"],
                },
            }
            for name, metric in metrics.items():
                result = await _ascore_with_retry(metric, metric_inputs[name], metric_name=name)
                value = float(result.value)
                case_scores[name] = {"score": value, "reason": result.reason}
                score_values[name].append(value)
            scored_rows.append({"id": row["id"], "scores": case_scores})
    finally:
        await client.close()

    summary = {
        name: round(sum(values) / len(values), 4)
        for name, values in score_values.items()
    }
    return {
        "dataset_cases": len(rows),
        "evaluator_provider": provider,
        "evaluator_model": model,
        "embedding_model": embeddings.model_name,
        "metrics": summary,
        "results": scored_rows,
    }
