"""DB-backed, versioned settings with defaults seeded from rules.yaml.

The current row in ``app_settings`` is the effective configuration and its
``version`` matches the newest immutable snapshot in ``settings_versions``.
The baseline version 1 is created lazily from ``rules.yaml``; every admin
change appends a new snapshot, increments the version and writes an audit row
in the same transaction.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from fastapi import Request
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import rules
from app.models.base import utcnow
from app.models.settings import AppSettings, SettingsVersion
from app.models.user import User
from app.schemas.settings import SettingsUpdate, SettingsValues
from app.services.audit import write_audit

CURRENT_SETTINGS_ID = 1
BASELINE_VERSION = 1
BASELINE_COMMENT = "Defaults from rules.yaml"
SYSTEM_ACTOR = "system"


class SettingsError(ValueError):
    """Base error for settings update failures."""


class SettingsValidationError(SettingsError):
    """The merged settings failed validation."""


class NoSettingsChangeError(SettingsError):
    """The update did not change any effective setting."""


def default_settings() -> dict[str, Any]:
    """Build the baseline settings snapshot from rules.yaml."""

    config = rules()
    notifications = config["notifications"]
    raw = {
        "minimum_percentage": config["academic"]["minimum_percentage"],
        "qualifying_class": config["academic"]["qualifying_class"],
        "ocr_confidence_threshold": config["ocr"]["low_confidence"],
        "income_limit": config["income"]["max_annual_income"],
        "appeal_window_days": notifications["appeal_deadline_days"],
        "auto_approve_enabled": config["decisions"]["auto_approve_enabled"],
        "auto_reject_enabled": config["decisions"]["auto_reject_enabled"],
        "notifications": {
            "enabled": notifications["enabled"],
            "in_app": notifications["in_app"],
            "email": notifications["email"],
            "sms": notifications["sms"],
            "whatsapp": notifications["whatsapp"],
        },
        "mandatory_subjects": [
            {
                "group": rule.get("group"),
                "course": rule.get("course"),
                "subject": rule["subject"],
                "official_confirmed": bool(rule.get("official_confirmed", False)),
                "label": rule.get("label", "SAMPLE"),
            }
            for rule in config["subjects"]["mandatory_subjects"]
        ],
    }
    return SettingsValues.model_validate(raw).model_dump()


def _validate_snapshot(settings: dict[str, Any]) -> dict[str, Any]:
    return SettingsValues.model_validate(settings).model_dump()


def _serialize_current(row: AppSettings) -> dict[str, Any]:
    return {
        "version": row.version,
        "settings": _validate_snapshot(row.settings),
        "updated_by_id": row.updated_by_id,
        "updated_by_email": row.updated_by_email,
        "updated_at": row.updated_at,
    }


def ensure_settings(db: Session) -> AppSettings:
    """Return the current settings row, creating version 1 on first use."""

    row = db.get(AppSettings, CURRENT_SETTINGS_ID)
    if row is not None:
        return row
    defaults = default_settings()
    now = utcnow()
    row = AppSettings(
        id=CURRENT_SETTINGS_ID,
        version=BASELINE_VERSION,
        settings=deepcopy(defaults),
        updated_by_id=None,
        updated_by_email=SYSTEM_ACTOR,
        updated_at=now,
    )
    snapshot = SettingsVersion(
        version=BASELINE_VERSION,
        settings=deepcopy(defaults),
        comment=BASELINE_COMMENT,
        changed_by_id=None,
        changed_by_email=SYSTEM_ACTOR,
        created_at=now,
    )
    db.add_all([row, snapshot])
    db.commit()
    db.refresh(row)
    return row


def get_current_settings(db: Session) -> dict[str, Any]:
    """Return the current effective settings and version for the admin API."""

    return _serialize_current(ensure_settings(db))


def effective_settings(db: Session) -> tuple[int, dict[str, Any]]:
    """Return ``(version, settings)`` for deterministic decision pipelines."""

    row = ensure_settings(db)
    return row.version, _validate_snapshot(row.settings)


def _format_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(item) for item in error.get("loc", ()))
        message = str(error.get("msg", "invalid value"))
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts)


def _merged_settings(
    current: dict[str, Any], payload: SettingsUpdate
) -> tuple[dict[str, Any], list[str]]:
    fields = set(payload.model_fields_set) - {"comment"}
    if not fields:
        raise NoSettingsChangeError("No settings changes were supplied.")

    candidate = deepcopy(current)
    for field in sorted(fields):
        value = getattr(payload, field)
        if field == "notifications":
            if value is None:
                raise SettingsValidationError("notifications cannot be null.")
            merged_notifications = dict(current["notifications"])
            for key, flag in value.model_dump(exclude_unset=True).items():
                if flag is None:
                    raise SettingsValidationError(
                        f"notifications.{key} cannot be null."
                    )
                merged_notifications[key] = flag
            candidate["notifications"] = merged_notifications
            continue
        if value is None:
            raise SettingsValidationError(f"{field} cannot be null.")
        if field == "mandatory_subjects":
            candidate[field] = [entry.model_dump() for entry in value]
        else:
            candidate[field] = value

    try:
        merged = _validate_snapshot(candidate)
    except ValidationError as exc:
        raise SettingsValidationError(_format_validation_error(exc)) from exc
    changed = sorted(
        key for key in merged if current.get(key) != merged.get(key)
    )
    if not changed:
        raise NoSettingsChangeError("No settings changes were supplied.")
    return merged, changed


def update_settings(
    db: Session,
    payload: SettingsUpdate,
    admin: User,
    *,
    request: Request | None = None,
) -> dict[str, Any]:
    """Apply a partial update, creating a new immutable version and audit row."""

    row = ensure_settings(db)
    current = _validate_snapshot(row.settings)
    merged, changed_fields = _merged_settings(current, payload)

    previous_version = row.version
    new_version = previous_version + 1
    now = utcnow()
    row.version = new_version
    row.settings = merged
    row.updated_by_id = admin.id
    row.updated_by_email = admin.email
    row.updated_at = now

    snapshot = SettingsVersion(
        version=new_version,
        settings=deepcopy(merged),
        comment=payload.comment,
        changed_by_id=admin.id,
        changed_by_email=admin.email,
        created_at=now,
    )
    db.add(snapshot)
    write_audit(
        db,
        action="settings.updated",
        entity_type="settings",
        entity_id=new_version,
        actor_id=admin.id,
        actor_email=admin.email,
        detail={
            "version": new_version,
            "previous_version": previous_version,
            "comment": payload.comment,
            "changed_fields": changed_fields,
        },
        request=request,
    )
    db.commit()
    db.refresh(row)
    return _serialize_current(row)


def list_settings_versions(db: Session) -> dict[str, Any]:
    """Return every settings snapshot newest first."""

    ensure_settings(db)
    rows = db.scalars(
        select(SettingsVersion).order_by(SettingsVersion.version.desc())
    ).all()
    return {
        "versions": [
            {
                "version": row.version,
                "comment": row.comment,
                "settings": _validate_snapshot(row.settings),
                "changed_by_id": row.changed_by_id,
                "changed_by_email": row.changed_by_email,
                "created_at": row.created_at,
            }
            for row in rows
        ]
    }
