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
    # Statements that only run when the named table already exists (for
    # backfills on legacy or partially initialised databases).
    guarded_statements: tuple[tuple[str, str], ...] = ()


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
    Migration(
        version="0002_application_status_history",
        name="create application_status_history table and backfill current statuses",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS application_status_history (
                id INTEGER NOT NULL PRIMARY KEY,
                application_id INTEGER NOT NULL,
                from_status VARCHAR(32),
                to_status VARCHAR(32) NOT NULL,
                changed_by VARCHAR(64) NOT NULL DEFAULT 'system',
                role_label VARCHAR(20) NOT NULL DEFAULT 'system',
                reason TEXT NOT NULL DEFAULT '',
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE CASCADE
            )
            """,
            "CREATE INDEX IF NOT EXISTS ix_application_status_history_application_id ON application_status_history (application_id)",
            "CREATE INDEX IF NOT EXISTS ix_application_status_history_created_at ON application_status_history (created_at)",
        ),
        guarded_statements=(
            (
                "applications",
                """
                INSERT INTO application_status_history (
                    application_id,
                    from_status,
                    to_status,
                    changed_by,
                    role_label,
                    reason,
                    created_at
                )
                SELECT
                    a.id,
                    NULL,
                    a.status,
                    'system',
                    'system',
                    'Application status recorded when status history was added.',
                    CURRENT_TIMESTAMP
                FROM applications AS a
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM application_status_history AS h
                    WHERE h.application_id = a.id
                )
                """,
            ),
        ),
    ),
    Migration(
        version="0003_application_status_history_public_reason",
        name="add public_reason to application_status_history",
        statements=(
            "ALTER TABLE application_status_history ADD COLUMN public_reason TEXT",
        ),
    ),
    Migration(
        version="0004_notifications",
        name="create notifications, notification_outbox and user_notification_preferences tables",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER NOT NULL PRIMARY KEY,
                recipient_user_id INTEGER,
                recipient_role VARCHAR(20),
                event_type VARCHAR(64) NOT NULL,
                title_en VARCHAR(200) NOT NULL,
                title_ta VARCHAR(200) NOT NULL,
                message_en TEXT NOT NULL,
                message_ta TEXT NOT NULL,
                application_id INTEGER,
                is_read BOOLEAN NOT NULL DEFAULT 0,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(recipient_user_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE SET NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS ix_notifications_recipient_user_id ON notifications (recipient_user_id)",
            "CREATE INDEX IF NOT EXISTS ix_notifications_recipient_role ON notifications (recipient_role)",
            "CREATE INDEX IF NOT EXISTS ix_notifications_event_type ON notifications (event_type)",
            "CREATE INDEX IF NOT EXISTS ix_notifications_application_id ON notifications (application_id)",
            "CREATE INDEX IF NOT EXISTS ix_notifications_is_read ON notifications (is_read)",
            "CREATE INDEX IF NOT EXISTS ix_notifications_created_at ON notifications (created_at)",
            """
            CREATE TABLE IF NOT EXISTS notification_outbox (
                id INTEGER NOT NULL PRIMARY KEY,
                notification_id INTEGER,
                channel VARCHAR(20) NOT NULL,
                recipient VARCHAR(255) NOT NULL,
                payload JSON NOT NULL DEFAULT '{}',
                status VARCHAR(16) NOT NULL DEFAULT 'queued',
                attempts INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                sent_at DATETIME,
                FOREIGN KEY(notification_id) REFERENCES notifications (id) ON DELETE SET NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS ix_notification_outbox_notification_id ON notification_outbox (notification_id)",
            "CREATE INDEX IF NOT EXISTS ix_notification_outbox_channel ON notification_outbox (channel)",
            "CREATE INDEX IF NOT EXISTS ix_notification_outbox_status ON notification_outbox (status)",
            """
            CREATE TABLE IF NOT EXISTS user_notification_preferences (
                id INTEGER NOT NULL PRIMARY KEY,
                user_id INTEGER NOT NULL UNIQUE,
                email_enabled BOOLEAN NOT NULL DEFAULT 0,
                sms_enabled BOOLEAN NOT NULL DEFAULT 0,
                whatsapp_enabled BOOLEAN NOT NULL DEFAULT 0,
                email VARCHAR(255),
                phone VARCHAR(32),
                whatsapp VARCHAR(32),
                contacts_confirmed_at DATETIME,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_user_notification_preferences_user_id ON user_notification_preferences (user_id)",
        ),
    ),
    Migration(
        version="0005_document_authenticity",
        name="create document_authenticity and document_reuse_hashes tables",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS document_authenticity (
                id INTEGER NOT NULL PRIMARY KEY,
                document_id INTEGER NOT NULL,
                score INTEGER NOT NULL,
                band VARCHAR(12) NOT NULL,
                indicators JSON NOT NULL,
                computed_at DATETIME NOT NULL,
                config_version VARCHAR(64) NOT NULL,
                FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_document_authenticity_document_id ON document_authenticity (document_id)",
            "CREATE INDEX IF NOT EXISTS ix_document_authenticity_band ON document_authenticity (band)",
            """
            CREATE TABLE IF NOT EXISTS document_reuse_hashes (
                id INTEGER NOT NULL PRIMARY KEY,
                document_id INTEGER NOT NULL,
                application_id INTEGER NOT NULL,
                kind VARCHAR(24) NOT NULL,
                value_hmac VARCHAR(64) NOT NULL,
                computed_at DATETIME NOT NULL,
                FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE,
                FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE CASCADE
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_document_reuse_hashes_document_kind ON document_reuse_hashes (document_id, kind)",
            "CREATE INDEX IF NOT EXISTS ix_document_reuse_hashes_value_hmac ON document_reuse_hashes (value_hmac)",
            "CREATE INDEX IF NOT EXISTS ix_document_reuse_hashes_application_id ON document_reuse_hashes (application_id)",
        ),
    ),
    Migration(
        version="0006_document_qr_results",
        name="create document_qr_results table",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS document_qr_results (
                id INTEGER NOT NULL PRIMARY KEY,
                document_id INTEGER NOT NULL,
                application_id INTEGER NOT NULL,
                status VARCHAR(20) NOT NULL,
                status_text VARCHAR(64) NOT NULL,
                detected BOOLEAN NOT NULL DEFAULT 0,
                fields JSON NOT NULL,
                qr_last4 VARCHAR(4),
                signature_status VARCHAR(32) NOT NULL,
                signature_status_text VARCHAR(64) NOT NULL,
                signature_verified BOOLEAN NOT NULL DEFAULT 0,
                official_status VARCHAR(32) NOT NULL,
                official_confirmed BOOLEAN NOT NULL DEFAULT 0,
                config_version VARCHAR(64) NOT NULL,
                checked_at DATETIME NOT NULL,
                FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE,
                FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE CASCADE
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_document_qr_results_document_id ON document_qr_results (document_id)",
            "CREATE INDEX IF NOT EXISTS ix_document_qr_results_application_id ON document_qr_results (application_id)",
        ),
    ),
    Migration(
        version="0007_settings_and_application_decisions",
        name="create app_settings, settings_versions and application_decisions tables",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                id INTEGER NOT NULL PRIMARY KEY,
                version INTEGER NOT NULL,
                settings JSON NOT NULL DEFAULT '{}',
                updated_by_id INTEGER,
                updated_by_email VARCHAR(255),
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(updated_by_id) REFERENCES users (id) ON DELETE SET NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS settings_versions (
                id INTEGER NOT NULL PRIMARY KEY,
                version INTEGER NOT NULL,
                settings JSON NOT NULL DEFAULT '{}',
                comment TEXT NOT NULL,
                changed_by_id INTEGER,
                changed_by_email VARCHAR(255),
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(changed_by_id) REFERENCES users (id) ON DELETE SET NULL
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_settings_versions_version ON settings_versions (version)",
            """
            CREATE TABLE IF NOT EXISTS application_decisions (
                id INTEGER NOT NULL PRIMARY KEY,
                application_id INTEGER NOT NULL,
                run_id INTEGER,
                outcome VARCHAR(40) NOT NULL,
                rule_trace JSON NOT NULL DEFAULT '[]',
                reasons_en JSON NOT NULL DEFAULT '[]',
                reasons_ta JSON NOT NULL DEFAULT '[]',
                settings_version INTEGER NOT NULL,
                decided_by VARCHAR(255) NOT NULL DEFAULT 'system',
                comment TEXT,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE CASCADE,
                FOREIGN KEY(run_id) REFERENCES validation_runs (id) ON DELETE SET NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS ix_application_decisions_application_id ON application_decisions (application_id)",
            "CREATE INDEX IF NOT EXISTS ix_application_decisions_run_id ON application_decisions (run_id)",
            "CREATE INDEX IF NOT EXISTS ix_application_decisions_outcome ON application_decisions (outcome)",
            "CREATE INDEX IF NOT EXISTS ix_application_decisions_created_at ON application_decisions (created_at)",
        ),
    ),
    Migration(
        version="0008_appeals",
        name="create appeals table",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS appeals (
                id INTEGER NOT NULL PRIMARY KEY,
                application_id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                status VARCHAR(20) NOT NULL DEFAULT 'pending',
                deadline DATETIME NOT NULL,
                rejection_decision_id INTEGER,
                document_ids JSON NOT NULL DEFAULT '[]',
                decision_reason TEXT,
                decided_by_id INTEGER,
                decided_by_email VARCHAR(255),
                decided_at DATETIME,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE CASCADE,
                FOREIGN KEY(student_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY(rejection_decision_id) REFERENCES application_decisions (id) ON DELETE SET NULL,
                FOREIGN KEY(decided_by_id) REFERENCES users (id) ON DELETE SET NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS ix_appeals_application_id ON appeals (application_id)",
            "CREATE INDEX IF NOT EXISTS ix_appeals_student_id ON appeals (student_id)",
            "CREATE INDEX IF NOT EXISTS ix_appeals_status ON appeals (status)",
            "CREATE INDEX IF NOT EXISTS ix_appeals_rejection_decision_id ON appeals (rejection_decision_id)",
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
            for required_table, statement in migration.guarded_statements:
                if required_table in existing_tables:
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
