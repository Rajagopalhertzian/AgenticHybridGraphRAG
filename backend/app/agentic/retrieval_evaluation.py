from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any


def _unique(values: list[str], field: str, case_id: str) -> list[str]:
    if not isinstance(values, list) or any(not isinstance(value, str) or not value for value in values):
        raise ValueError(f"{field} must be a list of non-empty strings for case {case_id}")
    return list(dict.fromkeys(values))


def _ranking_metrics(relevant: set[str], retrieved: list[str], k: int) -> dict[str, float]:
    ranked = retrieved[:k]
    hits = [1 if item in relevant else 0 for item in ranked]
    relevant_hits = sum(hits)
    precision = relevant_hits / k if k else 0.0
    recall = relevant_hits / len(relevant) if relevant else 0.0

    reciprocal_rank = next(
        (1.0 / rank for rank, hit in enumerate(hits, start=1) if hit),
        0.0,
    )
    dcg = sum(hit / math.log2(rank + 1) for rank, hit in enumerate(hits, start=1))
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    ndcg = dcg / idcg if idcg else 0.0
    return {
        f"precision_at_{k}": round(precision, 4),
        f"recall_at_{k}": round(recall, 4),
        "mrr": round(reciprocal_rank, 4),
        f"ndcg_at_{k}": round(ndcg, 4),
    }


def evaluate_retrieval_dataset(dataset_path: str | Path, *, k: int = 5) -> dict[str, Any]:
    """Evaluate ranked retrieval results against human-reviewed relevance judgments."""
    if not isinstance(k, int) or isinstance(k, bool) or not 1 <= k <= 20:
        raise ValueError("k must be an integer between 1 and 20")

    path = Path(dataset_path)
    results: list[dict[str, Any]] = []
    channel_results: dict[str, list[dict[str, float]]] = defaultdict(list)
    aggregate: dict[str, list[float]] = defaultdict(list)
    seen_case_ids: set[str] = set()

    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            try:
                case = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL at line {line_number}") from exc

            required = {"id", "channel", "relevant_chunk_ids", "retrieved_chunk_ids",
                        "required_citation_labels", "answer_citation_labels",
                        "valid_citation_labels"}
            if not isinstance(case, dict) or not required.issubset(case):
                raise ValueError(f"Missing required fields at line {line_number}")
            unknown = set(case) - required
            if unknown:
                fields = ", ".join(sorted(unknown))
                raise ValueError(f"Unknown fields at line {line_number}: {fields}")

            raw_case_id = case["id"]
            if not isinstance(raw_case_id, str) or not raw_case_id.strip():
                raise ValueError(f"id must be a non-empty string at line {line_number}")
            case_id = raw_case_id.strip()
            if case_id in seen_case_ids:
                raise ValueError(f"id must be unique after normalization at line {line_number}")
            seen_case_ids.add(case_id)
            channel = case["channel"]
            if not isinstance(channel, str) or not channel:
                raise ValueError(f"channel must be a non-empty string for case {case_id}")

            relevant = set(_unique(case["relevant_chunk_ids"], "relevant_chunk_ids", case_id))
            retrieved = _unique(case["retrieved_chunk_ids"], "retrieved_chunk_ids", case_id)
            required_citations = set(_unique(
                case["required_citation_labels"], "required_citation_labels", case_id
            ))
            answer_citations = _unique(
                case["answer_citation_labels"], "answer_citation_labels", case_id
            )
            valid_citations = set(_unique(
                case["valid_citation_labels"], "valid_citation_labels", case_id
            ))

            ranking = _ranking_metrics(relevant, retrieved, k)
            valid_answer_citations = [label for label in answer_citations if label in valid_citations]
            citation_precision = (
                len(valid_answer_citations) / len(answer_citations) if answer_citations else 0.0
            )
            # A required citation only counts as covered when it is both
            # present in the answer and valid for this case's retrieved evidence.
            citation_coverage = (
                len(required_citations.intersection(valid_answer_citations)) / len(required_citations)
                if required_citations else 0.0
            )
            metrics = {
                **ranking,
                "citation_precision": round(citation_precision, 4),
                "citation_coverage": round(citation_coverage, 4),
            }
            for name, value in metrics.items():
                aggregate[name].append(value)
            channel_results[channel].append(metrics)
            results.append({
                "id": case_id,
                "channel": channel,
                "metrics": metrics,
                "invalid_citation_labels": [
                    label for label in answer_citations if label not in valid_citations
                ],
            })

    if not results:
        raise ValueError("Evaluation dataset contains no cases")

    def mean_metrics(items: list[dict[str, float]]) -> dict[str, float]:
        names = items[0].keys()
        return {
            name: round(sum(item[name] for item in items) / len(items), 4)
            for name in names
        }

    return {
        "dataset": path.name,
        "k": k,
        "total_cases": len(results),
        "metrics": {
            name: round(sum(values) / len(values), 4)
            for name, values in aggregate.items()
        },
        "by_channel": {
            channel: {"cases": len(items), "metrics": mean_metrics(items)}
            for channel, items in sorted(channel_results.items())
        },
        "results": results,
    }
