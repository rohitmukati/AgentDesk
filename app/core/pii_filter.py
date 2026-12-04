"""
PII Filter — response sanitization
=====================================

Scans LLM output for personally identifiable information before it is
returned to the client, and replaces any matches with [REDACTED].

This is a regex-based approach — it catches common patterns but is not
exhaustive. For production-grade detection consider Microsoft Presidio
or AWS Comprehend.

Patterns covered:
  - Email addresses
  - Indian phone numbers (10-digit, optionally prefixed with +91)
  - International phone numbers
  - Credit / debit card numbers (13-19 digit groups)
  - Aadhaar numbers (12-digit, 4-4-4 format)
  - PAN card numbers (Indian: AAAAA9999A format)
  - US Social Security Numbers
  - Generic passport numbers (alpha-numeric, 6-9 chars)

Privacy note:
  Matched values are never written to logs — only the PII type labels are
  logged so that redaction events can be monitored without re-exposing data.
"""

import re
import logging

logger = logging.getLogger("research_agent.pii")

# ── PII Patterns ──────────────────────────────────────────────────────────────
_PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    # Email addresses
    ("email",       re.compile(r"\b[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}\b")),

    # Indian phone numbers: 10 digits starting with 6-9, optional +91 prefix
    ("phone_in",    re.compile(r"(?<!\d)(\+91[\s\-]?)?[6-9]\d{9}(?!\d)")),

    # International phone numbers (US-style and generic)
    ("phone_intl",  re.compile(r"\+?1?[\s.\-]?\(?\d{3}\)?[\s.\-]?\d{3}[\s.\-]?\d{4}")),

    # Credit/debit card numbers: 13-19 digit groups (no Luhn check, regex only)
    ("credit_card", re.compile(r"\b(?:\d[ \-]?){13,19}\b")),

    # Aadhaar: 12 digits, optionally grouped as 4-4-4
    ("aadhaar",     re.compile(r"\b\d{4}[\s\-]?\d{4}[\s\-]?\d{4}\b")),

    # PAN card: 5 uppercase letters, 4 digits, 1 uppercase letter
    ("pan",         re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")),

    # US Social Security Number
    ("ssn",         re.compile(r"\b\d{3}[-\s]?\d{2}[-\s]?\d{4}\b")),

    # Generic passport number: 1-2 letters followed by 6-8 digits
    ("passport",    re.compile(r"\b[A-Z]{1,2}[0-9]{6,8}\b")),
]

_REDACT_PLACEHOLDER = "[REDACTED]"


def scan_for_pii(text: str) -> list[tuple[str, str]]:
    """Scan text for PII without modifying it."""
    findings: list[tuple[str, str]] = []
    for label, pattern in _PII_PATTERNS:
        for match in pattern.finditer(text or ""):
            findings.append((label, match.group(0)))
    return findings


def redact_pii(text: str, log_findings: bool = True) -> str:
    """Replace all detected PII in text with [REDACTED]."""
    if not text:
        return text

    result = text
    found_labels: list[str] = []

    for label, pattern in _PII_PATTERNS:
        new_result, count = pattern.subn(_REDACT_PLACEHOLDER, result)
        if count > 0:
            found_labels.extend([label] * count)
            result = new_result

    if found_labels and log_findings:
        # Log only the type labels, never the matched values
        logger.warning(
            "PII detected and redacted in LLM response. Types found: %s",
            ", ".join(sorted(set(found_labels))),
        )

    return result


def check_pii_in_response(text: str) -> tuple[str, bool]:
    """Sanitize a response and return a flag indicating whether PII was found."""
    original  = text or ""
    sanitized = redact_pii(original)
    was_found = sanitized != original
    return sanitized, was_found
