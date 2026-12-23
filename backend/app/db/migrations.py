"""Additive schema migrations with a safety backup for SQLite.

Every migration is a fixed list of additive SQL statements recorded in the
``schema_migrations`` table. Before the first pending migration runs, a
file-backed SQLite database that already has tables is copied with the
``sqlite3`` backup API into ``backups/`` next to the database file (or into an
explicit ``backup_dir``). Re-running the migrations is a no-op.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Engine, inspect, text

SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version VARCHAR(64) NOT NULL PRIMARY KEY,
    name VARCHAR(160) NOT NULL,
    applied_at DATETIME NOT NULL
)
"""


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    statements: tuple[str, ...]


@dataclass
class MigrationResult:
    applied: list[str]
    backup_path: Path | None


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version="0001_document_access_log",
        name="create document_access_log table",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS document_access_log (
                id INTEGER NOT NULL PRIMARY KEY,
                user_id INTEGER,
                user_role VARCHAR(20),
                user_name VARCHAR(160),
                user_email VARCHAR(255),
                document_id INTEGER,
                application_id INTEGER,
                action VARCHAR(32) NOT NULL,
                filename VARCHAR(255),
                ip VARCHAR(64),
                user_agent VARCHAR(255),
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            "CREATE INDEX IF NOT EXISTS ix_document_access_log_user_id ON document_access_log (user_id)",
            "CREATE INDEX IF NOT EXISTS ix_document_access_log_document_id ON document_access_log (document_id)",
            "CREATE INDEX IF NOT EXISTS ix_document_access_log_application_id ON document_access_log (application_id)",
            "CREATE INDEX IF NOT EXISTS ix_document_access_log_action ON document_access_log (action)",
            "CREATE INDEX IF NOT EXISTS ix_document_access_log_created_at ON document_access_log (created_at)",
        ),
    ),
)


def _sqlite_file_path(bind: Engine) -> Path | None:
    if bind.dialect.name != "sqlite":
        return None
    database = bind.url.database
    if not database or database == ":memory:":
        return None
    path = Path(database)
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    return path


def _backup_sqlite(source_path: Path, backup_dir: Path | str | None) -> Path:
    target_dir = (
        Path(backup_dir)
        if backup_dir is not None
        else source_path.parent / "backups"
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target_path = target_dir / f"{source_path.stem}-pre-migration-{stamp}.db"
    counter = 1
    while target_path.exists():
        target_path = target_dir / f"{source_path.stem}-pre-migration-{stamp}-{counter}.db"
        counter += 1

    source = sqlite3.connect(str(source_path))
    target = sqlite3.connect(str(target_path))
    try:
        source.backup(target)
    except Exception:
        target.close()
        source.close()
        target_path.unlink(missing_ok=True)
        raise
    target.close()
    source.close()
    return target_path


def run_migrations(
    bind: Engine, *, backup_dir: Path | str | None = None
) -> MigrationResult:
    """Apply every pending migration in order, backing up SQLite first."""

    existing_tables = set(inspect(bind).get_table_names())
    already_applied: set[str] = set()
    if "schema_migrations" in existing_tables:
        with bind.connect() as connection:
            already_applied = set(
                connection.execute(text("SELECT version FROM schema_migrations")).scalars()
            )

    pending = [
        migration for migration in MIGRATIONS if migration.version not in already_applied
    ]
    if not pending:
        return MigrationResult(applied=[], backup_path=None)

    backup_path: Path | None = None
    sqlite_path = _sqlite_file_path(bind)
    if (
        sqlite_path is not None
        and existing_tables
        and sqlite_path.exists()
        and sqlite_path.stat().st_size > 0
    ):
        backup_path = _backup_sqlite(sqlite_path, backup_dir)

    applied_at = datetime.now(timezone.utc).isoformat()
    with bind.begin() as connection:
        connection.execute(text(SCHEMA_MIGRATIONS_DDL))
        for migration in pending:
            for statement in migration.statements:
                connection.execute(text(statement))
            connection.execute(
                text(
                    "INSERT INTO schema_migrations (version, name, applied_at) "
                    "VALUES (:version, :name, :applied_at)"
                ),
                {
                    "version": migration.version,
                    "name": migration.name,
                    "applied_at": applied_at,
                },
            )

    return MigrationResult(
        applied=[migration.version for migration in pending],
        backup_path=backup_path,
    )
