from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app.db.init_db import init_db
from app.models.access_log import DocumentAccessLog

BACKEND_DIR = Path(__file__).resolve().parents[1]
SEEDED_DB = BACKEND_DIR / "data" / "admissions.db"


def _sqlite_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def _backup_copy(source: Path, target: Path) -> None:
    source_conn = sqlite3.connect(str(source))
    target_conn = sqlite3.connect(str(target))
    try:
        source_conn.backup(target_conn)
    finally:
        target_conn.close()
        source_conn.close()


def _table_names(path: Path) -> set[str]:
    connection = sqlite3.connect(str(path))
    try:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    finally:
        connection.close()
    return {row[0] for row in rows}


def _counts(path: Path) -> dict[str, int]:
    connection = sqlite3.connect(str(path))
    try:
        return {
            table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("users", "applications", "documents")
        }
    finally:
        connection.close()


def test_migrates_copy_of_seeded_database_without_data_loss(tmp_path):
    if not SEEDED_DB.exists():
        pytest.skip("Seeded admissions.db is not present in this checkout.")

    database = tmp_path / "admissions.db"
    _backup_copy(SEEDED_DB, database)

    before = _counts(database)
    assert before == {"users": 3, "applications": 12, "documents": 33}
    assert "schema_migrations" not in _table_names(database)
    assert "document_access_log" not in _table_names(database)
    assert "application_status_history" not in _table_names(database)
    assert "notifications" not in _table_names(database)
    assert "notification_outbox" not in _table_names(database)
    assert "user_notification_preferences" not in _table_names(database)

    engine = create_engine(_sqlite_url(database), future=True)
    try:
        backup_dir = tmp_path / "backups"
        result = init_db(bind=engine, backup_dir=backup_dir)

        assert result.applied == [
            "0001_document_access_log",
            "0002_application_status_history",
            "0003_application_status_history_public_reason",
            "0004_notifications",
            "0005_document_authenticity",
            "0006_document_qr_results",
        ]
        assert result.backup_path is not None
        assert result.backup_path.exists()
        assert result.backup_path.parent == backup_dir
        assert result.backup_path.stat().st_size > 0

        # The backup is the pre-migration database.
        backup_tables = _table_names(result.backup_path)
        assert "document_access_log" not in backup_tables
        assert "application_status_history" not in backup_tables
        assert "document_authenticity" not in backup_tables
        assert "document_reuse_hashes" not in backup_tables
        assert "document_qr_results" not in backup_tables
        assert "schema_migrations" not in backup_tables
        assert _counts(result.backup_path) == before

        # The migrated copy keeps every existing row and adds the new tables.
        migrated_tables = set(inspect(engine).get_table_names())
        assert "schema_migrations" in migrated_tables
        assert "document_access_log" in migrated_tables
        assert "application_status_history" in migrated_tables
        assert "notifications" in migrated_tables
        assert "notification_outbox" in migrated_tables
        assert "user_notification_preferences" in migrated_tables
        assert "document_authenticity" in migrated_tables
        assert "document_reuse_hashes" in migrated_tables
        assert "document_qr_results" in migrated_tables
        assert "public_reason" in {
            column["name"]
            for column in inspect(engine).get_columns("application_status_history")
        }
        assert _counts(database) == before

        connection = sqlite3.connect(str(database))
        try:
            history_rows = connection.execute(
                "SELECT h.application_id, a.status, h.from_status, h.to_status, "
                "h.changed_by, h.role_label, h.reason, h.public_reason "
                "FROM application_status_history AS h "
                "JOIN applications AS a ON a.id = h.application_id "
                "ORDER BY h.application_id"
            ).fetchall()
            application_ids = [
                row[0]
                for row in connection.execute(
                    "SELECT id FROM applications ORDER BY id"
                ).fetchall()
            ]
        finally:
            connection.close()
        assert [row[0] for row in history_rows] == application_ids
        assert len(history_rows) == before["applications"]
        for (
            _,
            stored_status,
            from_status,
            to_status,
            changed_by,
            role_label,
            reason,
            public_reason,
        ) in history_rows:
            assert from_status is None
            assert to_status == stored_status
            assert changed_by == "system"
            assert role_label == "system"
            assert reason
            assert public_reason is None

        with engine.connect() as connection:
            versions = connection.execute(
                text("SELECT version FROM schema_migrations ORDER BY version")
            ).scalars().all()
        assert versions == [
            "0001_document_access_log",
            "0002_application_status_history",
            "0003_application_status_history_public_reason",
            "0004_notifications",
            "0005_document_authenticity",
            "0006_document_qr_results",
        ]

        with Session(engine) as session:
            row = DocumentAccessLog(
                user_id=None,
                user_role="anonymous",
                action="denied",
                ip="127.0.0.1",
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            assert row.id is not None

        # Re-running is idempotent and takes no second backup.
        second = init_db(bind=engine, backup_dir=backup_dir)
        assert second.applied == []
        assert second.backup_path is None
        assert len(list(backup_dir.glob("*.db"))) == 1
    finally:
        engine.dispose()


def test_minimal_legacy_database_is_backed_up_beside_file(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "legacy.db"
    connection = sqlite3.connect(str(database))
    try:
        connection.executescript(
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255));
            CREATE TABLE documents (id INTEGER PRIMARY KEY, stored_name VARCHAR(80));
            INSERT INTO users (id, email) VALUES (1, 'legacy@example.com');
            INSERT INTO documents (id, stored_name) VALUES (1, 'abc.bin');
            """
        )
        connection.commit()
    finally:
        connection.close()

    engine = create_engine(_sqlite_url(database), future=True)
    try:
        result = init_db(bind=engine)

        assert result.applied == [
            "0001_document_access_log",
            "0002_application_status_history",
            "0003_application_status_history_public_reason",
            "0004_notifications",
            "0005_document_authenticity",
            "0006_document_qr_results",
        ]
        assert result.backup_path is not None
        assert result.backup_path.parent == data_dir / "backups"
        assert result.backup_path.exists()
        assert "document_access_log" not in _table_names(result.backup_path)
        assert "application_status_history" not in _table_names(result.backup_path)
        assert _counts_legacy(result.backup_path) == (1, 1)
        migrated_legacy_tables = set(inspect(engine).get_table_names())
        assert "document_access_log" in migrated_legacy_tables
        assert "application_status_history" in migrated_legacy_tables
        assert "document_authenticity" in migrated_legacy_tables
        assert "document_reuse_hashes" in migrated_legacy_tables
        assert "document_qr_results" in migrated_legacy_tables
        assert _counts_legacy(database) == (1, 1)
    finally:
        engine.dispose()


def _counts_legacy(path: Path) -> tuple[int, int]:
    connection = sqlite3.connect(str(path))
    try:
        users = connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        documents = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        return users, documents
    finally:
        connection.close()


def test_init_db_skips_backup_for_empty_and_in_memory_databases(tmp_path):
    database = tmp_path / "fresh.db"
    engine = create_engine(_sqlite_url(database), future=True)
    try:
        result = init_db(bind=engine, backup_dir=tmp_path / "backups")
        assert result.applied == [
            "0001_document_access_log",
            "0002_application_status_history",
            "0003_application_status_history_public_reason",
            "0004_notifications",
            "0005_document_authenticity",
            "0006_document_qr_results",
        ]
        assert result.backup_path is None
        assert not (tmp_path / "backups").exists()
        fresh_tables = set(inspect(engine).get_table_names())
        assert "document_access_log" in fresh_tables
        assert "application_status_history" in fresh_tables
        assert "notifications" in fresh_tables
        assert "notification_outbox" in fresh_tables
        assert "user_notification_preferences" in fresh_tables
        assert "document_authenticity" in fresh_tables
        assert "document_reuse_hashes" in fresh_tables
        assert "document_qr_results" in fresh_tables
        assert "public_reason" in {
            column["name"]
            for column in inspect(engine).get_columns("application_status_history")
        }
    finally:
        engine.dispose()

    memory = create_engine("sqlite://", future=True)
    try:
        result = init_db(bind=memory)
        assert result.applied == [
            "0001_document_access_log",
            "0002_application_status_history",
            "0003_application_status_history_public_reason",
            "0004_notifications",
            "0005_document_authenticity",
            "0006_document_qr_results",
        ]
        assert result.backup_path is None
        memory_tables = set(inspect(memory).get_table_names())
        assert "document_access_log" in memory_tables
        assert "application_status_history" in memory_tables
        assert "public_reason" in {
            column["name"]
            for column in inspect(memory).get_columns("application_status_history")
        }
    finally:
        memory.dispose()
