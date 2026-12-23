from __future__ import annotations

import base64
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from app.core.config import Settings, get_settings
from app.core.security import decrypt_bytes, encrypt_bytes
from app.db.init_db import init_db
from app.models.document import Document
from app.services.encryption_audit import (
    EncryptionAuditReport,
    EncryptionIssue,
    audit_encryption,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_FERNET_KEY = base64.urlsafe_b64encode(b"0" * 32).decode()


def _without_fernet(monkeypatch, app_env: str) -> None:
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("SECRET_KEY", "configured-secret")
    monkeypatch.delenv("FERNET_KEY", raising=False)
    monkeypatch.delenv("FILE_ENCRYPTION_KEY", raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()


@pytest.mark.parametrize("app_env", ["development", "test", "production"])
def test_missing_fernet_key_fails_loudly_in_every_environment(monkeypatch, app_env):
    _without_fernet(monkeypatch, app_env)
    try:
        with pytest.raises(RuntimeError, match="FERNET_KEY"):
            get_settings()
    finally:
        get_settings.cache_clear()


def test_invalid_fernet_key_fails_loudly(monkeypatch):
    _without_fernet(monkeypatch, "development")
    monkeypatch.setenv("FERNET_KEY", "not-a-valid-fernet-key")
    try:
        with pytest.raises(RuntimeError, match="valid Fernet key"):
            get_settings()
    finally:
        get_settings.cache_clear()


def test_test_environment_uses_explicit_test_key():
    settings = get_settings()
    assert settings.fernet_key == TEST_FERNET_KEY
    assert decrypt_bytes(encrypt_bytes(b"synthetic")) == b"synthetic"


def test_audit_recursively_reports_unencrypted_files(tmp_path):
    storage = tmp_path / "uploads"
    good_dir = storage / "1"
    good_dir.mkdir(parents=True)
    (good_dir / "good.bin").write_bytes(encrypt_bytes(b"%PDF-1.4 synthetic"))

    plain_dir = storage / "2" / "nested"
    plain_dir.mkdir(parents=True)
    (plain_dir / "plain.pdf").write_bytes(b"%PDF-1.4 SECRET-CONTENT-MARKER")

    report = audit_encryption(storage_dir=storage)

    assert report.files_checked == 2
    assert report.files_ok == 1
    assert report.ok is False
    assert len(report.issues) == 1
    issue = report.issues[0]
    assert issue.kind == "undecryptable"
    assert issue.path == "2/nested/plain.pdf"

    rendered = report.format_report()
    assert "2/nested/plain.pdf" in rendered
    assert "SECRET-CONTENT-MARKER" not in rendered
    assert "SECRET-CONTENT-MARKER" not in str(report.as_dict())


def test_audit_reports_clean_storage(tmp_path):
    storage = tmp_path / "uploads"
    (storage / "3").mkdir(parents=True)
    (storage / "3" / "one.bin").write_bytes(encrypt_bytes(b"first"))
    (storage / "3" / "two.bin").write_bytes(encrypt_bytes(b"second"))

    report = audit_encryption(storage_dir=storage)

    assert report.ok is True
    assert report.files_checked == 2
    assert report.files_ok == 2
    assert report.issues == []
    assert "Result: OK" in report.format_report()


def test_audit_checks_document_flags_and_missing_files(db, tmp_path):
    storage = tmp_path / "uploads"
    folder = storage / "100"
    folder.mkdir(parents=True)
    (folder / "good.bin").write_bytes(encrypt_bytes(b"good"))
    (folder / "unflagged.bin").write_bytes(encrypt_bytes(b"unflagged"))

    db.add_all(
        [
            Document(
                application_id=100,
                original_filename="good.pdf",
                stored_name="good.bin",
                mime_type="application/pdf",
                size_bytes=4,
                sha256="a" * 64,
                encrypted=True,
                uploaded_by_id=1,
            ),
            Document(
                application_id=100,
                original_filename="unflagged.pdf",
                stored_name="unflagged.bin",
                mime_type="application/pdf",
                size_bytes=9,
                sha256="b" * 64,
                encrypted=False,
                uploaded_by_id=1,
            ),
            Document(
                application_id=100,
                original_filename="missing.pdf",
                stored_name="missing.bin",
                mime_type="application/pdf",
                size_bytes=7,
                sha256="c" * 64,
                encrypted=True,
                uploaded_by_id=1,
            ),
        ]
    )
    db.commit()

    report = audit_encryption(storage_dir=storage, session=db)

    assert report.ok is False
    assert report.files_checked == 2
    assert report.files_ok == 2
    kinds = {(issue.kind, issue.path) for issue in report.issues}
    assert ("flag_false", "100/unflagged.bin") in kinds
    assert ("missing_file", "100/missing.bin") in kinds
    assert len(report.issues) == 2


def test_startup_audit_logs_issue_without_crashing(monkeypatch, caplog, tmp_path):
    from app.main import _log_encryption_audit

    fake = EncryptionAuditReport(
        root=tmp_path / "uploads",
        files_checked=1,
        files_ok=0,
        issues=[
            EncryptionIssue("undecryptable", "1/bad.bin", "does not decrypt")
        ],
    )
    monkeypatch.setattr("app.main.audit_encryption", lambda **_kwargs: fake)

    with caplog.at_level(logging.WARNING, logger="maatram"):
        _log_encryption_audit()

    assert "Encryption audit found 1 issue" in caplog.text
    assert "1/bad.bin" in caplog.text


def _prepare_audit_database(path: Path) -> None:
    engine = create_engine(f"sqlite:///{path.as_posix()}", future=True)
    try:
        init_db(bind=engine)
    finally:
        engine.dispose()


def _run_audit_script(
    env: dict[str, str], cwd: Path
) -> subprocess.CompletedProcess[str]:
    script = BACKEND_DIR / "scripts" / "audit_encryption.py"
    runner = (
        "import runpy, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from app.core.config import Settings\n"
        "Settings.model_config['env_file'] = None\n"
        "script = sys.argv[2]\n"
        "sys.argv = [script]\n"
        "runpy.run_path(script, run_name='__main__')\n"
    )
    return subprocess.run(
        [sys.executable, "-c", runner, str(BACKEND_DIR), str(script)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _isolated_script_env(tmp_path: Path) -> dict[str, str]:
    env = {
        "APP_ENV": "test",
        "SECRET_KEY": "test-only-secret-key",
        "FERNET_KEY": TEST_FERNET_KEY,
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
        "PYTHONIOENCODING": "utf-8",
    }
    for key in ("SYSTEMROOT", "WINDIR"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    return env


def test_audit_script_exit_codes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(Settings.model_config, "env_file", None)

    database = tmp_path / "audit.db"
    _prepare_audit_database(database)
    storage = tmp_path / "uploads"
    (storage / "1").mkdir(parents=True)
    (storage / "1" / "good.bin").write_bytes(encrypt_bytes(b"payload"))

    env = _isolated_script_env(tmp_path)
    env["DATABASE_URL"] = f"sqlite:///{database.as_posix()}"
    env["STORAGE_DIR"] = str(storage)

    clean = _run_audit_script(env, tmp_path)
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert "Result: OK" in clean.stdout

    (storage / "1" / "plain.bin").write_bytes(b"not encrypted SECRET-MARKER")
    dirty = _run_audit_script(env, tmp_path)
    assert dirty.returncode == 1, dirty.stdout + dirty.stderr
    assert "1/plain.bin" in dirty.stdout
    assert "SECRET-MARKER" not in dirty.stdout

    missing_key_env = env.copy()
    missing_key_env.pop("FERNET_KEY", None)
    missing = _run_audit_script(missing_key_env, tmp_path)
    assert missing.returncode == 2
    assert "FERNET_KEY" in missing.stderr
