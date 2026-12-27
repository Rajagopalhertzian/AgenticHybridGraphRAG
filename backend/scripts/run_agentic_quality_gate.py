from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.agentic.evaluation import evaluate_routing_dataset
from app.agentic.guardrail_evaluation import evaluate_guardrail_dataset
from app.agentic.quality_gate import build_quality_gate


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Run deterministic routing and guardrail golden datasets as one CI quality gate."
    )
    parser.add_argument(
        "--routing-dataset",
        type=Path,
        default=root / "evaluation" / "golden_routing.jsonl",
    )
    parser.add_argument(
        "--guardrail-dataset",
        type=Path,
        default=root / "evaluation" / "golden_guardrails.jsonl",
    )
    parser.add_argument("--min-exact-match", type=float, default=0.95)
    parser.add_argument("--output", type=Path, help="Optional path to write the JSON report.")
    args = parser.parse_args()

    routing = evaluate_routing_dataset(args.routing_dataset)
    guardrails = evaluate_guardrail_dataset(args.guardrail_dataset)
    report = build_quality_gate(
        routing,
        guardrails,
        min_exact_match_accuracy=args.min_exact_match,
    )
    serialized = json.dumps(report, indent=2, sort_keys=True)
    print(serialized)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized + "\n", encoding="utf-8")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
