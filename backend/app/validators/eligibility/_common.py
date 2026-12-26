"""Shared deterministic input handling for eligibility validators."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.config import rules
from app.services.subjects import clean


def as_decimal(value: Any) -> Decimal | None:
    """Convert a finite numeric value to Decimal, or None when unusable."""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        decimal = value
    else:
        try:
            decimal = Decimal(str(value).strip())
        except (InvalidOperation, ValueError, TypeError):
            return None
    if not decimal.is_finite():
        return None
    return decimal


def field_value(row: Any, *names: str, default: Any = None) -> Any:
    """Read the first present field from a mapping, model, or dataclass."""

    if isinstance(row, Mapping):
        for name in names:
            if name in row:
                return row[name]
        return default
    for name in names:
        if hasattr(row, name):
            return getattr(row, name)
    return default


def subject_label(row: Any) -> str:
    """Return a display subject from a string, mapping, or model row."""

    if isinstance(row, str):
        return row.strip()
    value = field_value(
        row, "subject", "subject_raw", "corrected_subject", "subject_norm", "name"
    )
    if value is None:
        return ""
    return str(value).strip()


def canonical_subject_key(raw: str) -> str:
    """Case/punctuation-insensitive alias lookup without fuzzy guessing.

    Eligibility rules must stay deterministic and conservative: a typo that is
    not an explicit alias stays unknown instead of being matched to another
    subject.
    """

    cleaned = clean(raw)
    if not cleaned:
        return ""
    config = rules().get("subjects", {})
    lookup: dict[str, str] = {}
    for canonical, alternatives in (config.get("aliases") or {}).items():
        key = clean(str(canonical))
        lookup[key] = key
        for alternative in alternatives or []:
            lookup[clean(str(alternative))] = key
    for canonical in config.get("required") or []:
        key = clean(str(canonical))
        lookup.setdefault(key, key)
    return lookup.get(cleaned, cleaned)


def iter_items(items: Any) -> list[Any]:
    """Normalise a single row/string or an iterable of rows into a list."""

    if items is None:
        return []
    if isinstance(items, (str, bytes, Mapping)) or hasattr(items, "model_fields"):
        return [items]
    if isinstance(items, Iterable):
        return list(items)
    return [items]
