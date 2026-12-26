from __future__ import annotations

import importlib.util
import io
from datetime import date, datetime, timezone
from pathlib import Path

from PIL import Image
from sqlalchemy import func, select

from app.models.access_log import DocumentAccessLog
from app.models.application import Application
from app.models.document import (
    AadhaarRecord,
    Document,
    DocumentAuthenticity,
    DocumentQrResult,
    DocumentReuseHash,
    ExtractedMark,
    OcrResult,
)
from app.models.review import AuditLog, ReviewItem
from app.models.validation import ValidationRun
from app.services import storage
from tests.conftest import TestingSession, make_user


def _load_reset_module():
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "reset_demo.py"
    spec = importlib.util.spec_from_file_location("reset_demo_rehearsal_test", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _png(colour: tuple[int, int, int]) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (24, 24), colour).save(buffer, format="PNG")
    return buffer.getvalue()


def _application(db, user_id: int, reference: str, status: str, notes: str | None):
    app = Application(
        reference=reference,
        student_id=user_id,
        applicant_name="Reset Test Applicant",
        date_of_birth=date(2008, 1, 1),
        father_name="Test Father",
        mother_name="Test Mother",
        phone="+91 90000 00000",
        address="1 Test Street, Chennai 600000",
        is_orphan=False,
        is_first_graduate=False,
        status=status,
        submitted_at=datetime.now(timezone.utc),
        notes=notes,
    )
    db.add(app)
    db.flush()
    return app


def _document(
    db,
    app: Application,
    user_id: int,
    *,
    kind: str,
    colour: tuple[int, int, int],
    seeded: bool,
    root: Path,
):
    data = _png(colour)
    stored_name, path = storage.store_bytes(app.id, data)
    assert path.exists()
    phash, width, height = storage.phash_bytes(data, "png")
    classification = {"kind": kind, "method": "keyword"}
    if seeded:
        classification["_seeded"] = True
    document = Document(
        application_id=app.id,
        kind=kind,
        classification=classification,
        original_filename=f"{kind}-{colour[0]}.png",
        stored_name=stored_name,
        mime_type="image/png",
        size_bytes=len(data),
        sha256=storage.checksum(data),
        phash=phash,
        page_count=1,
        width=width,
        height=height,
        encrypted=True,
        uploaded_by_id=user_id,
    )
    db.add(document)
    db.flush()
    assert (root / str(app.id) / stored_name).exists()
    return document, data


def _reuse_hash(db, document: Document, *, kind: str, value: str) -> DocumentReuseHash:
    row = DocumentReuseHash(
        document_id=document.id,
        application_id=document.application_id,
        kind=kind,
        value_hmac=value * 64,
        computed_at=datetime.now(timezone.utc),
    )
    db.add(row)
    return row


def _audit(
    db,
    *,
    action: str,
    entity_type: str = "application",
    entity_id: int | None = None,
    application_id: int | None = None,
):
    db.add(
        AuditLog(
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            application_id=application_id,
            detail={"note": "reset test"},
            created_at=datetime.now(timezone.utc),
        )
    )


def test_reset_demo_removes_rehearsal_artifacts_and_restores_app_one(
    tmp_path, monkeypatch, capsys
):
    root = tmp_path / "uploads"
    root.mkdir()
    storage_root = root
    monkeypatch.setattr(storage, "storage_root", lambda: storage_root)

    student = make_user("reset@test.example", "Student@2026", "student", "Reset Student")
    session = TestingSession()
    try:
        clean = _application(
            session, student["id"], "MH26-CLEAN1", "VERIFIED", "seeded-demo"
        )
        assert clean.id == 1
        clean_run = ValidationRun(
            application_id=clean.id, status="completed", summary={"verdict": "ok"}
        )
        session.add(clean_run)
        session.flush()
        clean_review = ReviewItem(
            application_id=clean.id,
            run_id=clean_run.id,
            status="open",
            priority=20,
            reasons=["Old review."],
        )
        session.add(clean_review)
        session.flush()

        clean_sheet, _ = _document(
            session,
            clean,
            student["id"],
            kind="marksheet_12",
            colour=(200, 10, 10),
            seeded=True,
            root=root,
        )
        clean_photo, _ = _document(
            session,
            clean,
            student["id"],
            kind="photo",
            colour=(10, 200, 10),
            seeded=True,
            root=root,
        )
        clean_sheet.ocr_result = OcrResult(
            document_id=clean_sheet.id,
            engine="tesseract",
            status="completed",
            raw_text="cleaned on reset",
            fields={},
            confidence={},
            page_count=1,
        )
        clean_sheet.extracted_marks.append(
            ExtractedMark(
                document_id=clean_sheet.id,
                application_id=clean.id,
                subject_raw="Mathematics",
                subject_norm="mathematics",
                marks_obtained=92,
                max_marks=100,
                grade="A",
                confidence=90,
                page=1,
            )
        )
        clean_photo.ocr_result = OcrResult(
            document_id=clean_photo.id,
            engine="tesseract",
            status="completed",
            raw_text="cleaned on reset",
            fields={},
            confidence={},
            page_count=1,
        )
        clean_photo.aadhaar_record = AadhaarRecord(
            document_id=clean_photo.id,
            application_id=clean.id,
            number_encrypted="encrypted-placeholder",
            last4="1234",
            checksum_valid=True,
            qr_status="not_detected",
        )
        clean_photo.qr_result = DocumentQrResult(
            document_id=clean_photo.id,
            application_id=clean.id,
            status="not_detected",
            status_text="No QR code found.",
            detected=False,
            fields={},
            signature_status="not_checked",
            signature_status_text="Not checked.",
            signature_verified=False,
            official_status="unconfirmed",
            official_confirmed=False,
            config_version="test",
            checked_at=datetime.now(timezone.utc),
        )
        clean_photo.authenticity = DocumentAuthenticity(
            document_id=clean_photo.id,
            score=0,
            band="low",
            indicators={},
            computed_at=datetime.now(timezone.utc),
            config_version="test",
        )
        _reuse_hash(session, clean_sheet, kind="register_number", value="a")
        _reuse_hash(session, clean_photo, kind="aadhaar", value="b")
        _audit(
            session,
            action="status.changed",
            entity_id=clean.id,
            application_id=clean.id,
        )
        _audit(
            session,
            action="document.downloaded",
            entity_type="document",
            entity_id=clean_sheet.id,
            application_id=clean.id,
        )
        _audit(session, action="report.downloaded", application_id=clean.id)
        _audit(session, action="auth.login", application_id=clean.id)
        session.add(
            DocumentAccessLog(
                document_id=clean_sheet.id,
                application_id=clean.id,
                user_id=student["id"],
                user_role="student",
                user_name="Reset Student",
                user_email="reset@test.example",
                action="download",
                filename=clean_sheet.original_filename,
                created_at=datetime.now(timezone.utc),
            )
        )

        seeded = _application(
            session, student["id"], "MH26-SEEDED2", "APPROVED", "seeded-demo"
        )
        assert seeded.id == 2
        seeded_run = ValidationRun(
            application_id=seeded.id, status="completed", summary={"verdict": "old"}
        )
        session.add(seeded_run)
        session.flush()
        seeded_review = ReviewItem(
            application_id=seeded.id,
            run_id=seeded_run.id,
            status="approved",
            priority=20,
            reasons=["Name mismatch."],
            assigned_to=student["id"],
            decision_comment="Approved during rehearsal.",
            decided_by=student["id"],
            decided_at=datetime.now(timezone.utc),
        )
        session.add(seeded_review)
        seeded_doc, _ = _document(
            session,
            seeded,
            student["id"],
            kind="marksheet_12",
            colour=(10, 10, 200),
            seeded=True,
            root=root,
        )
        _reuse_hash(session, seeded_doc, kind="register_number", value="c")
        unmarked_doc, _ = _document(
            session,
            seeded,
            student["id"],
            kind="photo",
            colour=(200, 200, 10),
            seeded=False,
            root=root,
        )
        _reuse_hash(session, unmarked_doc, kind="aadhaar", value="d")
        _audit(
            session,
            action="application.submitted",
            entity_id=seeded.id,
            application_id=seeded.id,
        )
        session.add(
            DocumentAccessLog(
                document_id=seeded_doc.id,
                application_id=seeded.id,
                user_id=student["id"],
                user_role="student",
                user_name="Reset Student",
                user_email="reset@test.example",
                action="preview",
                filename=seeded_doc.original_filename,
                created_at=datetime.now(timezone.utc),
            )
        )

        rehearsal = _application(
            session, student["id"], "MH26-REHEARS", "SUBMITTED", None
        )
        assert rehearsal.id == 3
        rehearsal_run = ValidationRun(
            application_id=rehearsal.id, status="pending", summary={}
        )
        session.add(rehearsal_run)
        session.flush()
        session.add(
            ReviewItem(
                application_id=rehearsal.id,
                run_id=rehearsal_run.id,
                status="open",
                priority=50,
                reasons=["Rehearsal upload."],
            )
        )
        rehearsal_doc, _ = _document(
            session,
            rehearsal,
            student["id"],
            kind="photo",
            colour=(200, 10, 200),
            seeded=False,
            root=root,
        )
        rehearsal_second, _ = _document(
            session,
            rehearsal,
            student["id"],
            kind="marksheet_12",
            colour=(10, 200, 200),
            seeded=False,
            root=root,
        )
        _reuse_hash(session, rehearsal_doc, kind="aadhaar", value="e")
        _reuse_hash(session, rehearsal_second, kind="register_number", value="f")
        _audit(
            session,
            action="application.submitted",
            entity_id=rehearsal.id,
            application_id=rehearsal.id,
        )
        _audit(
            session,
            action="document.uploaded",
            entity_type="document",
            entity_id=rehearsal_doc.id,
            application_id=rehearsal.id,
        )
        session.add(
            DocumentAccessLog(
                document_id=rehearsal_doc.id,
                application_id=rehearsal.id,
                user_id=student["id"],
                user_role="student",
                user_name="Reset Student",
                user_email="reset@test.example",
                action="preview",
                filename=rehearsal_doc.original_filename,
                created_at=datetime.now(timezone.utc),
            )
        )

        session.commit()

        clean_sheet_id = clean_sheet.id
        clean_photo_id = clean_photo.id
        seeded_doc_id = seeded_doc.id
        seeded_review_id = seeded_review.id
        seeded_run_id = seeded_run.id
        unmarked_doc_id = unmarked_doc.id
        rehearsal_id = rehearsal.id
        rehearsal_doc_id = rehearsal_doc.id
        rehearsal_second_id = rehearsal_second.id
        unmarked_stored = unmarked_doc.stored_name
        rehearsal_stored = rehearsal_doc.stored_name
        seeded_audit = session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.application_id == seeded.id,
                AuditLog.action == "application.submitted",
            )
        )
        assert seeded_audit == 1
    finally:
        session.close()

    module = _load_reset_module()
    original_session_local = module.SessionLocal
    module.SessionLocal = TestingSession
    try:
        assert module.main() == 0
    finally:
        module.SessionLocal = original_session_local

    output = capsys.readouterr().out
    assert "Rehearsal cleanup: 1 application(s), 3 document(s)" in output
    assert "5 reuse-hash row(s)" in output
    assert "2 review row(s) removed" in output
    assert "Reopened 1 decided review item(s)" in output

    session = TestingSession()
    try:
        apps = list(session.scalars(select(Application).order_by(Application.id)).all())
        assert [app.id for app in apps] == [1, 2]

        clean = session.get(Application, 1)
        assert clean.status == "SUBMITTED"
        assert clean.review_item is None
        assert list(clean.runs) == []
        assert [doc.id for doc in clean.documents] == [clean_sheet_id, clean_photo_id]
        for document in clean.documents:
            assert document.ocr_result is None
            assert list(document.extracted_marks) == []
            assert document.aadhaar_record is None
            assert document.qr_result is None
            assert document.authenticity is None
            assert (root / "1" / document.stored_name).exists()

        seeded = session.get(Application, 2)
        assert seeded.status == "PENDING ADMIN REVIEW"
        review = session.get(ReviewItem, seeded_review_id)
        assert review.status == "open"
        assert review.decision_comment is None
        assert review.decided_by is None
        assert review.decided_at is None
        assert review.assigned_to is None
        assert session.get(ValidationRun, seeded_run_id) is not None
        assert [doc.id for doc in seeded.documents] == [seeded_doc_id]
        assert (root / "2" / seeded_doc.stored_name).exists()

        assert session.get(Application, rehearsal_id) is None
        assert session.get(Document, unmarked_doc_id) is None
        assert session.get(Document, rehearsal_doc_id) is None
        assert session.get(Document, rehearsal_second_id) is None
        assert not (root / str(rehearsal_id)).exists()
        assert not (root / "2" / unmarked_stored).exists()

        reuse_rows = list(session.scalars(select(DocumentReuseHash)).all())
        assert [(row.application_id, row.document_id) for row in reuse_rows] == [
            (2, seeded_doc_id)
        ]

        audit_rows = list(session.scalars(select(AuditLog)).all())
        assert [
            (row.action, row.application_id, row.entity_id) for row in audit_rows
        ] == [("application.submitted", 2, 2)]
        assert session.scalar(select(func.count()).select_from(DocumentAccessLog)) == 0
    finally:
        session.close()
