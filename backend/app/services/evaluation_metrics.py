"""Pure metric helpers with deterministic handling of duplicate retrieval IDs."""
import math


def _validated_ids(values: list[str], name: str) -> list[str]:
    if not isinstance(values, list) or any(
        not isinstance(value, str) or not value.strip() for value in values
    ):
        raise ValueError(f"{name} must be a list of non-empty strings")
    # A chunk can only contribute one relevance hit. Keep its first rank.
    return list(dict.fromkeys(value.strip() for value in values))


def retrieval_metrics(retrieved_ids: list[str], relevant_ids: list[str], k: int = 10) -> dict:
    if not isinstance(k, int) or isinstance(k, bool) or k < 1:
        raise ValueError("k must be >= 1 (integer required)")

    ranked = _validated_ids(retrieved_ids, "retrieved_ids")[:k]
    relevant = set(_validated_ids(relevant_ids, "relevant_ids"))
    hits = [1 if item in relevant else 0 for item in ranked]
    precision = sum(hits) / k
    recall = sum(hits) / len(relevant) if relevant else None
    mrr = next((1 / rank for rank, hit in enumerate(hits, 1) if hit), 0.0)
    dcg = sum(hit / math.log2(rank + 1) for rank, hit in enumerate(hits, 1))
    ideal_hits = min(len(relevant), k)
    idcg = sum(1 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return {
        "precision_at_k": precision,
        "recall_at_k": recall,
        "mrr_at_k": mrr,
        "ndcg_at_k": dcg / idcg if idcg else None,
    }
