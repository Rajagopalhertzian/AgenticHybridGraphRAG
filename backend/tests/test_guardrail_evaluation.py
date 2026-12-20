import json
from pathlib import Path

import pytest

from app.agentic.guardrail_evaluation import evaluate_guardrail_dataset


def test_golden_guardrail_dataset_is_reproducible():
    dataset = Path(__file__).resolve().parents[1] / "evaluation" / "golden_guardrails.jsonl"
    report = evaluate_guardrail_dataset(dataset)
    assert report["total_cases"] == 12
    assert report["passed_cases"] == 12
    assert report["failed_cases"] == 0
    assert report["metrics"]["exact_match_accuracy"] == 1.0


def test_guardrail_evaluator_rejects_duplicate_ids(tmp_path):
    row = {
        "id": "duplicate", "input": "hello", "allowed": True, "reason_code": "accepted",
        "intent": "document_qa", "strategy": "hybrid", "risk": "low",
        "policy_allowed": True, "policy_reason": "policy_approved",
    }
    path = tmp_path / "cases.jsonl"
    path.write_text(json.dumps(row) + "\n" + json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unique"):
        evaluate_guardrail_dataset(path)


def test_guardrail_evaluator_rejects_empty_dataset(tmp_path):
    path = tmp_path / "empty.jsonl"
    path.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="no cases"):
        evaluate_guardrail_dataset(path)
