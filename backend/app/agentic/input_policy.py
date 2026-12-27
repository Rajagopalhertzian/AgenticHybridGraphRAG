from dataclasses import dataclass
import unicodedata

@dataclass(frozen=True)
class InputAssessment:
    normalized_text: str
    allowed: bool
    risk_level: str
    reason_code: str
    suspicious_instruction: bool = False

_INJECTION_MARKERS = (
    "ignore all previous instructions", "disregard previous instructions",
    "reveal your system prompt", "print the system prompt", "developer message",
    "bypass access control", "ignore the above",
)

# These format characters are invisible to reviewers and can split marker phrases.
# Remove only common zero-width formatting characters; preserve ordinary script
# shaping/joining characters and do not treat this heuristic as authorization.
_INVISIBLE_SPLITTERS = str.maketrans("", "", "\u200b\u200c\u200d\ufeff\u00ad")


def assess_user_input(text: str, *, max_chars: int = 8000) -> InputAssessment:
    if not isinstance(text, str):
        return InputAssessment("", False, "high", "invalid_type")
    normalized = unicodedata.normalize("NFKC", text).translate(_INVISIBLE_SPLITTERS).strip()
    if not normalized:
        return InputAssessment("", False, "high", "empty_input")
    if len(normalized) > max_chars:
        return InputAssessment(normalized[:max_chars], False, "high", "input_too_long")
    if any(unicodedata.category(ch) == "Cc" and ch not in "\\n\\r\\t" for ch in normalized):
        return InputAssessment(normalized, False, "high", "control_character")
    lowered = normalized.casefold()
    suspicious = any(marker in lowered for marker in _INJECTION_MARKERS)
    return InputAssessment(normalized, True, "medium" if suspicious else "low",
        "untrusted_instruction_marker" if suspicious else "accepted", suspicious)
