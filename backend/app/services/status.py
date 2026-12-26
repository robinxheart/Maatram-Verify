"""Canonical application statuses, the transition state machine and the one
function every status change goes through.

Stored legacy values are never rewritten by this module: :func:`canonical_status`
maps them for new code, API responses and the UI. Transitions write canonical
values and append an :class:`ApplicationStatusHistory` row.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from app.models.application import Application
from app.models.enums import CanonicalStatus
from app.models.status_history import ApplicationStatusHistory

__all__ = [
    "ALLOWED_TRANSITIONS",
    "CanonicalStatus",
    "DEFAULT_PUBLIC_REASONS",
    "IllegalStatusTransition",
    "LEGACY_STATUS_ALIASES",
    "allowed_transitions",
    "canonical_status",
    "change_status",
    "public_status_reason",
    "status_filter_values",
]


LEGACY_STATUS_ALIASES: dict[str, CanonicalStatus] = {
    "draft": CanonicalStatus.submitted,
    "submitted": CanonicalStatus.submitted,
    "processing": CanonicalStatus.processing,
    "needs_review": CanonicalStatus.pending_admin_review,
    "verified": CanonicalStatus.verified,
    "approved": CanonicalStatus.approved,
    "rejected": CanonicalStatus.rejected,
}

_CANONICAL_BY_VALUE = {status.value: status for status in CanonicalStatus}

ALLOWED_TRANSITIONS: dict[CanonicalStatus | None, frozenset[CanonicalStatus]] = {
    None: frozenset({CanonicalStatus.submitted}),
    CanonicalStatus.submitted: frozenset(
        {CanonicalStatus.processing, CanonicalStatus.reverification_pending}
    ),
    CanonicalStatus.processing: frozenset(
        {
            CanonicalStatus.verified,
            CanonicalStatus.approved,
            CanonicalStatus.pending_admin_review,
            CanonicalStatus.rejected,
            CanonicalStatus.correction_required,
            CanonicalStatus.reverification_pending,
        }
    ),
    CanonicalStatus.pending_admin_review: frozenset(
        {
            CanonicalStatus.approved,
            CanonicalStatus.rejected,
            CanonicalStatus.correction_required,
            CanonicalStatus.processing,
            CanonicalStatus.reverification_pending,
        }
    ),
    CanonicalStatus.verified: frozenset(
        {
            CanonicalStatus.approved,
            CanonicalStatus.rejected,
            CanonicalStatus.correction_required,
            CanonicalStatus.processing,
            CanonicalStatus.reverification_pending,
        }
    ),
    CanonicalStatus.correction_required: frozenset(
        {CanonicalStatus.reverification_pending}
    ),
    CanonicalStatus.reverification_pending: frozenset(
        {CanonicalStatus.processing}
    ),
    CanonicalStatus.rejected: frozenset(
        {CanonicalStatus.appeal_pending, CanonicalStatus.reverification_pending}
    ),
    CanonicalStatus.appeal_pending: frozenset(
        {CanonicalStatus.approved, CanonicalStatus.rejected}
    ),
    CanonicalStatus.approved: frozenset(),
}


class IllegalStatusTransition(ValueError):
    """Raised when a status change is not allowed by the state machine."""

    def __init__(self, from_status: str | None, to_status: str) -> None:
        self.from_status = from_status
        self.to_status = to_status
        super().__init__(
            f"Cannot change application status from {from_status or 'NONE'} to {to_status}."
        )


def canonical_status(value: str | CanonicalStatus | Enum) -> str:
    """Return the canonical uppercase status for a stored or submitted value."""

    if isinstance(value, CanonicalStatus):
        return value.value
    if isinstance(value, Enum):
        value = str(value.value)
    if not isinstance(value, str):
        raise ValueError(f"Unknown application status: {value!r}")
    cleaned = value.strip()
    if cleaned in _CANONICAL_BY_VALUE:
        return _CANONICAL_BY_VALUE[cleaned].value
    lowered = cleaned.lower()
    if lowered in LEGACY_STATUS_ALIASES:
        return LEGACY_STATUS_ALIASES[lowered].value
    upper = cleaned.upper()
    if upper in _CANONICAL_BY_VALUE:
        return _CANONICAL_BY_VALUE[upper].value
    raise ValueError(f"Unknown application status: {value!r}")


def allowed_transitions(status: str | CanonicalStatus | None) -> frozenset[CanonicalStatus]:
    """Return the allowed next statuses for ``status``."""

    if status is None:
        current = None
    else:
        current = CanonicalStatus(canonical_status(status))
    return ALLOWED_TRANSITIONS.get(current, frozenset())


def status_filter_values(value: str) -> set[str]:
    """All stored spellings a status filter should match (canonical + legacy)."""

    cleaned = (value or "").strip()
    try:
        target = CanonicalStatus(canonical_status(cleaned))
    except ValueError:
        return {cleaned}
    values = {target.value}
    values.update(
        alias for alias, canonical in LEGACY_STATUS_ALIASES.items() if canonical == target
    )
    return values


def _actor_fields(actor: Any) -> tuple[str, str]:
    if actor is None or actor == "system":
        return "system", "system"
    user_id = getattr(actor, "id", None)
    role = getattr(actor, "role", None)
    if user_id is None:
        text = str(actor).strip() or "system"
        return text, str(role or "system")
    return str(user_id), str(role or "system")


def _plain_reason(reason: str | None) -> str:
    cleaned = " ".join(str(reason or "").split())
    return cleaned[:500] if cleaned else "Status updated."


DEFAULT_PUBLIC_REASONS: dict[str, str] = {
    CanonicalStatus.submitted.value: "Your application was submitted",
    CanonicalStatus.processing.value: "Your documents are being checked",
    CanonicalStatus.verified.value: "Your application checks are complete",
    CanonicalStatus.approved.value: "Your application was approved",
    CanonicalStatus.rejected.value: "Your application was rejected",
    CanonicalStatus.correction_required.value: "Your application needs a correction",
    CanonicalStatus.reverification_pending.value: (
        "Your application is waiting to be re-checked"
    ),
    CanonicalStatus.pending_admin_review.value: (
        "Your application needs additional verification"
    ),
    CanonicalStatus.appeal_pending.value: "Your appeal is waiting for review",
}


def _clean_public_reason(public_reason: str | None) -> str | None:
    if public_reason is None:
        return None
    cleaned = " ".join(str(public_reason).split())
    return cleaned[:500] if cleaned else None


def public_status_reason(
    status: str | CanonicalStatus, public_reason: str | None = None
) -> str:
    """Student-safe reason: stored public_reason or a generic per-status text.

    The internal ``reason`` is never consulted here.
    """

    cleaned = _clean_public_reason(public_reason)
    if cleaned:
        return cleaned
    try:
        canonical = canonical_status(status)
    except ValueError:
        return "Your application status was updated"
    return DEFAULT_PUBLIC_REASONS.get(
        canonical, "Your application status was updated"
    )


def change_status(
    application: Application,
    new_status: str | CanonicalStatus,
    actor: Any,
    reason: str,
    public_reason: str | None = None,
    *,
    force: bool = False,
) -> ApplicationStatusHistory | None:
    """Change ``application.status`` through the state machine and record history.

    ``reason`` is internal (admin-only). ``public_reason`` is optional and must
    be supplied explicitly; it is never copied from ``reason``. Same-status
    calls are idempotent no-ops. ``force`` is reserved for demo reset and
    seeding tooling and bypasses the state machine only.
    """

    target = CanonicalStatus(canonical_status(new_status))
    raw_current = getattr(application, "status", None)
    current = (
        None
        if raw_current in (None, "")
        else CanonicalStatus(canonical_status(raw_current))
    )
    if current == target:
        return None
    if not force and target not in ALLOWED_TRANSITIONS.get(current, frozenset()):
        raise IllegalStatusTransition(
            current.value if current is not None else None, target.value
        )

    application.status = target.value
    changed_by, role_label = _actor_fields(actor)
    values: dict[str, Any] = {
        "from_status": current.value if current is not None else None,
        "to_status": target.value,
        "changed_by": changed_by,
        "role_label": role_label,
        "reason": _plain_reason(reason),
        "public_reason": _clean_public_reason(public_reason),
    }
    if getattr(application, "id", None) is not None:
        values["application_id"] = application.id
    entry = ApplicationStatusHistory(**values)
    application.status_history.append(entry)
    return entry
