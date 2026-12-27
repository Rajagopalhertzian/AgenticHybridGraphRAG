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
    if (
        not isinstance(min_exact_match_accuracy, (int, float))
        or isinstance(min_exact_match_accuracy, bool)
        or not math.isfinite(min_exact_match_accuracy)
        or not 0.0 <= min_exact_match_accuracy <= 1.0
    ):
        raise ValueError("min_exact_match_accuracy must be between 0 and 1")

    evaluations = {
        "routing": routing_report,
        "guardrails": guardrail_report,
    }
    gates: dict[str, dict[str, Any]] = {}
    for name, report in evaluations.items():
        metrics = report.get("metrics", {})
        score = metrics.get("exact_match_accuracy")
        if (
            not isinstance(score, (int, float))
            or isinstance(score, bool)
            or not math.isfinite(score)
        ):
            raise ValueError(f"{name} report is missing numeric exact_match_accuracy")
        total = report.get("total_cases")
        if not isinstance(total, int) or isinstance(total, bool) or total <= 0:
            raise ValueError(f"{name} report must contain a positive total_cases")
        failed = report.get("failed_cases")
        if not isinstance(failed, int) or isinstance(failed, bool) or failed < 0:
            raise ValueError(f"{name} report must contain a non-negative failed_cases")
        gates[name] = {
            "score": round(float(score), 4),
            "minimum": min_exact_match_accuracy,
            "passed": score >= min_exact_match_accuracy and failed == 0,
            "total_cases": total,
            "failed_cases": failed,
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
