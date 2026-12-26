"""Deterministic Phase 4D helpers for corrections, reverification and appeals.

Appeal deadlines come from the DB-backed ``appeal_window_days`` setting. Only
rows and timestamps are inspected here; no sensitive document content is read.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import rules
from app.models.appeal import Appeal
from app.models.application import Application
from app.models.base import utcnow
from app.models.decision import ApplicationDecision
from app.models.document import Document
from app.models.enums import AppealStatus, CanonicalStatus, RunStatus
from app.models.status_history import ApplicationStatusHistory
from app.models.validation import ValidationRun
from app.services.status import canonical_status

EDITABLE_STATUSES: frozenset[str] = frozenset(
    {
        CanonicalStatus.submitted.value,
        CanonicalStatus.processing.value,
        CanonicalStatus.verified.value,
        CanonicalStatus.pending_admin_review.value,
        CanonicalStatus.correction_required.value,
        CanonicalStatus.reverification_pending.value,
    }
)
REVERIFICATION_STATUSES: frozenset[str] = EDITABLE_STATUSES


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def appeal_window_days(settings: dict[str, Any] | None = None) -> int:
    if settings is None or "appeal_window_days" not in settings:
        return int(rules()["notifications"]["appeal_deadline_days"])
    return int(settings["appeal_window_days"])


def _is_appeal_decision(decision: ApplicationDecision) -> bool:
    trace = decision.rule_trace or []
    if trace and isinstance(trace[0], dict):
        if trace[0].get("rule_id") == "appeal_decision":
            return True
    return any(
        isinstance(entry, dict) and entry.get("rule_id") == "appeal_decision"
        for entry in trace
    )


def latest_rejection_cycle(
    db: Session, application: Application
) -> tuple[datetime | None, int | None]:
    """Return the rejection time and decision id for the current appeal cycle.

    A rejection that resulted from deciding an appeal does not open a fresh
    appeal window, so transitions out of ``APPEAL PENDING`` are ignored here.
    """

    rejected_at: datetime | None = None
    histories = db.scalars(
        select(ApplicationStatusHistory)
        .where(ApplicationStatusHistory.application_id == application.id)
        .order_by(ApplicationStatusHistory.id.desc())
    ).all()
    for row in histories:
        try:
            target = canonical_status(row.to_status)
        except ValueError:
            continue
        if target != CanonicalStatus.rejected.value:
            continue
        if row.from_status:
            try:
                source = canonical_status(row.from_status)
            except ValueError:
                source = None
            if source == CanonicalStatus.appeal_pending.value:
                continue
        rejected_at = as_utc(row.created_at)
        break

    decisions = db.scalars(
        select(ApplicationDecision)
        .where(
            ApplicationDecision.application_id == application.id,
            ApplicationDecision.outcome == CanonicalStatus.rejected.value,
        )
        .order_by(ApplicationDecision.id.desc())
    ).all()
    original_rejection = next(
        (decision for decision in decisions if not _is_appeal_decision(decision)),
        None,
    )
    if rejected_at is None and original_rejection is not None:
        rejected_at = as_utc(original_rejection.created_at)
    if rejected_at is None:
        try:
            if canonical_status(application.status) == CanonicalStatus.rejected.value:
                rejected_at = as_utc(application.updated_at or utcnow())
        except ValueError:
            pass
    return rejected_at, (original_rejection.id if original_rejection is not None else None)


def appeals_for_application(db: Session, application_id: int) -> list[Appeal]:
    return list(
        db.scalars(
            select(Appeal)
            .where(Appeal.application_id == application_id)
            .order_by(Appeal.id.desc())
        )
    )


def current_appeal_deadline(
    db: Session,
    application: Application,
    settings: dict[str, Any] | None = None,
) -> datetime | None:
    """Deadline shown to the student, frozen on the first appeal row if filed."""

    try:
        status = canonical_status(application.status)
    except ValueError:
        return None
    if status not in (
        CanonicalStatus.rejected.value,
        CanonicalStatus.appeal_pending.value,
    ):
        return None
    rejected_at, rejection_decision_id = latest_rejection_cycle(db, application)
    appeals = appeals_for_application(db, application.id)
    if rejection_decision_id is not None:
        for appeal in appeals:
            if appeal.rejection_decision_id == rejection_decision_id:
                return as_utc(appeal.deadline)
    if status == CanonicalStatus.appeal_pending.value:
        pending = next(
            (appeal for appeal in appeals if appeal.status == "pending"), None
        )
        if pending is not None:
            return as_utc(pending.deadline)
    if rejected_at is None:
        return None
    return rejected_at + timedelta(days=appeal_window_days(settings))


def current_cycle_appeal(db: Session, application: Application) -> Appeal | None:
    _, rejection_decision_id = latest_rejection_cycle(db, application)
    return existing_appeal_for_cycle(db, application, rejection_decision_id)


def appeal_window_state(
    db: Session,
    application: Application,
    settings: dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> tuple[bool, datetime | None]:
    deadline = current_appeal_deadline(db, application, settings)
    if deadline is None:
        return False, None
    if current_cycle_appeal(db, application) is not None:
        return False, deadline
    current = as_utc(now) or utcnow()
    return current <= deadline, deadline


def existing_appeal_for_cycle(
    db: Session, application: Application, rejection_decision_id: int | None
) -> Appeal | None:
    statement = select(Appeal).where(Appeal.application_id == application.id)
    if rejection_decision_id is not None:
        statement = statement.where(
            Appeal.rejection_decision_id == rejection_decision_id
        )
    else:
        statement = statement.where(Appeal.rejection_decision_id.is_(None))
    return db.scalar(statement.order_by(Appeal.id.desc()).limit(1))


def active_run(db: Session, application_id: int) -> ValidationRun | None:
    return db.scalar(
        select(ValidationRun)
        .where(
            ValidationRun.application_id == application_id,
            ValidationRun.status.in_(
                [RunStatus.pending.value, RunStatus.running.value]
            ),
        )
        .order_by(ValidationRun.id.desc())
        .limit(1)
    )


def edit_block_reason(
    db: Session,
    application: Application,
    settings: dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> str | None:
    status = canonical_status(application.status)
    if status in (
        CanonicalStatus.approved.value,
        CanonicalStatus.appeal_pending.value,
    ):
        return "This application can no longer be edited."
    if status == CanonicalStatus.rejected.value:
        within, _ = appeal_window_state(db, application, settings, now=now)
        if not within:
            if current_cycle_appeal(db, application) is not None:
                return (
                    "This application has already been decided. "
                    "Only an admin can reopen it."
                )
            return (
                "The appeal window has closed. Only an admin can reopen this application."
            )
    elif status not in EDITABLE_STATUSES:
        return f"This application cannot be edited in its current status ({status})."
    if active_run(db, application.id) is not None:
        return "Checks are already running on this application."
    return None


def reverification_block_reason(
    db: Session,
    application: Application,
    settings: dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> str | None:
    status = canonical_status(application.status)
    if status in (
        CanonicalStatus.approved.value,
        CanonicalStatus.appeal_pending.value,
    ):
        return "This application can no longer be re-checked."
    if status == CanonicalStatus.rejected.value:
        within, _ = appeal_window_state(db, application, settings, now=now)
        if not within:
            if current_cycle_appeal(db, application) is not None:
                return (
                    "This application has already been decided. "
                    "Only an admin can reopen it."
                )
            return (
                "The appeal window has closed. Only an admin can reopen this application."
            )
    elif status not in REVERIFICATION_STATUSES:
        return f"Re-verification is not available in the current status ({status})."
    if active_run(db, application.id) is not None:
        return "Checks are already running on this application."
    return None


def document_ids_for_application(
    db: Session, application_id: int, ids: list[int]
) -> list[int]:
    cleaned: list[int] = []
    for item in ids:
        if item not in cleaned:
            cleaned.append(item)
    if not cleaned:
        return []
    existing = set(
        db.scalars(
            select(Document.id).where(
                Document.application_id == application_id,
                Document.id.in_(cleaned),
            )
        ).all()
    )
    if len(existing) != len(cleaned):
        raise ValueError("One or more attached documents were not found on this application.")
    return cleaned
