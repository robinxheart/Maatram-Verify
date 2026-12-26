from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.models.base import Base, utcnow


class ApplicationDecision(Base):
    """Stored deterministic/admin decision with its rule trace and version."""

    __tablename__ = "application_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True, nullable=False
    )
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("validation_runs.id", ondelete="SET NULL"), index=True, nullable=True
    )
    outcome: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    rule_trace: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    reasons_en: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    reasons_ta: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    settings_version: Mapped[int] = mapped_column(Integer, nullable=False)
    decided_by: Mapped[str] = mapped_column(String(255), nullable=False, default="system")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
