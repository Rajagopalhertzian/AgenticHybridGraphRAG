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
        description="Run opt-in model-judged RAGAS evaluation using Groq or NVIDIA NIM and local FastEmbed."
    )
    parser.add_argument("--dataset", type=Path, default=BACKEND / "evaluation" / "golden_ragas.jsonl")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "ragas-evaluation.json")
    parser.add_argument(
        "--model",
        default=os.getenv("RAGAS_EVALUATOR_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"),
        help="Evaluator model ID (default: nvidia/nemotron-3.5-lightning-30b-a3b).",
    )
    parser.add_argument(
        "--provider",
        choices=("nvidia", "groq"),
        default=os.getenv("RAGAS_EVALUATOR_PROVIDER", "nvidia"),
        help="Evaluator API provider (default: nvidia).",
    )
    parser.add_argument("--run", action="store_true", help="Explicitly enable external evaluator API calls.")
    args = parser.parse_args()

    if not args.run:
        parser.error("RAGAS uses an external evaluator API. Pass --run to explicitly enable evaluation.")
    key_env = "NVIDIA_API_KEY" if args.provider == "nvidia" else "GROQ_API_KEY"
    api_key = os.getenv(key_env)
    if not api_key:
        parser.error(f"{key_env} is required; do not put credentials in dataset files or source control.")

    rows = load_ragas_dataset(args.dataset)
    report = asyncio.run(
        evaluate_ragas_dataset(rows, model=args.model, api_key=api_key, provider=args.provider)
    )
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
