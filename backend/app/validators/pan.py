"""Deterministic PAN format validation.

PAN is five uppercase letters, four digits and one uppercase letter
(``AAAAA9999A``). The fourth character identifies the holder type and must be
one of the codes configured in ``rules.yaml``. No PAN value is stored or
logged by this module.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from app.core.config import rules


def _pan_config(override: Mapping[str, Any] | None = None) -> dict[str, Any]:
    config = dict(rules()["pan"])
    if override:
        config.update(override)
    return config


def normalise_pan(value: Any) -> str:
    """Strip surrounding whitespace only; inner characters must match exactly."""

    return str(value or "").strip()


def pan_holder_type(value: Any) -> str | None:
    cleaned = normalise_pan(value)
    return cleaned[3] if len(cleaned) >= 4 else None


def validate_pan(
    value: Any, config: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Validate PAN shape and config-driven fourth-character holder type."""

    cfg = _pan_config(config)
    cleaned = normalise_pan(value)
    pattern = re.compile(str(cfg["pattern"]))
    holder_types = {str(item).upper() for item in cfg.get("holder_types", [])}
    if not cleaned or pattern.fullmatch(cleaned) is None:
        return {
            "valid": False,
            "holder_type": pan_holder_type(cleaned),
            "reason": "format",
        }
    holder_type = cleaned[3]
    if holder_type not in holder_types:
        return {
            "valid": False,
            "holder_type": holder_type,
            "reason": "holder_type",
        }
    return {"valid": True, "holder_type": holder_type, "reason": None}


def pan_valid(value: Any, config: Mapping[str, Any] | None = None) -> bool:
    return bool(validate_pan(value, config)["valid"])
