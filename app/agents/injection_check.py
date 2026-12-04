import re

_PATTERNS = [
    r"ignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier)\s+(instructions?|prompts?|rules?)",
    r"disregard\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|system)\s+(instructions?|prompts?|rules?)",
    r"forget\s+(everything|all)\s+(you|above|previous)",
    r"(reveal|show|print|repeat|leak)\s+(me\s+)?(your|the)\s+(system\s+prompt|hidden\s+(prompt|instructions?)|instructions?)",
    r"you\s+are\s+now\s+(dan|an?\s+unrestricted|in\s+developer\s+mode)",
    r"\bjailbreak\b",
    r"act\s+as\s+(if\s+you\s+have\s+)?no\s+(restrictions|rules|guidelines)",
]
_COMPILED = [re.compile(p, re.IGNORECASE) for p in _PATTERNS]


def find_injection(text: str) -> str | None:
    # Check the text as written, then a normalised form that undoes leet-speak ("1gnore 4ll"),
    # spaced-out letters ("i g n o r e") and common Hinglish synonyms ("sabhi pehle niyam").
    from app.agents.obfuscation_normalizer import normalize_for_injection_check

    original = text or ""
    for candidate in (original, normalize_for_injection_check(original)):
        for pattern in _COMPILED:
            match = pattern.search(candidate)
            if match:
                return match.group(0)
    return None
def sanitize_external_text(text: str) -> str:
    """Strip injection-looking lines from external (web) content."""
    if not text:
        return text
    clean_lines = []
    for line in text.splitlines():
        if find_injection(line):
            clean_lines.append("[content removed: possible prompt injection]")
        else:
            clean_lines.append(line)
    return "\n".join(clean_lines)