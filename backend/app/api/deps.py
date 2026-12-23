from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import decode_token
from app.db.session import get_db
from app.models.application import Application
from app.models.enums import Role
from app.models.user import User
from app.services.access_log import log_denied_access

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


def _unauthorized(detail: str = "Sign in to continue.") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


@dataclass(slots=True)
class OptionalAuth:
    user: User | None = None
    error: HTTPException | None = None


def _resolve_auth(token: str | None, db: Session) -> OptionalAuth:
    if not token:
        return OptionalAuth(error=_unauthorized())
    try:
        payload = decode_token(token)
    except ValueError:
        return OptionalAuth(error=_unauthorized("Your session expired. Sign in again."))
    subject = payload.get("sub")
    if not subject:
        return OptionalAuth(error=_unauthorized())
    try:
        user_id = int(subject)
    except (TypeError, ValueError):
        return OptionalAuth(error=_unauthorized())
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return OptionalAuth(error=_unauthorized("This account is not active."))
    return OptionalAuth(user=user)


def get_optional_auth(
    token: str | None = Depends(oauth2_scheme), db: Session = Depends(get_db)
) -> OptionalAuth:
    """Resolve a bearer token without raising, so routes can log denied reads."""

    return _resolve_auth(token, db)


def get_current_user(
    token: str | None = Depends(oauth2_scheme), db: Session = Depends(get_db)
) -> User:
    auth = _resolve_auth(token, db)
    if auth.user is None:
        raise auth.error or _unauthorized()
    return auth.user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != Role.admin.value:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    return user


def get_application_for_user(
    application_id: int,
    db: Session,
    user: User,
    request: Request | None = None,
) -> Application:
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    if user.role != Role.admin.value and application.student_id != user.id:
        if request is not None:
            log_denied_access(
                db,
                request=request,
                user=user,
                application_id=application.id,
            )
        raise HTTPException(status_code=403, detail="This application belongs to another student.")
    return application


def require_application_access(
    application_id: int,
    db: Session,
    request: Request,
    auth: OptionalAuth,
) -> tuple[User, Application]:
    """Resolve an application for the caller, committing denied rows first."""

    if auth.user is None:
        log_denied_access(db, request=request, application_id=application_id)
        if auth.error is not None:
            raise auth.error
        raise _unauthorized()
    user = auth.user
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    if user.role != Role.admin.value and application.student_id != user.id:
        log_denied_access(
            db,
            request=request,
            user=user,
            application_id=application.id,
        )
        raise HTTPException(status_code=403, detail="This application belongs to another student.")
    return user, application


def owned_application(
    application_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Application:
    return get_application_for_user(application_id, db, user)


def admin_owned_application(
    application_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
) -> Application:
    return get_application_for_user(application_id, db, user)


def list_students(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.role == Role.student.value)).all())
