from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from app.agentic.live_evaluation_capture import build_ragas_record  # noqa: E402


def read_cases(path: Path) -> list[dict]:
    cases = []
    seen = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSONL at line {line_number}") from exc
        if not isinstance(row, dict):
            raise ValueError(f"Expected JSON object at line {line_number}")
        case_id = row.get("id")
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError(f"id must be non-empty and unique at line {line_number}")
        case_id = case_id.strip()
        if case_id in seen:
            raise ValueError(f"id must be non-empty and unique at line {line_number}")
        row["id"] = case_id
        if not isinstance(row.get("question"), str) or not row["question"].strip():
            raise ValueError(f"question must be non-empty at line {line_number}")
        if not isinstance(row.get("reference"), str) or not row["reference"].strip():
            raise ValueError(f"reference must be independently reviewed at line {line_number}")
        mode = row.get("retrieval_mode", "hybrid")
        if mode not in {"vector", "graph", "hybrid"}:
            raise ValueError(f"retrieval_mode invalid at line {line_number}")
        top_k = row.get("top_k", 6)
        if not isinstance(top_k, int) or isinstance(top_k, bool) or not 1 <= top_k <= 20:
            raise ValueError(f"top_k must be 1..20 at line {line_number}")
        document_ids = row.get("document_ids")
        if document_ids is not None:
            if (
                not isinstance(document_ids, list)
                or not document_ids
                or any(not isinstance(value, str) or not value.strip() for value in document_ids)
                or len(set(document_ids)) != len(document_ids)
            ):
                raise ValueError(f"document_ids must be unique non-empty strings at line {line_number}")
            row["document_ids"] = [value.strip() for value in document_ids]
            if len(set(row["document_ids"])) != len(row["document_ids"]):
                raise ValueError(f"document_ids must be unique non-empty strings at line {line_number}")
        seen.add(case_id)
        cases.append(row)
    if not cases:
        raise ValueError("Input dataset contains no cases")
    return cases


def call_chat(api_base: str, workspace_id: str, token: str, case: dict) -> dict:
    payload = {
        "question": case["question"],
        "retrieval_mode": case.get("retrieval_mode", "hybrid"),
        "top_k": case.get("top_k", 6),
    }
    if case.get("document_ids") is not None:
        payload["document_ids"] = case["document_ids"]

    url = f"{api_base.rstrip('/')}/api/v1/workspaces/{workspace_id}/chat"
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=60) as response:
            body = response.read(2_000_000)
            return json.loads(body.decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"Chat API returned HTTP {exc.code} for case {case['id']}") from None
    except (URLError, TimeoutError, json.JSONDecodeError):
        raise RuntimeError(f"Chat API request failed for case {case['id']}") from None


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Capture live authorized chat answers and cited contexts into a local RAGAS JSONL dataset."
    )
    parser.add_argument("--input", type=Path, required=True, help="JSONL of questions and reviewed references")
    parser.add_argument("--output", type=Path, default=BACKEND / "evaluation" / "captured_ragas.jsonl")
    parser.add_argument("--api-base", default=os.getenv("AGENTIC_RAG_API_BASE", "http://localhost:8001"))
    parser.add_argument("--workspace-id", default=os.getenv("AGENTIC_RAG_WORKSPACE_ID"))
    parser.add_argument("--capture", action="store_true", help="Explicitly enable authenticated live requests.")
    args = parser.parse_args()

    if not args.capture:
        parser.error("Live requests require explicit --capture opt-in.")
    token = os.getenv("AGENTIC_RAG_ACCESS_TOKEN")
    if not token:
        parser.error("AGENTIC_RAG_ACCESS_TOKEN is required and must not be written to files.")
    if not args.workspace_id:
        parser.error("workspace id is required via --workspace-id or AGENTIC_RAG_WORKSPACE_ID")

    cases = read_cases(args.input)
    records = []
    for case in cases:
        response = call_chat(args.api_base, args.workspace_id, token, case)
        records.append(build_ragas_record(case, response))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    print(json.dumps({
        "captured_cases": len(records),
        "output": str(args.output),
        "note": "Output contains answers and cited excerpts. Review and anonymize before sharing or committing.",
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
