from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agentic.input_policy import assess_user_input
from app.agentic.planner import build_query_plan


def evaluate_routing_dataset(dataset_path: str | Path) -> dict[str, Any]:
    """Evaluate deterministic preflight routing against a JSONL golden dataset."""
    path = Path(dataset_path)
    cases: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            try:
                case = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL at line {line_number}") from exc
            required = {"id", "question", "expected_intent", "expected_strategy", "expected_risk"}
            if not isinstance(case, dict) or not required.issubset(case):
                raise ValueError(f"Missing required fields at line {line_number}")
            assessment = assess_user_input(case["question"])
            if not assessment.allowed:
                actual = {"intent": "rejected_input", "strategy": "none", "risk": "high"}
            else:
                plan = build_query_plan(
                    assessment.normalized_text,
                    requested_mode=case.get("requested_mode", "hybrid"),
                    suspicious_instruction=assessment.suspicious_instruction,
                )
                actual = {
                    "intent": plan.intent.value,
                    "strategy": plan.retrieval_strategy.value,
                    "risk": plan.risk_level.value,
                }
            expected = {
                "intent": case["expected_intent"],
                "strategy": case["expected_strategy"],
                "risk": case["expected_risk"],
            }
            cases.append({
                "id": str(case["id"]),
                "expected": expected,
                "actual": actual,
                "intent_correct": actual["intent"] == expected["intent"],
                "strategy_correct": actual["strategy"] == expected["strategy"],
                "risk_correct": actual["risk"] == expected["risk"],
                "exact_match": actual == expected,
            })

    if not cases:
        raise ValueError("Evaluation dataset contains no cases")

    total = len(cases)
    intent_correct = sum(item["intent_correct"] for item in cases)
    strategy_correct = sum(item["strategy_correct"] for item in cases)
    risk_correct = sum(item["risk_correct"] for item in cases)
    exact_correct = sum(item["exact_match"] for item in cases)
    return {
        "dataset": path.name,
        "total_cases": total,
        "metrics": {
            "intent_accuracy": round(intent_correct / total, 4),
            "strategy_accuracy": round(strategy_correct / total, 4),
            "risk_accuracy": round(risk_correct / total, 4),
            "exact_match_accuracy": round(exact_correct / total, 4),
        },
        "passed_cases": exact_correct,
        "failed_cases": total - exact_correct,
        "results": cases,
    }
