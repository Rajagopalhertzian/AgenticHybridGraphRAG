import pytest

from app.services.graph_ontology import (
    canonical_entity_name,
    normalize_claim,
    normalize_entity_type,
    normalize_predicate,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  OpenAI   Inc. ", "OpenAI Inc."),
        ("ＡＣＭＥ", "ACME"),
        ("\tGraph   RAG\n", "Graph RAG"),
        ("!!!", ""),
        (None, ""),
        (123, ""),
    ],
)
def test_canonical_entity_name_normalizes_unicode_whitespace_and_invalid_values(raw, expected):
    assert canonical_entity_name(raw) == expected


def test_entity_type_is_allowlisted_and_unknown_values_become_other():
    assert normalize_entity_type("organization") == "ORGANIZATION"
    assert normalize_entity_type("software vendor") == "OTHER"
    assert normalize_entity_type(None) == "OTHER"


def test_predicate_is_allowlisted_and_never_becomes_dynamic_schema():
    assert normalize_predicate("works for") == "WORKS_FOR"
    assert normalize_predicate("MATCH (n) DETACH DELETE n") == "RELATED_TO"
    assert normalize_predicate("x" * 100) == "RELATED_TO"


def test_normalize_claim_returns_bounded_typed_claim():
    claim = normalize_claim({
        "subject": "  OpenAI  ",
        "predicate": "works for",
        "object": "Microsoft",
        "subject_type": "organization",
        "object_type": "organization",
    })
    assert claim == {
        "subject": "OpenAI",
        "predicate": "WORKS_FOR",
        "object": "Microsoft",
        "subject_type": "ORGANIZATION",
        "object_type": "ORGANIZATION",
    }


@pytest.mark.parametrize("claim", [
    None,
    "not a mapping",
    {"subject": "", "object": "valid"},
    {"subject": "same", "object": " SAME "},
    {"subject": "valid", "object": "!!!"},
])
def test_normalize_claim_rejects_malformed_or_self_referential_claims(claim):
    assert normalize_claim(claim) is None
