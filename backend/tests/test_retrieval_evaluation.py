import json
from pathlib import Path

import pytest

from app.agentic.retrieval_evaluation import evaluate_retrieval_dataset


def test_golden_retrieval_dataset_metrics_are_reproducible():
    dataset = Path(__file__).resolve().parents[1] / "evaluation" / "golden_retrieval.jsonl"
    report = evaluate_retrieval_dataset(dataset, k=5)

    assert report["total_cases"] == 8
    assert set(report["by_channel"]) == {"graph", "hybrid", "vector"}
    assert report["metrics"]["recall_at_5"] > 0
    assert report["metrics"]["ndcg_at_5"] > 0
    assert report["metrics"]["citation_precision"] < 1
    assert report["metrics"]["citation_coverage"] < 1
    assert report["results"][1]["invalid_citation_labels"] == ["S9"]


def test_ranking_metrics_reward_relevant_chunks_at_top():
    dataset = Path(__file__).resolve().parents[1] / "evaluation" / "golden_retrieval.jsonl"
    report = evaluate_retrieval_dataset(dataset, k=3)
    by_id = {item["id"]: item for item in report["results"]}

    assert by_id["vector-001"]["metrics"]["mrr"] == 1.0
    assert by_id["vector-001"]["metrics"]["recall_at_3"] == 1.0
    assert by_id["vector-002"]["metrics"]["mrr"] == 0.0


def test_retrieval_evaluator_validates_k(tmp_path):
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="k must be"):
        evaluate_retrieval_dataset(dataset, k=0)


def test_retrieval_evaluator_rejects_malformed_dataset(tmp_path):
    dataset = tmp_path / "bad.jsonl"
    dataset.write_text(json.dumps({"id": "missing-fields"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Missing required fields"):
        evaluate_retrieval_dataset(dataset)


def test_retrieval_evaluator_rejects_empty_dataset(tmp_path):
    dataset = tmp_path / "empty.jsonl"
    dataset.write_text("\n", encoding="utf-8")
    with pytest.raises(ValueError, match="contains no cases"):
        evaluate_retrieval_dataset(dataset)



def test_retrieval_evaluator_rejects_unknown_fields(tmp_path):
    dataset = tmp_path / "unknown.jsonl"
    case = {
        "id": "case-1",
        "channel": "hybrid",
        "relevant_chunk_ids": ["c1"],
        "retrieved_chunk_ids": ["c1"],
        "required_citation_labels": ["S1"],
        "answer_citation_labels": ["S1"],
        "valid_citation_labels": ["S1"],
        "retrieved_chunk_id": ["typo"],
    }
    dataset.write_text(json.dumps(case) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown fields.*retrieved_chunk_id"):
        evaluate_retrieval_dataset(dataset)


def test_retrieval_evaluator_lists_unknown_fields_deterministically(tmp_path):
    dataset = tmp_path / "unknown.jsonl"
    case = {
        "id": "case-1",
        "channel": "hybrid",
        "relevant_chunk_ids": ["c1"],
        "retrieved_chunk_ids": ["c1"],
        "required_citation_labels": ["S1"],
        "answer_citation_labels": ["S1"],
        "valid_citation_labels": ["S1"],
        "z_field": 1,
        "a_field": 2,
    }
    dataset.write_text(json.dumps(case) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="a_field, z_field"):
        evaluate_retrieval_dataset(dataset)


def _minimal_retrieval_case(case_id):
    return {"id": case_id, "channel": "vector", "relevant_chunk_ids": ["chunk-1"], "retrieved_chunk_ids": ["chunk-1"], "required_citation_labels": ["S1"], "answer_citation_labels": ["S1"], "valid_citation_labels": ["S1"]}


@pytest.mark.parametrize("case_id", ["", "   ", 42, None])
def test_retrieval_evaluator_rejects_invalid_case_ids(tmp_path, case_id):
    dataset = tmp_path / "invalid_ids.jsonl"
    dataset.write_text(json.dumps(_minimal_retrieval_case(case_id)) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="id must be a non-empty string"):
        evaluate_retrieval_dataset(dataset)


def test_retrieval_evaluator_rejects_duplicate_normalized_case_ids(tmp_path):
    dataset = tmp_path / "duplicate_ids.jsonl"
    rows = [_minimal_retrieval_case("case-1"), _minimal_retrieval_case(" case-1 ")]
    dataset.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unique after normalization"):
        evaluate_retrieval_dataset(dataset)


def test_retrieval_evaluator_normalizes_case_id_whitespace(tmp_path):
    dataset = tmp_path / "normalized_id.jsonl"
    dataset.write_text(json.dumps(_minimal_retrieval_case(" case-1 ")) + "\n", encoding="utf-8")
    report = evaluate_retrieval_dataset(dataset)
    assert report["results"][0]["id"] == "case-1"


def test_retrieval_evaluator_does_not_count_invalid_required_citation_as_covered(tmp_path):
    dataset = tmp_path / "invalid-required-citation.jsonl"
    case = {
        "id": "invalid-required",
        "channel": "vector",
        "relevant_chunk_ids": ["c1"],
        "retrieved_chunk_ids": ["c1"],
        "required_citation_labels": ["S1"],
        "answer_citation_labels": ["S1"],
        "valid_citation_labels": [],
    }
    dataset.write_text(json.dumps(case) + "\\n", encoding="utf-8")

    report = evaluate_retrieval_dataset(dataset)

    assert report["metrics"]["citation_precision"] == 0.0
    assert report["metrics"]["citation_coverage"] == 0.0
    assert report["results"][0]["invalid_citation_labels"] == ["S1"]
