"""Deterministic redaction helpers shared by API schemas, reports and audit.

Aadhaar-shaped numbers are masked to their last four digits wherever text
crosses a persistence or presentation boundary. Student-facing payloads can
also strip internal verification keys recursively before serialisation.
"""

from __future__ import annotations

from typing import Any

from app.validators.aadhaar import redact_text

# Attribute/value keys that are internal or reveal verification machinery.
SENSITIVE_VALUE_TOKENS: tuple[str, ...] = (
    "confidence",
    "checksum",
    "qr",
    "classification",
    "authenticity",
    "fraud",
    "engine",
    "meta",
    "score",
    "band",
    "indicators",
    "duplicate",
)

# Student run summaries additionally never expose similarity scores.
STUDENT_SUMMARY_TOKENS: tuple[str, ...] = SENSITIVE_VALUE_TOKENS + ("similarity",)


def is_sensitive_key(
    key: Any, tokens: tuple[str, ...] = SENSITIVE_VALUE_TOKENS
) -> bool:
    lowered = str(key).lower()
    return any(token in lowered for token in tokens)


def redact_value(value: Any) -> Any:
    """Recursively mask Aadhaar-shaped numbers in strings inside a payload."""

    if isinstance(value, dict):
        return {key: redact_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def sanitize_student_value(
    value: Any, *, tokens: tuple[str, ...] = STUDENT_SUMMARY_TOKENS
) -> Any:
    """Strip internal keys and mask Aadhaar-shaped numbers recursively."""

    if isinstance(value, dict):
        return {
            key: sanitize_student_value(item, tokens=tokens)
            for key, item in value.items()
            if not is_sensitive_key(key, tokens)
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_student_value(item, tokens=tokens) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value
