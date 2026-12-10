"""Privacy checks applied before memory extraction and persistence."""

from __future__ import annotations

import re

SENSITIVE_PATTERNS = (
    re.compile(
        r"\b(?:ssn|social security(?: number)?|passport(?: number)?|national id|"
        r"government id|driver'?s license(?: number)?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:diagnosed with|medical diagnosis|my medication|prescribed|"
        r"taking my medication|my health condition|my medical record|"
        r"my allergy|my treatment|my illness)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:my salary|my income|my bank account|my credit card|my debt|"
        r"my tax return|my account balance|my finances|my investment account)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
)


def contains_sensitive_personal_data(text: str) -> bool:
    """Conservatively reject content containing sensitive personal-data markers."""
    return any(pattern.search(text or "") for pattern in SENSITIVE_PATTERNS)
