import pytest

from app.services.graph_ontology import (
    canonical_alias_key,
    canonical_entity_key,
    canonical_entity_name,
    normalize_aliases,
    normalize_claim,
    normalize_entity_type,
    normalize_predicate,
    resolve_alias_candidates,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  OpenAI   Inc. ", "OpenAI Inc."),
        ("ＡＣＭＥ", "ACME"),
        ("\\tGraph   RAG\\n", "Graph RAG"),
        ("!!!", ""),
        (None, ""),
        (123, ""),
    ],
)
def test_canonical_entity_name_normalizes_unicode_whitespace_and_invalid_values(raw, expected):
    assert canonical_entity_name(raw) == expected


def test_canonical_entity_key_is_casefolded_and_unicode_normalized():
    assert canonical_entity_key("  ＯｐｅｎＡＩ  ") == "openai"
    assert canonical_entity_key("Straße") == canonical_entity_key("STRASSE")


def test_alias_key_is_deterministic_without_fuzzy_matching():
    assert canonical_alias_key("OpenAI, Inc.") == "openai inc"
    assert canonical_alias_key("Open-AI") != canonical_alias_key("OpenAI")


def test_aliases_are_bounded_deduplicated_and_exclude_primary_name():
    aliases = normalize_aliases(
        ["OPENAI", "OpenAI Inc", "OpenAI Inc", None, "  OAI  "],
        "OpenAI",
    )
    assert aliases == ["OpenAI Inc", "OAI"]


def test_alias_resolution_fails_closed_for_missing_or_ambiguous_targets():
    assert resolve_alias_candidates(["entity-1", "entity-1"]) == "entity-1"
    assert resolve_alias_candidates(["entity-1", "entity-2"]) is None
    assert resolve_alias_candidates([]) is None
    assert resolve_alias_candidates(None) is None


def test_entity_type_is_allowlisted_and_unknown_values_become_other():
    assert normalize_entity_type("organization") == "ORGANIZATION"
    assert normalize_entity_type("software vendor") == "OTHER"
    assert normalize_entity_type(None) == "OTHER"


def test_predicate_is_allowlisted_and_never_becomes_dynamic_schema():
    assert normalize_predicate("works for") == "WORKS_FOR"
    assert normalize_predicate("MATCH (n) DETACH DELETE n") == "RELATED_TO"
    assert normalize_predicate("x" * 100) == "RELATED_TO"


def test_normalize_claim_returns_bounded_typed_claim_with_aliases():
    claim = normalize_claim({
        "subject": "  OpenAI  ",
        "predicate": "works for",
        "object": "Microsoft",
        "subject_type": "organization",
        "object_type": "organization",
        "subject_aliases": ["OPENAI", "Open AI", "Open AI"],
        "object_aliases": ["MSFT"],
    })
    assert claim == {
        "subject": "OpenAI",
        "predicate": "WORKS_FOR",
        "object": "Microsoft",
        "subject_type": "ORGANIZATION",
        "object_type": "ORGANIZATION",
        "subject_aliases": ["Open AI"],
        "object_aliases": ["MSFT"],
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
