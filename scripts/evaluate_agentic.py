from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from app.agentic.evaluation import evaluate_routing_dataset  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate AgenticHybridGraphRAG query routing against a golden JSONL dataset."
    )
    parser.add_argument("--dataset", type=Path,
                        default=BACKEND / "evaluation" / "golden_routing.jsonl")
    parser.add_argument("--output", type=Path,
                        default=ROOT / "artifacts" / "agentic-routing-evaluation.json")
    args = parser.parse_args()

    report = evaluate_routing_dataset(args.dataset)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "dataset": report["dataset"],
        "total_cases": report["total_cases"],
        "metrics": report["metrics"],
        "passed_cases": report["passed_cases"],
        "failed_cases": report["failed_cases"],
        "report": str(args.output),
    }, indent=2))
    return 0 if report["failed_cases"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
