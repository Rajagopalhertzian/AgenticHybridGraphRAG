from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from app.agentic.ragas_evaluation import evaluate_ragas_dataset, load_ragas_dataset  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run opt-in model-judged RAGAS evaluation using Groq and local FastEmbed."
    )
    parser.add_argument("--dataset", type=Path, default=BACKEND / "evaluation" / "golden_ragas.jsonl")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "ragas-evaluation.json")
    parser.add_argument(
        "--model",
        default=os.getenv("RAGAS_EVALUATOR_MODEL", "openai/gpt-oss-120b"),
        help="Groq evaluator model ID (default: openai/gpt-oss-120b).",
    )
    parser.add_argument("--run", action="store_true", help="Explicitly enable external evaluator API calls.")
    args = parser.parse_args()

    if not args.run:
        parser.error("RAGAS uses an external Groq evaluator API. Pass --run to explicitly enable evaluation.")
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        parser.error("GROQ_API_KEY is required; do not put credentials in dataset files or source control.")

    rows = load_ragas_dataset(args.dataset)
    report = asyncio.run(evaluate_ragas_dataset(rows, model=args.model, api_key=api_key))
    report["dataset"] = args.dataset.name
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "dataset": report["dataset"],
        "dataset_cases": report["dataset_cases"],
        "evaluator_provider": report["evaluator_provider"],
        "evaluator_model": report["evaluator_model"],
        "embedding_model": report["embedding_model"],
        "metrics": report["metrics"],
        "report": str(args.output),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
