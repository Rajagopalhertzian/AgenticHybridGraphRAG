"""Safe, deterministic graph traversal request policy.

The graph store uses only fixed ontology relationship patterns. Caller-provided
names, filters, depth and limits remain Cypher parameters or bounded integers.
"""
import re\nimport unicodedata\n\n\ndef _clean_entity(value: object) -> str:\n    if not isinstance(value, str):\n        return ""\n    normalized = unicodedata.normalize("NFKC", value)\n    normalized = re.sub(r"\\s+", " ", normalized).strip()[:240].rstrip()\n    return normalized if any(char.isalnum() for char in normalized) else ""

MIN_DEPTH = 1
MAX_DEPTH = 3
DEFAULT_DEPTH = 2
MIN_LIMIT = 1
MAX_LIMIT = 50
DEFAULT_LIMIT = 20


def bounded_depth(value: object) -> int:
    """Clamp depth to the supported range; malformed values use the default."""
    if isinstance(value, bool):
        return DEFAULT_DEPTH
    try:
        depth = int(value)
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_DEPTH
    return max(MIN_DEPTH, min(MAX_DEPTH, depth))


def bounded_limit(value: object) -> int:
    """Clamp result limits to avoid unbounded graph expansion."""
    if isinstance(value, bool):
        return DEFAULT_LIMIT
    try:
        limit = int(value)
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_LIMIT
    return max(MIN_LIMIT, min(MAX_LIMIT, limit))


def normalize_entity_terms(value: object, *, max_terms: int = 10) -> list[str] | None:
    """Normalize, deduplicate and bound user entity terms; empty means no filter."""
    if not isinstance(value, (list, tuple)):
        return None
    terms = []
    seen = set()
    for item in value[:max_terms * 2]:
        name = _clean_entity(item)
        key = name.casefold()
        if name and key not in seen:
            seen.add(key)
            terms.append(name.lower())
        if len(terms) >= max_terms:
            break
    return terms or None


def normalize_document_filter(value: object) -> list[str] | None:
    """Accept only explicit non-empty string IDs; None means no document filter."""
    if value is None:
        return None
    if not isinstance(value, (list, tuple, set)):
        return []
    ids = list(dict.fromkeys(item for item in value if isinstance(item, str) and item.strip()))
    return ids[:500]
