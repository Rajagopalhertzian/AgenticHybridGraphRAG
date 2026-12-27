from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from app.agentic.evaluation import evaluate_routing_dataset  # noqa: E402
from app.agentic.guardrail_evaluation import evaluate_guardrail_dataset  # noqa: E402
from app.agentic.regression import compare_metric_reports  # noqa: E402
from app.agentic.retrieval_evaluation import evaluate_retrieval_dataset  # noqa: E402


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run deterministic AgenticHybridGraphRAG quality checks.")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "quality-suite.json")
    parser.add_argument("--baseline", type=Path, help="Optional previous quality-suite JSON report.")
    parser.add_argument("--write-baseline", action="store_true", help="Save this deterministic report as baseline.")
    parser.add_argument("--allowed-drop", type=float, default=0.02, help="Permitted metric drop (default 0.02).")
    args = parser.parse_args()

    routing_path = BACKEND / "evaluation" / "golden_routing.jsonl"
    retrieval_path = BACKEND / "evaluation" / "golden_retrieval.jsonl"
    guardrail_path = BACKEND / "evaluation" / "golden_guardrails.jsonl"
    report = {
        "suite": "agentic-hybrid-graphrag-deterministic-quality",
        "routing": evaluate_routing_dataset(routing_path),
        "retrieval": evaluate_retrieval_dataset(retrieval_path, k=5),
        "guardrails": evaluate_guardrail_dataset(guardrail_path),
    }
    _write_json(args.output, report)
    print(json.dumps({
        "output": str(args.output),
        "routing": report["routing"]["metrics"],
        "retrieval": report["retrieval"]["metrics"],
        "guardrails": report["guardrails"]["metrics"],
    }, indent=2))

    if args.write_baseline:
        baseline_path = args.baseline or ROOT / "backend" / "evaluation" / "quality_baseline.json"
        _write_json(baseline_path, report)
        print(f"Baseline written: {baseline_path}")

    if args.baseline:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        comparison = {
            "routing": compare_metric_reports(baseline["routing"], report["routing"], allowed_drop=args.allowed_drop),
            "retrieval": compare_metric_reports(baseline["retrieval"], report["retrieval"], allowed_drop=args.allowed_drop),
            "guardrails": compare_metric_reports(baseline["guardrails"], report["guardrails"], allowed_drop=args.allowed_drop),
        }
        _write_json(args.output.with_name("quality-regression.json"), comparison)
        if any(not item["passed"] for item in comparison.values()):
            print("Quality regression detected; inspect artifacts/quality-regression.json.", file=sys.stderr)
            return 2
        print("Quality regression gate passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
