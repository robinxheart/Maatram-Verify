from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.enums import Role
from app.models.user import User
from app.schemas.settings import (
    SettingsOut,
    SettingsUpdate,
    SettingsVersionsOut,
)
from app.services.audit import write_audit
from app.services.settings import (
    NoSettingsChangeError,
    SettingsValidationError,
    get_current_settings,
    list_settings_versions,
    update_settings,
)

router = APIRouter(prefix="/api/admin/settings", tags=["settings"])


def require_settings_admin(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> User:
    """Admin-only guard that audits authenticated non-admin attempts."""

    if user.role != Role.admin.value:
        write_audit(
            db,
            action="settings.access_denied",
            entity_type="settings",
            actor_id=user.id,
            actor_email=user.email,
            detail={
                "method": request.method,
                "path": request.url.path,
                "role": user.role,
            },
            request=request,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required.",
        )
    return user


@router.get("", response_model=SettingsOut)
def read_settings(
    db: Session = Depends(get_db),
    _: User = Depends(require_settings_admin),
) -> dict[str, Any]:
    return get_current_settings(db)


@router.get("/versions", response_model=SettingsVersionsOut)
def read_settings_versions(
    db: Session = Depends(get_db),
    _: User = Depends(require_settings_admin),
) -> dict[str, Any]:
    return list_settings_versions(db)


def _apply_update(
    payload: SettingsUpdate,
    request: Request,
    db: Session,
    admin: User,
) -> dict[str, Any]:
    try:
        return update_settings(db, payload, admin, request=request)
    except NoSettingsChangeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SettingsValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("", response_model=SettingsOut)
def update_settings_endpoint(
    payload: SettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_settings_admin),
) -> dict[str, Any]:
    return _apply_update(payload, request, db, admin)


@router.patch("", response_model=SettingsOut)
def patch_settings_endpoint(
    payload: SettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_settings_admin),
) -> dict[str, Any]:
    return _apply_update(payload, request, db, admin)
