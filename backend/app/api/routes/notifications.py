from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.enums import Role
from app.models.notification import Notification
from app.models.user import User
from app.schemas.notification import (
    MarkAllReadOut,
    NotificationListOut,
    NotificationOut,
    NotificationPreferencesOut,
    NotificationPreferencesUpdate,
    UnreadCountOut,
)
from app.services.notifications import ensure_preferences, get_preferences

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


def _visible_filter(user: User):
    """Students only ever see their own rows; admins also see admin-role rows."""

    own = Notification.recipient_user_id == user.id
    if user.role == Role.admin.value:
        admin_role_rows = and_(
            Notification.recipient_user_id.is_(None),
            Notification.recipient_role == Role.admin.value,
        )
        return or_(own, admin_role_rows)
    return own


def _unread_count(db: Session, user: User) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(_visible_filter(user), Notification.is_read.is_(False))
        )
        or 0
    )


@router.get("", response_model=NotificationListOut)
def list_notifications(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    unread_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> NotificationListOut:
    conditions = [_visible_filter(user)]
    if unread_only:
        conditions.append(Notification.is_read.is_(False))
    total = (
        db.scalar(
            select(func.count()).select_from(Notification).where(*conditions)
        )
        or 0
    )
    rows = db.scalars(
        select(Notification)
        .where(*conditions)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return NotificationListOut(
        items=[NotificationOut.model_validate(row) for row in rows],
        total=total,
        unread=_unread_count(db, user),
    )


@router.get("/unread-count", response_model=UnreadCountOut)
def unread_count(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> UnreadCountOut:
    return UnreadCountOut(unread=_unread_count(db, user))


@router.post("/read-all", response_model=MarkAllReadOut)
@router.patch("/read-all", response_model=MarkAllReadOut)
def mark_all_read(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> MarkAllReadOut:
    result = db.execute(
        update(Notification)
        .where(_visible_filter(user), Notification.is_read.is_(False))
        .values(is_read=True)
        .execution_options(synchronize_session=False)
    )
    updated = result.rowcount or 0
    db.commit()
    return MarkAllReadOut(updated=updated, unread=_unread_count(db, user))


@router.post("/{notification_id}/read", response_model=NotificationOut)
@router.patch("/{notification_id}/read", response_model=NotificationOut)
def mark_notification_read(
    notification_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> NotificationOut:
    row = db.scalar(
        select(Notification).where(
            Notification.id == notification_id, _visible_filter(user)
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Notification not found.")
    if not row.is_read:
        row.is_read = True
        db.commit()
        db.refresh(row)
    return NotificationOut.model_validate(row)


def _preferences_out(
    prefs, user: User | None = None
) -> NotificationPreferencesOut:
    if prefs is None:
        return NotificationPreferencesOut(
            email_enabled=False,
            sms_enabled=False,
            whatsapp_enabled=False,
            email=user.email if user is not None else None,
            phone=None,
            whatsapp=None,
            contacts_confirmed=False,
            contacts_confirmed_at=None,
        )
    return NotificationPreferencesOut(
        email_enabled=prefs.email_enabled,
        sms_enabled=prefs.sms_enabled,
        whatsapp_enabled=prefs.whatsapp_enabled,
        email=prefs.email,
        phone=prefs.phone,
        whatsapp=prefs.whatsapp,
        contacts_confirmed=prefs.contacts_confirmed_at is not None,
        contacts_confirmed_at=prefs.contacts_confirmed_at,
    )


@router.get("/preferences", response_model=NotificationPreferencesOut)
def read_preferences(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> NotificationPreferencesOut:
    return _preferences_out(get_preferences(db, user), user)


@router.put("/preferences", response_model=NotificationPreferencesOut)
@router.patch("/preferences", response_model=NotificationPreferencesOut)
def update_preferences(
    payload: NotificationPreferencesUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> NotificationPreferencesOut:
    data = payload.model_dump(exclude_unset=True)
    prefs = ensure_preferences(db, user)
    changed_contact = False
    for field in ("email", "phone", "whatsapp"):
        if field in data and data[field] != getattr(prefs, field):
            setattr(prefs, field, data[field])
            changed_contact = True
    for field in ("email_enabled", "sms_enabled", "whatsapp_enabled"):
        if field in data and data[field] is not None:
            setattr(prefs, field, bool(data[field]))

    if payload.confirm_contacts:
        if not any((prefs.email, prefs.phone, prefs.whatsapp)):
            db.rollback()
            raise HTTPException(
                status_code=422,
                detail="Add an email address or phone number before confirming contacts.",
            )
        prefs.contacts_confirmed_at = datetime.now(timezone.utc)
    elif changed_contact:
        # A new contact value must be confirmed before external delivery resumes.
        prefs.contacts_confirmed_at = None

    missing: list[str] = []
    if prefs.email_enabled and not (prefs.email and prefs.contacts_confirmed_at):
        missing.append("email")
    if prefs.sms_enabled and not (prefs.phone and prefs.contacts_confirmed_at):
        missing.append("SMS")
    if prefs.whatsapp_enabled and not (
        prefs.whatsapp and prefs.contacts_confirmed_at
    ):
        missing.append("WhatsApp")
    if missing:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail=(
                "Confirm a contact in your profile before enabling "
                + ", ".join(missing)
                + "."
            ),
        )

    prefs.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(prefs)
    return _preferences_out(prefs)
