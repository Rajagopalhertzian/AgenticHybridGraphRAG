from __future__ import annotations

import math
from typing import Any


def build_quality_gate(
    routing_report: dict[str, Any],
    guardrail_report: dict[str, Any],
    *,
    min_exact_match_accuracy: float = 0.95,
) -> dict[str, Any]:
    """Combine deterministic routing and guardrail evaluations into a CI gate."""
    if not 0.0 <= min_exact_match_accuracy <= 1.0:
        raise ValueError("min_exact_match_accuracy must be between 0 and 1")

    evaluations = {
        "routing": routing_report,
        "guardrails": guardrail_report,
    }
    gates: dict[str, dict[str, Any]] = {}
    for name, report in evaluations.items():
        metrics = report.get("metrics", {})
        score = metrics.get("exact_match_accuracy")
        if not isinstance(score, (int, float)) or isinstance(score, bool):
            raise ValueError(f"{name} report is missing numeric exact_match_accuracy")
        if not math.isfinite(score) or not 0.0 <= score <= 1.0:
            raise ValueError("exact_match_accuracy must be between 0 and 1")
        total = report.get("total_cases")
        if not isinstance(total, int) or total <= 0:
            raise ValueError(f"{name} report must contain a positive total_cases")
        gates[name] = {
            "score": round(float(score), 4),
            "minimum": min_exact_match_accuracy,
            "passed": score >= min_exact_match_accuracy,
            "total_cases": total,
            "failed_cases": report.get("failed_cases"),
        }

    return {
        "status": "passed" if all(item["passed"] for item in gates.values()) else "failed",
        "threshold": min_exact_match_accuracy,
        "gates": gates,
        "metrics": {
            "routing": routing_report["metrics"],
            "guardrails": guardrail_report["metrics"],
        },
    }
