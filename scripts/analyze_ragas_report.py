from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def analyze_report(report: dict[str, Any], *, threshold: float = 0.70) -> dict[str, Any]:
    """Extract per-case weak metric scores and their judge-provided explanations."""
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("threshold must be between 0 and 1")
    results = report.get("results")
    if not isinstance(results, list) or not results:
        raise ValueError("RAGAS report must contain a non-empty results list")

    weak_by_metric: dict[str, list[dict[str, Any]]] = {}
    case_count = 0
    for row in results:
        if not isinstance(row, dict) or not isinstance(row.get("scores"), dict):
            raise ValueError("Each result must contain a scores object")
        case_count += 1
        for metric, payload in row["scores"].items():
            if not isinstance(payload, dict) or not isinstance(payload.get("score"), (int, float)):
                continue
            score = float(payload["score"])
            if score < threshold:
                weak_by_metric.setdefault(metric, []).append({
                    "id": row.get("id"),
                    "score": round(score, 4),
                    "reason": payload.get("reason"),
                })

    for items in weak_by_metric.values():
        items.sort(key=lambda item: item["score"])
    return {
        "dataset": report.get("dataset"),
        "dataset_cases": case_count,
        "threshold": threshold,
        "weak_case_count": sum(len(items) for items in weak_by_metric.values()),
        "weak_cases_by_metric": dict(sorted(weak_by_metric.items())),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze weak per-case RAGAS metrics and judge explanations.")
    parser.add_argument("--report", type=Path, default=Path("artifacts/ragas-evaluation.json"))
    parser.add_argument("--threshold", type=float, default=0.70)
    parser.add_argument("--output", type=Path, default=Path("artifacts/ragas-analysis.json"))
    args = parser.parse_args()

    report = json.loads(args.report.read_text(encoding="utf-8"))
    analysis = analyze_report(report, threshold=args.threshold)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(analysis, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(analysis, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
