from __future__ import annotations

from typing import Any


def build_ragas_record(case: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    """Convert a chat API response into a locally stored, reviewable RAGAS row."""
    case_id = case.get("id")
    question = case.get("question")
    reference = case.get("reference")
    if not isinstance(case_id, str) or not case_id.strip():
        raise ValueError("case id must be a non-empty string")
    if not isinstance(question, str) or not question.strip():
        raise ValueError(f"question must be a non-empty string for case {case_id}")
    if not isinstance(reference, str) or not reference.strip():
        raise ValueError(f"reference must be a non-empty string for case {case_id}")

    citations = response.get("citations")
    if not isinstance(citations, list):
        raise ValueError(f"chat response citations are invalid for case {case_id}")
    contexts: list[str] = []
    for citation in citations:
        if not isinstance(citation, dict):
            continue
        quote = citation.get("quote")
        if isinstance(quote, str) and quote.strip() and quote not in contexts:
            contexts.append(quote.strip())
    if not contexts:
        raise ValueError(
            f"chat response has no cited context for case {case_id}; "
            "capture only answerable cases with evidence"
        )

    answer = response.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError(f"chat response answer is invalid for case {case_id}")
    return {
        "id": case_id,
        "user_input": question.strip(),
        "response": answer.strip(),
        "retrieved_contexts": contexts,
        "reference": reference.strip(),
    }
