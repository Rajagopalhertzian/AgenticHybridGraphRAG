import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agentic.evidence import validate_citation_labels

_CITATION_PATTERN = re.compile(r"\[(S\d+|G\d+)\]")
MAX_ANSWER_CHARS = 12_000
MAX_CONTEXT_CHARS = 24_000
MAX_VECTOR_EXCERPT_CHARS = 1_800
MAX_GRAPH_EXCERPT_CHARS = 1_000
INSUFFICIENT_EVIDENCE_ANSWER = (
    "I could not find sufficient authorized evidence in the selected, indexed workspace "
    "documents to answer this question."
)


class EvidenceAssessment(BaseModel):
    model_config = ConfigDict(frozen=True)
    sufficient: bool
    evidence_count: int = Field(ge=0)
    context_characters: int = Field(ge=0)
    reason_code: str


class AnswerVerification(BaseModel):
    model_config = ConfigDict(frozen=True)
    answer: str
    evidence_quality: Literal["supported", "partially_supported", "insufficient_evidence"]
    referenced_labels: list[str]
    invalid_labels: list[str]
    reason_code: str



def bound_evidence_context(
    vector_evidence: list[dict], graph_evidence: list[dict]
) -> tuple[list[dict], list[dict]]:
    """Apply a deterministic character budget before evidence reaches the model."""
    remaining = MAX_CONTEXT_CHARS
    bounded_vector = []
    for item in vector_evidence:
        if remaining <= 0:
            break
        metadata_cost = len(str(item.get("filename", ""))) + 32
        text_budget = min(MAX_VECTOR_EXCERPT_CHARS, max(0, remaining - metadata_cost))
        excerpt = str(item.get("text", ""))[:text_budget]
        if not excerpt.strip():
            continue
        bounded_vector.append({**item, "text": excerpt})
        remaining -= metadata_cost + len(excerpt)

    bounded_graph = []
    for item in graph_evidence:
        if remaining <= 0:
            break
        subject = str(item.get("subject", ""))[:200]
        predicate = str(item.get("predicate", ""))[:100]
        object_value = str(item.get("object", ""))[:200]
        metadata_cost = len(subject) + len(predicate) + len(object_value) + 48
        excerpt_budget = min(MAX_GRAPH_EXCERPT_CHARS, max(0, remaining - metadata_cost))
        excerpt = str(item.get("source_excerpt", ""))[:excerpt_budget]
        if not all((subject.strip(), predicate.strip(), object_value.strip(), excerpt.strip())):
            continue
        bounded_graph.append({
            **item,
            "subject": subject,
            "predicate": predicate,
            "object": object_value,
            "source_excerpt": excerpt,
            "path_entities": list(item.get("path_entities", []))[:12],
        })
        remaining -= metadata_cost + len(excerpt)
    return bounded_vector, bounded_graph


def assess_evidence(vector_evidence: list[dict], graph_evidence: list[dict]) -> EvidenceAssessment:
    """Assess only server-validated canonical evidence, never raw retriever payloads."""
    usable_vector = [item for item in vector_evidence if str(item.get("text", "")).strip()]
    usable_graph = [
        item for item in graph_evidence
        if all(str(item.get(key, "")).strip() for key in ("subject", "predicate", "object", "source_excerpt"))
    ]
    count = len(usable_vector) + len(usable_graph)
    characters = sum(len(item["text"]) for item in usable_vector) + sum(
        len(item["source_excerpt"]) for item in usable_graph
    )
    sufficient = count > 0 and characters > 0
    return EvidenceAssessment(
        sufficient=sufficient,
        evidence_count=count,
        context_characters=characters,
        reason_code="authorized_evidence_available" if sufficient else "no_authorized_evidence",
    )


def verify_generated_answer(answer: str, valid_labels: set[str], *, evidence_sufficient: bool) -> AnswerVerification:
    """Bound answer size and ensure every emitted citation resolves to supplied evidence."""
    if not evidence_sufficient:
        return AnswerVerification(
            answer=INSUFFICIENT_EVIDENCE_ANSWER,
            evidence_quality="insufficient_evidence",
            referenced_labels=[],
            invalid_labels=[],
            reason_code="no_authorized_evidence",
        )

    candidate = answer.strip() if isinstance(answer, str) else ""
    if not candidate:
        return AnswerVerification(
            answer="Answer generation did not return a usable response. Please retry.",
            evidence_quality="partially_supported",
            referenced_labels=[],
            invalid_labels=[],
            reason_code="empty_generated_answer",
        )
    if len(candidate) > MAX_ANSWER_CHARS:
        return AnswerVerification(
            answer="The generated response exceeded the configured output limit. Please narrow the question and retry.",
            evidence_quality="partially_supported",
            referenced_labels=[],
            invalid_labels=[],
            reason_code="answer_output_limit_exceeded",
        )

    referenced = sorted(set(_CITATION_PATTERN.findall(candidate)))
    cleaned, invalid = validate_citation_labels(candidate, valid_labels)
    if not cleaned:
        cleaned = "The generated response did not contain a verifiable answer. Please retry."
    quality = "supported" if referenced and not invalid else "partially_supported"
    return AnswerVerification(
        answer=cleaned,
        evidence_quality=quality,
        referenced_labels=[label for label in referenced if label in valid_labels],
        invalid_labels=invalid,
        reason_code="citations_verified" if quality == "supported" else "citation_coverage_incomplete",
    )
