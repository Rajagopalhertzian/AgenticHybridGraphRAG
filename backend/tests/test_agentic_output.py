import pytest

from app.agentic.output import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    assess_evidence,
    verify_generated_answer,
)


def test_evidence_assessment_requires_nonempty_canonical_text():
    result = assess_evidence(
        [{"text": "   "}],
        [{"subject": "A", "predicate": "RELATES_TO", "object": "B", "source_excerpt": ""}],
    )
    assert result.sufficient is False
    assert result.evidence_count == 0
    assert result.reason_code == "no_authorized_evidence"


def test_evidence_assessment_accepts_canonical_vector_or_graph_evidence():
    result = assess_evidence(
        [{"text": "Document source text."}],
        [{"subject": "A", "predicate": "RELATES_TO", "object": "B", "source_excerpt": "A relates to B."}],
    )
    assert result.sufficient is True
    assert result.evidence_count == 2


def test_no_evidence_returns_deterministic_answer_without_model_output():
    result = verify_generated_answer("hallucinated response", set(), evidence_sufficient=False)
    assert result.answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert result.evidence_quality == "insufficient_evidence"
    assert result.reason_code == "no_authorized_evidence"


def test_valid_citation_is_supported():
    result = verify_generated_answer("The document says X. [S1]", {"S1"}, evidence_sufficient=True)
    assert result.answer.endswith("[S1]")
    assert result.evidence_quality == "supported"
    assert result.referenced_labels == ["S1"]
    assert result.invalid_labels == []


def test_invalid_citation_is_removed_and_quality_downgraded():
    result = verify_generated_answer("The document says X. [S1] [G9]", {"S1"}, evidence_sufficient=True)
    assert "[S1]" in result.answer
    assert "[G9]" not in result.answer
    assert result.evidence_quality == "partially_supported"
    assert result.invalid_labels == ["G9"]


def test_uncited_answer_is_not_marked_fully_supported():
    result = verify_generated_answer("The answer is X.", {"S1"}, evidence_sufficient=True)
    assert result.evidence_quality == "partially_supported"
    assert result.referenced_labels == []


def test_empty_and_oversized_answers_receive_safe_fallbacks():
    empty = verify_generated_answer("  ", {"S1"}, evidence_sufficient=True)
    oversized = verify_generated_answer("x" * 12001, {"S1"}, evidence_sufficient=True)
    assert empty.reason_code == "empty_generated_answer"
    assert oversized.reason_code == "answer_output_limit_exceeded"
    assert len(oversized.answer) < 12001
