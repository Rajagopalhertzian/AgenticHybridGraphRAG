"""Deterministic ontology and identity normalization for graph claims.

LLM output is untrusted. Names, aliases, entity types and predicates are
normalized before they can participate in graph persistence.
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
MAX_ALIASES_PER_ENTITY = 20


def canonical_entity_name(value: object) -> str:
    """Normalize Unicode and whitespace while preserving display casing."""
    if not isinstance(value, str):
        return ""
    normalized = unicodedata.normalize("NFKC", value)
    normalized = re.sub(r"\\s+", " ", normalized).strip()
    normalized = normalized[:MAX_ENTITY_LENGTH].rstrip()
    if not normalized or not any(char.isalnum() for char in normalized):
        return ""
    return normalized


def canonical_entity_key(value: object) -> str:
    """Return a deterministic, case-insensitive identity key."""
    return canonical_entity_name(value).casefold()


def canonical_alias_key(value: object) -> str:
    """Normalize an alias key without fuzzy or phonetic matching."""
    name = canonical_entity_name(value)
    if not name:
        return ""
    return re.sub(r"[^\\w]+", " ", name.casefold(), flags=re.UNICODE).strip()


def normalize_aliases(value: object, canonical_name: str) -> list[str]:
    """Validate explicit aliases; never infer aliases from fuzzy similarity."""
    if not isinstance(value, list):
        return []
    primary_key = canonical_alias_key(canonical_name)
    aliases = []
    seen = {primary_key}
    for item in value[:MAX_ALIASES_PER_ENTITY * 2]:
        alias = canonical_entity_name(item)
        key = canonical_alias_key(alias)
        if alias and key and key not in seen:
            seen.add(key)
            aliases.append(alias)
        if len(aliases) >= MAX_ALIASES_PER_ENTITY:
            break
    return aliases


def resolve_alias_candidates(candidate_ids: object) -> str | None:
    """Resolve only a single distinct target; ambiguous aliases fail closed."""
    if not isinstance(candidate_ids, (list, tuple, set)):
        return None
    candidates = {item for item in candidate_ids if isinstance(item, str) and item}
    return next(iter(candidates)) if len(candidates) == 1 else None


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
    if not subject or not obj or canonical_entity_key(subject) == canonical_entity_key(obj):
        return None
    return {
        "subject": subject,
        "predicate": normalize_predicate(claim.get("predicate")),
        "object": obj,
        "subject_type": normalize_entity_type(claim.get("subject_type")),
        "object_type": normalize_entity_type(claim.get("object_type")),
        "subject_aliases": normalize_aliases(claim.get("subject_aliases"), subject),
        "object_aliases": normalize_aliases(claim.get("object_aliases"), obj),
    }
