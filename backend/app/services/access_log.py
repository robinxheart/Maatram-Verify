"""Append-only access history for stored documents.

Every action records a sanitized snapshot of the actor, document and request
metadata. Snapshots never include document contents, and any Aadhaar-shaped
number that reaches a name, email or filename is masked to its last four
digits before it is stored.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.models.access_log import DocumentAccessLog
from app.models.base import utcnow
from app.models.document import Document
from app.models.user import User
from app.services.storage import safe_filename
from app.validators.aadhaar import redact_text


class AccessAction(str, Enum):
    preview = "preview"
    view = "view"
    download = "download"
    replace = "replace"
    correct_value = "correct-value"
    delete = "delete"
    denied = "denied"


ACCESS_ACTIONS: tuple[str, ...] = tuple(action.value for action in AccessAction)
ACCESS_ACTION_SET = frozenset(ACCESS_ACTIONS)


def sanitize_snapshot(value: Any, *, limit: int = 255) -> str | None:
    """Collapse whitespace, mask Aadhaar-shaped numbers and truncate."""

    if value is None:
        return None
    cleaned = re.sub(r"[\x00-\x1f\x7f]", " ", str(value))
    cleaned = redact_text(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    return cleaned[:limit]


def sanitize_snapshot_filename(value: str | None) -> str | None:
    if not value:
        return None
    return sanitize_snapshot(safe_filename(value), limit=255)


def log_document_access(
    db: Session,
    *,
    action: str | AccessAction,
    user: User | None = None,
    user_id: int | None = None,
    user_role: str | None = None,
    user_name: str | None = None,
    user_email: str | None = None,
    document: Document | None = None,
    document_id: int | None = None,
    application_id: int | None = None,
    filename: str | None = None,
    request: Request | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
    commit: bool = True,
) -> DocumentAccessLog:
    """Insert one sanitized access-log row and flush/commit it."""

    resolved_action = action.value if isinstance(action, AccessAction) else str(action)
    if resolved_action not in ACCESS_ACTION_SET:
        raise ValueError(f"Unsupported document access action: {resolved_action!r}")

    if user is not None:
        user_id = user.id
        user_role = user.role
        user_name = user.full_name
        user_email = user.email
    if user_id is None and not user_role:
        user_role = "anonymous"

    if document is not None:
        document_id = document.id
        application_id = document.application_id
        filename = document.original_filename

    if request is not None:
        if request.client is not None:
            ip = request.client.host
        user_agent = request.headers.get("user-agent") or user_agent

    entry = DocumentAccessLog(
        user_id=user_id,
        user_role=sanitize_snapshot(user_role, limit=20),
        user_name=sanitize_snapshot(user_name, limit=160),
        user_email=sanitize_snapshot(user_email, limit=255),
        document_id=document_id,
        application_id=application_id,
        action=resolved_action,
        filename=sanitize_snapshot_filename(filename),
        ip=sanitize_snapshot(ip, limit=64),
        user_agent=sanitize_snapshot(user_agent, limit=255),
        created_at=utcnow(),
    )
    db.add(entry)
    if commit:
        db.commit()
        db.refresh(entry)
    else:
        db.flush()
    return entry


def log_denied_access(
    db: Session,
    *,
    request: Request | None = None,
    user: User | None = None,
    document: Document | None = None,
    document_id: int | None = None,
    application_id: int | None = None,
    filename: str | None = None,
) -> DocumentAccessLog:
    """Persist a denied attempt before the caller raises 401/403.

    The row is committed immediately so a route that raises does not roll it
    back when its request-scoped session closes.
    """

    return log_document_access(
        db,
        action=AccessAction.denied,
        user=user,
        document=document,
        document_id=document_id,
        application_id=application_id,
        filename=filename,
        request=request,
        commit=True,
    )
