from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.models.base import Base, TimestampMixin
from app.models.enums import AppealStatus

if TYPE_CHECKING:
    from app.models.application import Application


class Appeal(Base, TimestampMixin):
    """A student appeal against a rejection, within the DB-backed window."""

    __tablename__ = "appeals"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True, nullable=False
    )
    student_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=AppealStatus.pending.value, nullable=False, index=True
    )
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rejection_decision_id: Mapped[int | None] = mapped_column(
        ForeignKey("application_decisions.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    document_ids: Mapped[list[int]] = mapped_column(
        JSON, default=list, nullable=False
    )
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_by_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    application: Mapped["Application"] = relationship(back_populates="appeals")
