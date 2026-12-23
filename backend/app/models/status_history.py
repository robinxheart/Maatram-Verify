from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, utcnow


class ApplicationStatusHistory(Base):
    """Append-only trail of application status changes.

    ``changed_by`` is the acting user id as text, or ``"system"`` for
    automatic transitions. ``role_label`` is the matching role snapshot.
    """

    __tablename__ = "application_status_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True, nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    changed_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    role_label: Mapped[str] = mapped_column(String(20), nullable=False, default="system")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    public_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    application: Mapped["Application"] = relationship(  # noqa: F821
        back_populates="status_history"
    )
