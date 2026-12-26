"""Academic group detection from the configured subject table."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.core.config import rules
from app.validators.eligibility._common import (
    canonical_subject_key,
    iter_items,
    subject_label,
)

UNCLASSIFIED = "unclassified"


def _keys(subjects: Any) -> set[str]:
    keys = {canonical_subject_key(subject_label(item)) for item in subjects}
    keys.discard("")
    return keys


def detect_academic_group(subjects: Any) -> str:
    """Return the single matching academic group or ``"unclassified"``.

    The config table defines each group with ``all_of``, ``any_of`` and
    ``none_of`` subject lists. Zero matches (unknown) and multiple matches
    (ambiguous) both return ``"unclassified"``.
    """

    definitions = (
        rules().get("subjects", {}).get("academic_groups")
        or {}
    )
    if not isinstance(definitions, Mapping) or not definitions:
        return UNCLASSIFIED

    present = _keys(iter_items(subjects))
    matched: list[str] = []
    for name, definition in definitions.items():
        if not isinstance(definition, Mapping):
            continue
        all_of = _keys(definition.get("all_of") or [])
        any_of = _keys(definition.get("any_of") or [])
        none_of = _keys(definition.get("none_of") or [])
        if not all_of and not any_of:
            continue
        if not all_of.issubset(present):
            continue
        if any_of and present.isdisjoint(any_of):
            continue
        if none_of and not present.isdisjoint(none_of):
            continue
        matched.append(str(name))

    return matched[0] if len(matched) == 1 else UNCLASSIFIED
