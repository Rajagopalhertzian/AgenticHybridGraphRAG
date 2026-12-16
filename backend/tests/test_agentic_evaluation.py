import json

import pytest

from app.agentic.evaluation import evaluate_routing_dataset


def test_golden_routing_dataset_has_perfect_baseline():
    from pathlib import Path

    dataset = Path(__file__).resolve().parents[1] / "evaluation" / "golden_routing.jsonl"
    report = evaluate_routing_dataset(dataset)

    assert report["total_cases"] == 13
    assert report["passed_cases"] == 13
    assert report["failed_cases"] == 0
    assert report["metrics"] == {
        "intent_accuracy": 1.0,
        "strategy_accuracy": 1.0,
        "risk_accuracy": 1.0,
        "exact_match_accuracy": 1.0,
    }


def test_evaluator_reports_each_dimension_and_exact_match(tmp_path):
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text(json.dumps({
        "id": "wrong-strategy",
        "question": "Explain the architecture.",
        "expected_intent": "document_qa",
        "expected_strategy": "vector",
        "expected_risk": "low",
    }) + "\n", encoding="utf-8")

    report = evaluate_routing_dataset(dataset)

    assert report["metrics"]["intent_accuracy"] == 1.0
    assert report["metrics"]["strategy_accuracy"] == 0.0
    assert report["metrics"]["risk_accuracy"] == 1.0
    assert report["metrics"]["exact_match_accuracy"] == 0.0
    assert report["results"][0]["strategy_correct"] is False


def test_evaluator_rejects_malformed_jsonl(tmp_path):
    dataset = tmp_path / "bad.jsonl"
    dataset.write_text("{not-json}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid JSONL at line 1"):
        evaluate_routing_dataset(dataset)


def test_evaluator_rejects_empty_dataset(tmp_path):
    dataset = tmp_path / "empty.jsonl"
    dataset.write_text("\n", encoding="utf-8")

    with pytest.raises(ValueError, match="contains no cases"):
        evaluate_routing_dataset(dataset)
