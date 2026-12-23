"""Report stored files that do not decrypt with the configured FERNET_KEY.

Usage:
    python scripts/audit_encryption.py

Exits 0 when every stored file decrypts and every document row is flagged
encrypted, 1 when issues are found and 2 when configuration is missing.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    try:
        from app.core.config import get_settings
        from app.db.session import SessionLocal
        from app.services.encryption_audit import audit_encryption
    except RuntimeError as exc:
        print(f"Encryption audit cannot run: {exc}", file=sys.stderr)
        return 2

    settings = get_settings()
    session = SessionLocal()
    try:
        report = audit_encryption(
            storage_dir=settings.resolved_storage_dir(),
            session=session,
        )
    finally:
        session.close()
    print(report.format_report())
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
