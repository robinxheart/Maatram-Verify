from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.services.redaction import redact_value


class _NotificationOutput(BaseModel):
    """Notification responses never expose an Aadhaar-shaped number."""

    @field_validator("*", mode="after")
    @classmethod
    def _redact_aadhaar_shaped_values(cls, value: Any) -> Any:
        if isinstance(value, (str, dict, list, tuple)):
            return redact_value(value)
        return value


class NotificationOut(_NotificationOutput):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_type: str
    title_en: str
    title_ta: str
    message_en: str
    message_ta: str
    application_id: int | None = None
    is_read: bool
    created_at: datetime


class NotificationListOut(_NotificationOutput):
    items: list[NotificationOut] = Field(default_factory=list)
    total: int
    unread: int


class UnreadCountOut(_NotificationOutput):
    unread: int


class MarkAllReadOut(_NotificationOutput):
    updated: int
    unread: int = 0


class NotificationPreferencesUpdate(BaseModel):
    email_enabled: bool | None = None
    sms_enabled: bool | None = None
    whatsapp_enabled: bool | None = None
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=32)
    whatsapp: str | None = Field(default=None, max_length=32)
    confirm_contacts: bool = False

    @field_validator("email", mode="before")
    @classmethod
    def _blank_email(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("phone", "whatsapp", mode="before")
    @classmethod
    def _blank_phone(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("phone", "whatsapp")
    @classmethod
    def _valid_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        digits = re.sub(r"\D", "", cleaned)
        if not 7 <= len(digits) <= 15:
            raise ValueError("enter a phone number with 7 to 15 digits")
        if not re.fullmatch(r"\+?[0-9\s\-()]+", cleaned):
            raise ValueError("enter a valid phone number")
        return cleaned


class NotificationPreferencesOut(_NotificationOutput):
    email_enabled: bool
    sms_enabled: bool
    whatsapp_enabled: bool
    email: str | None = None
    phone: str | None = None
    whatsapp: str | None = None
    contacts_confirmed: bool = False
    contacts_confirmed_at: datetime | None = None
