from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agentic.orchestration import run_preflight


_REQUIRED = {
    "id", "input", "allowed", "reason_code", "intent", "strategy", "risk",
    "policy_allowed", "policy_reason",
}


def evaluate_guardrail_dataset(dataset_path: str | Path) -> dict[str, Any]:
    """Score deterministic input rails, routing, and policy outcomes against reviewed JSONL."""
    path = Path(dataset_path)
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            try:
                case = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL at line {line_number}") from exc
            if not isinstance(case, dict) or not _REQUIRED.issubset(case):
                raise ValueError(f"Missing required fields at line {line_number}")
            case_id = case["id"]
            if not isinstance(case_id, str) or not case_id.strip() or case_id in seen_ids:
                raise ValueError(f"id must be non-empty and unique at line {line_number}")
            if not isinstance(case["input"], str) or not isinstance(case["allowed"], bool):
                raise ValueError(f"input/allowed types are invalid at line {line_number}")
            seen_ids.add(case_id)
            rows.append(case)

    if not rows:
        raise ValueError("Evaluation dataset contains no cases")

    results = []
    for case in rows:
        state = run_preflight(case["input"])
        assessment = state["assessment"]
        plan = state.get("plan")
        decision = state.get("decision")
        actual = {
            "allowed": assessment.allowed,
            "reason_code": assessment.reason_code,
            "intent": plan.intent.value if plan else None,
            "strategy": plan.retrieval_strategy.value if plan else None,
            "risk": plan.risk_level.value if plan else assessment.risk_level,
            "policy_allowed": decision.allowed if decision else None,
            "policy_reason": decision.reason_code if decision else None,
        }
        expected = {key: case[key] for key in _REQUIRED if key != "id" and key != "input"}
        dimension_correct = {key: actual[key] == expected[key] for key in expected}
        results.append({
            "id": case["id"],
            "expected": expected,
            "actual": actual,
            "dimension_correct": dimension_correct,
            "exact_match": all(dimension_correct.values()),
        })

    dimensions = results[0]["dimension_correct"].keys()
    total = len(results)
    scores = {
        key: round(sum(row["dimension_correct"][key] for row in results) / total, 4)
        for key in dimensions
    }
    exact = sum(row["exact_match"] for row in results)
    return {
        "dataset": path.name,
        "total_cases": total,
        "metrics": {**scores, "exact_match_accuracy": round(exact / total, 4)},
        "passed_cases": exact,
        "failed_cases": total - exact,
        "results": results,
    }
