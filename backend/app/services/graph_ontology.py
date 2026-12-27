"""Deterministic ontology normalization for extracted graph claims.

The LLM is an untrusted extractor: this module validates every field before
Cypher persistence. Unknown entity types collapse to OTHER and unknown
predicates collapse to RELATED_TO rather than becoming dynamic schema names.
"""
import re
import unicodedata

ENTITY_TYPES = frozenset({
    "PERSON", "ORGANIZATION", "PRODUCT", "TECHNOLOGY", "LOCATION",
    "EVENT", "CONCEPT", "DOCUMENT", "OTHER",
})
PREDICATES = frozenset({
    "RELATED_TO", "PART_OF", "WORKS_FOR", "FOUNDED", "CREATED",
    "USES", "DEPENDS_ON", "LOCATED_IN", "ACQUIRED", "OWNS",
    "AUTHORED", "MENTIONS", "IMPLEMENTS", "COMPETES_WITH",
    "CAUSES", "PRECEDES", "SUCCEEDS",
})
MAX_ENTITY_LENGTH = 240
MAX_PREDICATE_LENGTH = 64


def canonical_entity_name(value: object) -> str:
    """Normalize whitespace and Unicode without losing meaningful casing."""
    if not isinstance(value, str):
        return ""
    normalized = unicodedata.normalize("NFKC", value)
    normalized = re.sub(r"\\s+", " ", normalized).strip()
    if len(normalized) > MAX_ENTITY_LENGTH:
        normalized = normalized[:MAX_ENTITY_LENGTH].rstrip()
    if not normalized or not any(char.isalnum() for char in normalized):
        return ""
    return normalized


def normalize_entity_type(value: object) -> str:
    if not isinstance(value, str):
        return "OTHER"
    candidate = re.sub(r"[^A-Z0-9]+", "_", value.strip().upper()).strip("_")
    return candidate if candidate in ENTITY_TYPES else "OTHER"


def normalize_predicate(value: object) -> str:
    if not isinstance(value, str):
        return "RELATED_TO"
    candidate = re.sub(r"[^A-Z0-9]+", "_", value.strip().upper()).strip("_")
    if len(candidate) > MAX_PREDICATE_LENGTH:
        return "RELATED_TO"
    return candidate if candidate in PREDICATES else "RELATED_TO"


def normalize_claim(claim: object) -> dict | None:
    """Return a safe, bounded claim record or None for malformed input."""
    if not isinstance(claim, dict):
        return None
    subject = canonical_entity_name(claim.get("subject"))
    obj = canonical_entity_name(claim.get("object"))
    if not subject or not obj or subject.casefold() == obj.casefold():
        return None
    return {
        "subject": subject,
        "predicate": normalize_predicate(claim.get("predicate")),
        "object": obj,
        "subject_type": normalize_entity_type(claim.get("subject_type")),
        "object_type": normalize_entity_type(claim.get("object_type")),
    }
