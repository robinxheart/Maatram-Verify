"""Audit stored documents against the configured Fernet key.

The check recursively decrypts every file under the storage directory and,
when a database session is supplied, verifies that every document row is
flagged encrypted and still has its stored file. It never prints file
contents or the encryption key.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decrypt_bytes
from app.models.document import Document


@dataclass(frozen=True)
class EncryptionIssue:
    kind: str
    path: str
    detail: str
    document_id: int | None = None


@dataclass
class EncryptionAuditReport:
    root: Path
    files_checked: int = 0
    files_ok: int = 0
    issues: list[EncryptionIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "root": str(self.root),
            "files_checked": self.files_checked,
            "files_ok": self.files_ok,
            "issues": [
                {
                    "kind": issue.kind,
                    "path": issue.path,
                    "detail": issue.detail,
                    "document_id": issue.document_id,
                }
                for issue in self.issues
            ],
        }

    def format_report(self) -> str:
        lines = [
            f"Encryption audit for {self.root}",
            (
                f"Files checked: {self.files_checked}; decrypted with the current "
                f"FERNET_KEY: {self.files_ok}; issues: {len(self.issues)}"
            ),
        ]
        for issue in self.issues:
            location = issue.path
            if issue.document_id is not None:
                location = f"{location} (document {issue.document_id})"
            lines.append(f"- [{issue.kind}] {location}: {issue.detail}")
        if self.ok:
            lines.append("Result: OK - every stored file is encrypted with the configured key.")
        else:
            lines.append("Result: FAILED - resolve the issues above.")
        return "\n".join(lines)


def audit_encryption(
    *,
    storage_dir: Path | str | None = None,
    session: Session | None = None,
) -> EncryptionAuditReport:
    root = (
        Path(storage_dir)
        if storage_dir is not None
        else get_settings().resolved_storage_dir()
    )
    report = EncryptionAuditReport(root=root)

    if root.exists() and root.is_dir():
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            report.files_checked += 1
            try:
                data = path.read_bytes()
            except OSError as exc:
                report.issues.append(
                    EncryptionIssue(
                        "unreadable",
                        relative,
                        f"could not read file ({exc.__class__.__name__})",
                    )
                )
                continue
            try:
                decrypt_bytes(data)
            except Exception:  # noqa: BLE001 - any failure means the file is not usable
                report.issues.append(
                    EncryptionIssue(
                        "undecryptable",
                        relative,
                        "does not decrypt with the configured FERNET_KEY",
                    )
                )
            else:
                report.files_ok += 1

    if session is not None:
        tables = set(inspect(session.get_bind()).get_table_names())
        if "documents" not in tables:
            report.issues.append(
                EncryptionIssue(
                    "database",
                    "documents",
                    "documents table does not exist",
                )
            )
        else:
            rows = session.execute(
                select(
                    Document.id,
                    Document.application_id,
                    Document.stored_name,
                    Document.encrypted,
                )
            ).all()
            for document_id, application_id, stored_name, encrypted in rows:
                relative = (
                    f"{application_id}/{stored_name}"
                    if stored_name
                    else f"document-{document_id}"
                )
                if not encrypted:
                    report.issues.append(
                        EncryptionIssue(
                            "flag_false",
                            relative,
                            "documents.encrypted is false",
                            document_id=document_id,
                        )
                    )
                stored_path = (
                    root / str(application_id) / stored_name
                    if stored_name
                    else None
                )
                if stored_path is None or not stored_path.is_file():
                    report.issues.append(
                        EncryptionIssue(
                            "missing_file",
                            relative,
                            "document row has no stored file",
                            document_id=document_id,
                        )
                    )

    return report
