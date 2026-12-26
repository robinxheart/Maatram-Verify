"""One notification entry point: render, store in-app and dispatch opt-in channels.

``notify(event, application, ...)`` is the single place every notification is
created. In-app delivery is always on. Email, SMS and WhatsApp are delivered
only when the recipient opted in with a confirmed contact and a live provider is
configured; otherwise the safe console provider records a skipped outbox row.

No internal reason or admin comment may be passed here as a public reason. All
rendered text is Aadhaar-redacted before it reaches storage or the outbox.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings, rules
from app.models.application import Application
from app.models.base import utcnow
from app.models.enums import (
    ADMIN_NOTIFICATION_EVENTS,
    STUDENT_NOTIFICATION_EVENTS,
    CanonicalStatus,
    NotificationChannel,
    NotificationEvent,
    NotificationOutboxStatus,
    Role,
)
from app.models.notification import (
    Notification,
    NotificationOutbox,
    UserNotificationPreferences,
)
from app.models.status_history import ApplicationStatusHistory
from app.models.user import User
from app.services.notification_catalogue import RenderedMessage, render_event
from app.services.notification_providers import (
    DeliveryResult,
    InAppProvider,
    NotificationProvider,
    OutboundMessage,
    get_provider,
    provider_overrides,
)
from app.services.status import canonical_status, public_status_reason
from app.validators.aadhaar import redact_text

__all__ = [
    "appeal_deadline_days",
    "ensure_preferences",
    "get_preferences",
    "notify",
    "notify_status_change",
    "short_message_limit",
]

STATUS_EVENTS: dict[str, NotificationEvent] = {
    CanonicalStatus.submitted.value: NotificationEvent.submitted,
    CanonicalStatus.processing.value: NotificationEvent.verification_progress,
    CanonicalStatus.verified.value: NotificationEvent.verification_progress,
    CanonicalStatus.pending_admin_review.value: NotificationEvent.verification_progress,
    CanonicalStatus.correction_required.value: NotificationEvent.correction_requested,
    CanonicalStatus.reverification_pending.value: NotificationEvent.verification_progress,
    CanonicalStatus.approved.value: NotificationEvent.approved,
    CanonicalStatus.rejected.value: NotificationEvent.rejected,
}


def _notification_config() -> dict[str, Any]:
    value = rules().get("notifications") or {}
    return value if isinstance(value, dict) else {}


def appeal_deadline_days() -> int:
    return int(_notification_config()["appeal_deadline_days"])


def short_message_limit() -> int:
    return int(_notification_config().get("short_message_max_chars", 280))


def _clean_text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _safe_text(value: Any) -> str:
    """Collapse whitespace and mask every Aadhaar-shaped number."""

    return redact_text(_clean_text(value))


def _shorten(value: str, limit: int) -> str:
    limit = max(4, limit)
    if len(value) <= limit:
        return value
    return value[: limit - 3].rstrip() + "..."


def _format_deadline(value: date | datetime | str) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return _safe_text(value)


def _aware(value: datetime | None) -> datetime:
    current = value or utcnow()
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current


def get_preferences(
    db: Session, user: User
) -> UserNotificationPreferences | None:
    return db.scalar(
        select(UserNotificationPreferences).where(
            UserNotificationPreferences.user_id == user.id
        )
    )


def ensure_preferences(db: Session, user: User) -> UserNotificationPreferences:
    prefs = get_preferences(db, user)
    if prefs is None:
        prefs = UserNotificationPreferences(user_id=user.id, email=user.email)
        db.add(prefs)
        db.flush()
    return prefs


def _eligible_external_channels(
    prefs: UserNotificationPreferences | None,
) -> list[tuple[str, str]]:
    """External delivery requires opt-in AND a confirmed contact value."""

    if prefs is None or prefs.contacts_confirmed_at is None:
        return []
    channels: list[tuple[str, str]] = []
    if prefs.email_enabled and prefs.email:
        channels.append((NotificationChannel.email.value, prefs.email))
    if prefs.sms_enabled and prefs.phone:
        channels.append((NotificationChannel.sms.value, prefs.phone))
    if prefs.whatsapp_enabled and prefs.whatsapp:
        channels.append((NotificationChannel.whatsapp.value, prefs.whatsapp))
    return channels


def _send(
    provider: NotificationProvider, message: OutboundMessage
) -> DeliveryResult:
    try:
        result = provider.send(message)
    except Exception as exc:  # noqa: BLE001 - delivery failures belong in the outbox
        return DeliveryResult(
            status=NotificationOutboxStatus.failed.value,
            error=redact_text(
                f"Notification delivery failed: {exc.__class__.__name__}"
            )[:500],
        )
    status = str(getattr(result, "status", "")).lower()
    if status not in {item.value for item in NotificationOutboxStatus}:
        status = NotificationOutboxStatus.failed.value
    error = getattr(result, "error", None)
    safe_error = redact_text(str(error))[:500] if error else None
    return DeliveryResult(status=status, error=safe_error)


def _record_outbox(
    db: Session,
    *,
    notification_id: int | None,
    channel: str,
    recipient: str,
    payload: dict[str, Any],
    result: DeliveryResult,
    now: datetime,
) -> NotificationOutbox:
    skipped = result.status == NotificationOutboxStatus.skipped.value
    row = NotificationOutbox(
        notification_id=notification_id,
        channel=channel,
        recipient=recipient,
        payload=payload,
        status=result.status,
        attempts=0 if skipped else 1,
        error=result.error,
        created_at=now,
        updated_at=now,
        sent_at=now if result.status == NotificationOutboxStatus.sent.value else None,
    )
    db.add(row)
    return row


def _in_app_payload(
    event: NotificationEvent, rendered: RenderedMessage
) -> dict[str, Any]:
    return {
        "event": event.value,
        "title_en": rendered.title_en,
        "title_ta": rendered.title_ta,
        "body_en": rendered.message_en,
        "body_ta": rendered.message_ta,
    }


def _external_payload(
    event: NotificationEvent,
    channel: str,
    rendered: RenderedMessage,
) -> dict[str, Any]:
    if channel == NotificationChannel.email.value:
        return {
            "event": event.value,
            "subject": rendered.title_en,
            "body": rendered.message_en,
            "subject_ta": rendered.title_ta,
            "body_ta": rendered.message_ta,
        }
    # Short channels carry only fixed event wording. No marks, document
    # details, public reason or Aadhaar number is included.
    return {
        "event": event.value,
        "body": rendered.short_en,
        "body_ta": rendered.short_ta,
    }


def _emit_for_user(
    db: Session,
    *,
    user: User,
    event: NotificationEvent,
    application: Application | None,
    rendered: RenderedMessage,
    now: datetime,
    providers: dict[str, NotificationProvider],
    settings: Settings,
    transport: httpx.BaseTransport | None,
) -> Notification:
    notification = Notification(
        recipient_user_id=user.id,
        recipient_role=user.role,
        event_type=event.value,
        title_en=rendered.title_en,
        title_ta=rendered.title_ta,
        message_en=rendered.message_en,
        message_ta=rendered.message_ta,
        application_id=application.id if application is not None else None,
        is_read=False,
        created_at=now,
    )
    db.add(notification)
    db.flush()

    in_app = providers.get(NotificationChannel.in_app.value) or InAppProvider()
    in_app_message = OutboundMessage(
        channel=NotificationChannel.in_app.value,
        recipient=user.email,
        payload=_in_app_payload(event, rendered),
    )
    _record_outbox(
        db,
        notification_id=notification.id,
        channel=NotificationChannel.in_app.value,
        recipient=user.email,
        payload=in_app_message.payload,
        result=_send(in_app, in_app_message),
        now=now,
    )

    for channel, recipient in _eligible_external_channels(
        get_preferences(db, user)
    ):
        payload = _external_payload(event, channel, rendered)
        provider = providers.get(channel) or get_provider(
            channel, settings, transport=transport
        )
        message = OutboundMessage(
            channel=channel, recipient=recipient, payload=payload
        )
        _record_outbox(
            db,
            notification_id=notification.id,
            channel=channel,
            recipient=recipient,
            payload=payload,
            result=_send(provider, message),
            now=now,
        )
    return notification


def _emit_for_role(
    db: Session,
    *,
    role: Role,
    event: NotificationEvent,
    application: Application | None,
    rendered: RenderedMessage,
    now: datetime,
    providers: dict[str, NotificationProvider],
) -> Notification:
    """Fallback for admin events when no active admin user exists yet."""

    notification = Notification(
        recipient_user_id=None,
        recipient_role=role.value,
        event_type=event.value,
        title_en=rendered.title_en,
        title_ta=rendered.title_ta,
        message_en=rendered.message_en,
        message_ta=rendered.message_ta,
        application_id=application.id if application is not None else None,
        is_read=False,
        created_at=now,
    )
    db.add(notification)
    db.flush()
    payload = _in_app_payload(event, rendered)
    provider = providers.get(NotificationChannel.in_app.value) or InAppProvider()
    message = OutboundMessage(
        channel=NotificationChannel.in_app.value,
        recipient=f"role:{role.value}",
        payload=payload,
    )
    _record_outbox(
        db,
        notification_id=notification.id,
        channel=NotificationChannel.in_app.value,
        recipient=f"role:{role.value}",
        payload=payload,
        result=_send(provider, message),
        now=now,
    )
    return notification


def notify(
    event: NotificationEvent | str,
    application: Application | None = None,
    *,
    db: Session,
    recipient: User | None = None,
    public_reason: str | None = None,
    appeal_deadline: date | datetime | str | None = None,
    providers: Mapping[str, NotificationProvider] | None = None,
    settings: Settings | None = None,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
) -> list[Notification]:
    """Create notification row(s), in-app outbox and any opted-in external rows."""

    key = NotificationEvent(event)
    current = _aware(now)
    reference = _safe_text(application.reference) if application is not None else ""

    reason = _safe_text(public_reason) if public_reason else ""
    if key == NotificationEvent.rejected:
        if not reason:
            reason = public_status_reason(CanonicalStatus.rejected, None)
        deadline = (
            appeal_deadline
            if appeal_deadline is not None
            else current + timedelta(days=appeal_deadline_days())
        )
        deadline_text = _format_deadline(deadline)
    else:
        deadline_text = ""

    rendered = render_event(
        key,
        reference=reference,
        public_reason=reason[:300],
        appeal_deadline=deadline_text,
    )
    short_limit = short_message_limit()
    rendered = RenderedMessage(
        title_en=_safe_text(rendered.title_en),
        title_ta=_safe_text(rendered.title_ta),
        message_en=_safe_text(rendered.message_en),
        message_ta=_safe_text(rendered.message_ta),
        short_en=_shorten(_safe_text(rendered.short_en), short_limit),
        short_ta=_shorten(_safe_text(rendered.short_ta), short_limit),
    )

    overrides = provider_overrides(providers)
    resolved_settings = settings or get_settings()

    if key in STUDENT_NOTIFICATION_EVENTS:
        target = recipient
        if target is None and application is not None:
            target = db.get(User, application.student_id)
        if target is None:
            raise ValueError(
                "Student notifications need an application student or an explicit recipient."
            )
        return [
            _emit_for_user(
                db,
                user=target,
                event=key,
                application=application,
                rendered=rendered,
                now=current,
                providers=overrides,
                settings=resolved_settings,
                transport=transport,
            )
        ]

    if key in ADMIN_NOTIFICATION_EVENTS:
        admins = list(
            db.scalars(
                select(User)
                .where(User.role == Role.admin.value, User.is_active.is_(True))
                .order_by(User.id)
            )
        )
        if (
            recipient is not None
            and recipient.role == Role.admin.value
            and recipient.is_active
            and all(admin.id != recipient.id for admin in admins)
        ):
            admins.append(recipient)
        if not admins:
            return [
                _emit_for_role(
                    db,
                    role=Role.admin,
                    event=key,
                    application=application,
                    rendered=rendered,
                    now=current,
                    providers=overrides,
                )
            ]
        return [
            _emit_for_user(
                db,
                user=admin,
                event=key,
                application=application,
                rendered=rendered,
                now=current,
                providers=overrides,
                settings=resolved_settings,
                transport=transport,
            )
            for admin in admins
        ]

    raise ValueError(f"Unsupported notification event: {key!r}")


def notify_status_change(
    db: Session,
    application: Application,
    *,
    history: ApplicationStatusHistory | None = None,
    to_status: str | CanonicalStatus | None = None,
    public_reason: str | None = None,
    appeal_deadline: date | datetime | str | None = None,
    providers: Mapping[str, NotificationProvider] | None = None,
    settings: Settings | None = None,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
) -> list[Notification]:
    """Emit the student-safe notification for a status transition.

    Only ``history.public_reason`` (or an explicit public reason) is considered;
    the internal ``history.reason`` is never read. Appeal status changes are
    ignored here because appeal events are not wired yet.
    """

    raw_status = to_status
    if raw_status is None and history is not None:
        raw_status = history.to_status
    if raw_status is None:
        return []
    try:
        canonical = canonical_status(raw_status)
    except ValueError:
        return []
    if canonical == CanonicalStatus.appeal_pending.value:
        return []
    event = STATUS_EVENTS.get(canonical)
    if event is None:
        return []

    history_public = getattr(history, "public_reason", None)
    effective_public = public_reason if public_reason is not None else history_public
    safe_reason: str | None = None
    if event == NotificationEvent.rejected:
        safe_reason = public_status_reason(canonical, effective_public)
    elif canonical == CanonicalStatus.correction_required.value:
        safe_reason = public_status_reason(canonical, effective_public)

    return notify(
        event,
        application,
        db=db,
        public_reason=safe_reason,
        appeal_deadline=appeal_deadline,
        providers=providers,
        settings=settings,
        transport=transport,
        now=now,
    )
