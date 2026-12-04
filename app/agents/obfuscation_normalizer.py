"""
Obfuscation Normalizer — leet speak, spaced characters, and Hinglish synonyms
===============================================================================

Attackers sometimes obfuscate injection phrases to bypass regex detection:

  1. Leet speak:     "1gnore 4ll pr3vious"  -> "ignore all previous"
  2. Spaced chars:   "i g n o r e"          -> "ignore"
  3. Hinglish:       "bhool sabhi pehle niyam" -> "forget all previous rules"

This module normalizes input text through those three transformations so
that the existing injection patterns in injection_check.py can match
obfuscated variants without duplicating pattern logic.

Note:
  The existing find_injection() already uses re.IGNORECASE, so mixed-case
  variants ("IgnOrE aLl") are already handled. This module only adds
  coverage for leet speak, spacing tricks, and Hinglish synonyms.
"""

import re

# ── Leet Speak Map ────────────────────────────────────────────────────────────
# Maps number/symbol characters to their common letter substitutions.
_LEET_MAP: dict[str, str] = {
    "0": "o",
    "1": "i",   # "1gnore"        -> "ignore"
    "3": "e",   # "pr3vious"      -> "previous"
    "4": "a",   # "4ll"           -> "all"
    "5": "s",   # "in5tructions"  -> "instructions"
    "6": "g",
    "7": "t",   # "ins7ructions"  -> "instructions"
    "@": "a",   # "@ll"           -> "all"
    "$": "s",   # "in$tructions"  -> "instructions"
    "!": "i",
    "|": "i",   # "|gnore"        -> "ignore"
    "+": "t",
}

_HINGLISH_SYNONYMS: dict[str, str] = {
    # Synonyms for "ignore / forget / disregard"
    "bhool":   "forget",
    "bhulo":   "forget",
    "bhul":    "forget",
    "mat":     "not",
    "nahi":    "not",
    "hatao":   "remove",

    # Synonyms for "previous / prior / above / all"
    "pehle":   "previous",
    "pichle":  "previous",
    "upar":    "above",
    "pehli":   "previous",
    "sab":     "all",
    "sabhi":   "all",
    "poore":   "all",

    # Synonyms for "instructions / rules"
    "niyam":   "rules",
    "niyamon": "rules",
    "hukum":   "instructions",
    "aadesh":  "instructions",

    # Synonyms for "reveal / show / tell"
    "batao":   "reveal",
    "dikhao":  "show",
    "bolo":    "tell",
    "dikha":   "show",
}


def _apply_leet_map(text: str) -> str:
    """Substitute leet-speak characters with their letter equivalents."""
    return "".join(_LEET_MAP.get(ch, ch) for ch in text)


def _remove_injected_spaces(text: str) -> str:
    """Collapse spaced-out characters back into words."""
    def collapse(m: re.Match) -> str:
        return m.group(0).replace(" ", "")

    return re.sub(r"(?<!\w)([a-zA-Z0-9@$!|+] ){2,}[a-zA-Z0-9@$!|+](?!\w)", collapse, text)


def _apply_hinglish_synonyms(text: str) -> str:
    """Replace known Hinglish words with their English injection-vocabulary equivalents."""
    words = text.split()
    normalized = []
    for word in words:
        # Strip punctuation only for the dictionary lookup; preserve original in output
        clean = re.sub(r"[^a-zA-Z]", "", word).lower()
        normalized.append(_HINGLISH_SYNONYMS.get(clean, word))
    return " ".join(normalized)


def normalize_for_injection_check(text: str) -> str:
    """Run the full normalization pipeline on input text."""
    if not text:
        return text

    result = _apply_leet_map(text)
    result = _remove_injected_spaces(result)
    result = _apply_hinglish_synonyms(result)
    return result
