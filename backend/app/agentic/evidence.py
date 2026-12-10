import re
from collections.abc import Iterable

_CITATION_PATTERN = re.compile(r"\[(S\d+|G\d+)\]")

def validate_citation_labels(answer: str, valid_labels: Iterable[str]) -> tuple[str, list[str]]:
    """Remove citation labels that do not map to server-assembled evidence records."""
    allowed = set(valid_labels)
    seen_invalid: list[str] = []

    def replace(match: re.Match[str]) -> str:
        label = match.group(1)
        if label in allowed:
            return match.group(0)
        seen_invalid.append(label)
        return ""

    cleaned = _CITATION_PATTERN.sub(replace, answer)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r" +([,.;:])", r"\1", cleaned)
    return cleaned.strip(), sorted(set(seen_invalid))
