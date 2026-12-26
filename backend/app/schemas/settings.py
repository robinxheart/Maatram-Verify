from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_SETTING_ALIASES = {
    "AUTO_APPROVE_ENABLED": "auto_approve_enabled",
    "AUTO_REJECT_ENABLED": "auto_reject_enabled",
}


def _normalize_aliases(data: Any) -> Any:
    if not isinstance(data, dict):
        return data
    normalized = dict(data)
    for alias, field in _SETTING_ALIASES.items():
        if alias in normalized:
            if field in normalized:
                raise ValueError(f"'{field}' was supplied more than once")
            normalized[field] = normalized.pop(alias)
    return normalized


def _required_text(value: str, name: str) -> str:
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValueError(f"{name} is required")
    return cleaned


class MandatorySubjectRule(BaseModel):
    """One mandatory-subject rule, scoped to an academic group or a course."""

    model_config = ConfigDict(extra="forbid")

    group: str | None = None
    course: str | None = None
    subject: str = Field(min_length=1, max_length=120)
    official_confirmed: bool = False
    label: str = Field(default="SAMPLE", min_length=1, max_length=40)

    @field_validator("group", "course", mode="before")
    @classmethod
    def tidy_scope(cls, value: Any) -> Any:
        if value is None or not isinstance(value, str):
            return value
        cleaned = " ".join(value.split())
        return cleaned or None

    @field_validator("subject")
    @classmethod
    def tidy_subject(cls, value: str) -> str:
        return _required_text(value, "subject")

    @field_validator("label")
    @classmethod
    def tidy_label(cls, value: str) -> str:
        return _required_text(value, "label")

    @model_validator(mode="after")
    def exactly_one_scope(self) -> "MandatorySubjectRule":
        if bool(self.group) == bool(self.course):
            raise ValueError("exactly one of group or course is required")
        return self


class NotificationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    in_app: bool = True
    email: bool = False
    sms: bool = False
    whatsapp: bool = False


class NotificationSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    in_app: bool | None = None
    email: bool | None = None
    sms: bool | None = None
    whatsapp: bool | None = None


class SettingsValues(BaseModel):
    """Complete effective settings snapshot."""

    model_config = ConfigDict(extra="forbid")

    minimum_percentage: float = Field(ge=0, le=100)
    qualifying_class: str = Field(min_length=1, max_length=80)
    ocr_confidence_threshold: float = Field(ge=0, le=100)
    income_limit: int = Field(ge=0, le=1_000_000_000)
    appeal_window_days: int = Field(ge=1, le=3650)
    auto_approve_enabled: bool = True
    auto_reject_enabled: bool = True
    notifications: NotificationSettings
    mandatory_subjects: list[MandatorySubjectRule] = Field(default_factory=list)

    @field_validator("qualifying_class")
    @classmethod
    def tidy_qualifying_class(cls, value: str) -> str:
        return _required_text(value, "qualifying_class")


class SettingsPatch(BaseModel):
    """Partial settings update; omitted fields keep their current values."""

    model_config = ConfigDict(extra="forbid")

    minimum_percentage: float | None = Field(default=None, ge=0, le=100)
    qualifying_class: str | None = Field(default=None, min_length=1, max_length=80)
    ocr_confidence_threshold: float | None = Field(default=None, ge=0, le=100)
    income_limit: int | None = Field(default=None, ge=0, le=1_000_000_000)
    appeal_window_days: int | None = Field(default=None, ge=1, le=3650)
    auto_approve_enabled: bool | None = None
    auto_reject_enabled: bool | None = None
    notifications: NotificationSettingsPatch | None = None
    mandatory_subjects: list[MandatorySubjectRule] | None = None

    @model_validator(mode="before")
    @classmethod
    def normalize_aliases(cls, data: Any) -> Any:
        return _normalize_aliases(data)

    @field_validator("qualifying_class")
    @classmethod
    def tidy_qualifying_class(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _required_text(value, "qualifying_class")


class SettingsUpdate(SettingsPatch):
    """Admin settings update with a mandatory comment.

    Settings may be supplied at the top level alongside ``comment`` or nested
    under ``settings``.
    """

    comment: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def flatten_settings(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        normalized = dict(data)
        nested = normalized.pop("settings", None)
        if nested is not None:
            if not isinstance(nested, dict):
                raise ValueError("settings must be an object")
            for key, value in _normalize_aliases(nested).items():
                if key == "comment":
                    raise ValueError("comment must be supplied at the top level")
                if key in normalized:
                    raise ValueError(f"setting '{key}' was supplied twice")
                normalized[key] = value
        return _normalize_aliases(normalized)

    @field_validator("comment")
    @classmethod
    def tidy_comment(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("comment is required")
        return cleaned


class SettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version: int
    settings: SettingsValues
    updated_by_id: int | None = None
    updated_by_email: str | None = None
    updated_at: datetime


class SettingsVersionOut(BaseModel):
    version: int
    comment: str
    settings: SettingsValues
    changed_by_id: int | None = None
    changed_by_email: str | None = None
    created_at: datetime


class SettingsVersionsOut(BaseModel):
    versions: list[SettingsVersionOut]
