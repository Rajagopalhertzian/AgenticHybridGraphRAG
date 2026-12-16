from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from app.agentic.retrieval_evaluation import evaluate_retrieval_dataset  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate ranked retrieval and citation behavior against reviewed judgments."
    )
    parser.add_argument("--dataset", type=Path,
                        default=BACKEND / "evaluation" / "golden_retrieval.jsonl")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--output", type=Path,
                        default=ROOT / "artifacts" / "retrieval-evaluation.json")
    args = parser.parse_args()

    report = evaluate_retrieval_dataset(args.dataset, k=args.k)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "dataset": report["dataset"],
        "k": report["k"],
        "total_cases": report["total_cases"],
        "metrics": report["metrics"],
        "by_channel": report["by_channel"],
        "report": str(args.output),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
