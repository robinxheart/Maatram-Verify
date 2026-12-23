from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine

from app.db.migrations import MigrationResult, run_migrations
from app.db.session import engine
from app.models import Base


def init_db(
    bind: Engine | None = None,
    *,
    backup_dir: Path | str | None = None,
) -> MigrationResult:
    import app.models  # noqa: F401  (register all mappers)

    target = bind or engine
    result = run_migrations(target, backup_dir=backup_dir)
    Base.metadata.create_all(bind=target)
    return result
