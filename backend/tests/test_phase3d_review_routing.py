from __future__ import annotations

import json
from collections import Counter

from sqlalchemy import delete, select

from app.core.config import rules
from app.models.application import Application
from app.models.base import utcnow
from app.models.document import (
    Document,
    DocumentAuthenticity,
    DocumentQrResult,
)
from app.models.enums import (
    ADMIN_NOTIFICATION_EVENTS,
    CanonicalStatus,
    NotificationEvent,
    Result,
    ReviewStatus,
    Role,
    Severity,
)
from app.models.notification import Notification, NotificationOutbox
from app.models.review import ReviewItem
from app.models.status_history import ApplicationStatusHistory
from app.models.validation import ValidationRun
from app.services import validation as validation_service
from app.services.comparison import Check
from app.services.status import change_status
from app.validators.aadhaar import (
    QR_STATUS_MISMATCH,
    SIGNATURE_STATUS_NOT_VERIFIABLE,
)
from tests.conftest import TestingSession
from tests.payloads import application_payload
from tests.test_authenticity_phase3b import (
    _mark_sheet,
    _new_application,
    _patch_ocr,
    _pdf_text,
    _upload,
    _validate,
)
from tests.test_documents_phase2 import (
    fake_aadhaar,
    make_png,
    synthetic_aadhaar,
)
from tests.test_qr_phase3c import (
    _aadhaar_extraction,
    _run_validation,
    _xml_payload,
)

NEUTRAL_PUBLIC_REASON = "Your application needs additional verification"

STUDENT_FORBIDDEN_TOKENS = (
    "confidence",
    "checksum",
    "qr",
    "classification",
    "authenticity",
    "fraud",
    "engine",
    "meta",
    "similarity",
    "review",
    "duplicate",
    "score",
    "band",
    "indicators",
)


def _all_keys(value) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            keys.add(str(key).lower())
            keys.update(_all_keys(item))
    elif isinstance(value, list):
        for item in value:
            keys.update(_all_keys(item))
    return keys


def _assert_student_private(payload) -> None:
    keys = _all_keys(payload)
    for token in STUDENT_FORBIDDEN_TOKENS:
        offending = sorted(key for key in keys if token in key)
        assert not offending, (token, offending)


def _purge_notifications(db) -> None:
    db.execute(delete(NotificationOutbox))
    db.execute(delete(Notification))
    db.commit()
    db.expire_all()


def _processing_application(client, headers, db):
    response = client.post(
        "/api/applications", json=application_payload(), headers=headers
    )
    assert response.status_code == 201, response.text
    application_id = response.json()["id"]
    _purge_notifications(db)
    application = db.get(Application, application_id)
    assert application is not None
    change_status(
        application,
        CanonicalStatus.processing,
        None,
        "Verification checks are running.",
    )
    run = ValidationRun(
        application_id=application.id,
        status="running",
        overall=None,
        summary={},
    )
    db.add(run)
    db.commit()
    _purge_notifications(db)
    return application, run


def _review_for(db, application_id: int) -> ReviewItem:
    item = db.scalar(
        select(ReviewItem).where(ReviewItem.application_id == application_id)
    )
    assert item is not None
    return item


def _latest_history(db, application_id: int) -> ApplicationStatusHistory:
    rows = db.scalars(
        select(ApplicationStatusHistory)
        .where(ApplicationStatusHistory.application_id == application_id)
        .order_by(ApplicationStatusHistory.id)
    ).all()
    assert rows
    return rows[-1]


def _notifications_for(db, application_id: int) -> list[Notification]:
    return list(
        db.scalars(
            select(Notification).where(
                Notification.application_id == application_id
            )
        )
    )


def _assert_neutral_student_notifications(rows: list[Notification]) -> None:
    student_rows = [
        row for row in rows if row.recipient_role == Role.student.value
    ]
    assert student_rows
    for row in student_rows:
        text = " ".join(
            [row.title_en, row.message_en, row.title_ta, row.message_ta]
        ).lower()
        for token in (
            "score",
            "high band",
            "authenticity",
            "duplicate",
            "suspicious",
            "qr content",
        ):
            assert token not in text, (token, row.message_en)


def _add_document(db, application: Application, filename: str) -> Document:
    document = Document(
        application_id=application.id,
        kind="marksheet_12",
        original_filename=filename,
        stored_name=f"{filename}-{application.id}.enc",
        mime_type="image/png",
        size_bytes=128,
        sha256="0" * 64,
        uploaded_by_id=application.student_id,
        encrypted=True,
    )
    db.add(document)
    db.flush()
    return document


def test_high_authenticity_band_routes_to_pending_admin_review(
    client, student_headers, db
):
    application, run = _processing_application(client, student_headers, db)
    run.summary = {
        "authenticity": {
            "status": "completed",
            "config_version": rules()["authenticity"]["config_version"],
            "documents": [
                {
                    "document_id": 41,
                    "kind": "marksheet_12",
                    "status": "completed",
                    "score": 82,
                    "band": "high",
                }
            ],
            "duplicates": [],
            "reuse": [],
        }
    }
    validation_service._sync_review(
        db, application, run, [], ["Existing review reason."]
    )
    db.commit()

    assert application.status == CanonicalStatus.pending_admin_review.value
    review = _review_for(db, application.id)
    assert review.status == ReviewStatus.open.value
    assert review.priority == 20
    assert review.run_id == run.id
    assert review.decision_comment is None
    assert review.decided_by is None
    assert review.decided_at is None
    assert "Authenticity band is High for document #41" in review.reasons[0]
    assert "Existing review reason." in review.reasons

    history = _latest_history(db, application.id)
    assert history.to_status == CanonicalStatus.pending_admin_review.value
    assert history.public_reason == NEUTRAL_PUBLIC_REASON
    assert history.reason.startswith("Additional verification required: ")
    assert "Authenticity band is High" in history.reason
    assert all(
        row.to_status != CanonicalStatus.rejected.value
        for row in db.scalars(
            select(ApplicationStatusHistory).where(
                ApplicationStatusHistory.application_id == application.id
            )
        )
    )

    rows = _notifications_for(db, application.id)
    counts = Counter(row.event_type for row in rows)
    assert counts[NotificationEvent.pending_review.value] == 1
    assert counts[NotificationEvent.suspicious_document.value] == 1
    assert NotificationEvent.verification_failure.value not in counts
    assert NotificationEvent.rejected.value not in counts
    assert {
        row.event_type
        for row in rows
        if row.recipient_role == Role.admin.value
    } <= {event.value for event in ADMIN_NOTIFICATION_EVENTS}
    _assert_neutral_student_notifications(rows)


def test_qr_mismatch_check_routes_to_review_and_keeps_document_mismatch(
    client, student_headers, db
):
    application, run = _processing_application(client, student_headers, db)
    trigger_reason = f"QR code: {QR_STATUS_MISMATCH}."
    checks = [
        Check(
            category="identity",
            field="QR code",
            result=Result.mismatch.value,
            severity=Severity.critical.value,
            detail=QR_STATUS_MISMATCH,
            meta={
                "clause": "the Aadhaar QR code does not match the printed number",
                "qr_result": {
                    "status": "mismatch",
                    "status_text": QR_STATUS_MISMATCH,
                },
            },
        )
    ]
    validation_service._sync_review(
        db, application, run, checks, ["Existing review reason."]
    )
    db.commit()

    assert application.status == CanonicalStatus.pending_admin_review.value
    review = _review_for(db, application.id)
    assert review.status == ReviewStatus.open.value
    assert review.priority == 20
    assert review.reasons[0] == trigger_reason
    assert review.reasons[1:] == ["Existing review reason."]

    history = _latest_history(db, application.id)
    assert history.to_status == CanonicalStatus.pending_admin_review.value
    assert history.public_reason == NEUTRAL_PUBLIC_REASON
    assert trigger_reason in history.reason

    rows = _notifications_for(db, application.id)
    counts = Counter(row.event_type for row in rows)
    assert counts[NotificationEvent.pending_review.value] == 1
    assert counts[NotificationEvent.verification_failure.value] == 1
    assert counts[NotificationEvent.document_mismatch.value] == 1
    assert NotificationEvent.suspicious_document.value not in counts
    assert NotificationEvent.rejected.value not in counts
    _assert_neutral_student_notifications(rows)


def test_duplicate_and_reuse_checks_route_to_review_and_dedupe_events(
    client, student_headers, db
):
    application, run = _processing_application(client, student_headers, db)
    checks = [
        Check(
            category="duplicate",
            field="Duplicate across applications",
            result=Result.pending.value,
            severity=Severity.info.value,
            detail="Document #7 matches document #1 in MV-OTHER-0001.",
            meta={
                "document_id": 7,
                "other_document_id": 1,
                "other_application_id": 9,
                "other_application_reference": "MV-OTHER-0001",
                "match_type": "exact",
            },
        ),
        Check(
            category="duplicate",
            field="Register number reused across applications",
            result=Result.pending.value,
            severity=Severity.info.value,
            detail="Register number on document #7 also matches document #1.",
            meta={
                "document_id": 7,
                "other_document_id": 1,
                "other_application_id": 9,
                "other_application_reference": "MV-OTHER-0001",
                "reuse_kind": "register_number",
            },
        ),
        Check(
            category="mark",
            field="Mathematics",
            result=Result.mismatch.value,
            severity=Severity.info.value,
            detail="Entered marks differ from the sheet.",
        ),
    ]
    validation_service._sync_review(
        db, application, run, checks, ["Existing review reason."]
    )
    db.commit()

    assert application.status == CanonicalStatus.pending_admin_review.value
    review = _review_for(db, application.id)
    assert review.status == ReviewStatus.open.value
    assert review.priority == 20
    assert review.reasons[:2] == [
        "A document duplicates a file uploaded in another application.",
        "A document value is reused across applications.",
    ]
    assert review.reasons[2:] == ["Existing review reason."]

    history = _latest_history(db, application.id)
    assert history.to_status == CanonicalStatus.pending_admin_review.value
    assert history.public_reason == NEUTRAL_PUBLIC_REASON
    assert "duplicates a file uploaded in another application" in history.reason
    assert "reused across applications" in history.reason

    rows = _notifications_for(db, application.id)
    counts = Counter(row.event_type for row in rows)
    assert counts[NotificationEvent.pending_review.value] == 1
    assert counts[NotificationEvent.suspicious_document.value] == 1
    assert counts[NotificationEvent.verification_failure.value] == 1
    assert counts[NotificationEvent.document_mismatch.value] == 1
    assert NotificationEvent.rejected.value not in counts
    assert {
        row.event_type
        for row in rows
        if row.recipient_role == Role.admin.value
    } <= {event.value for event in ADMIN_NOTIFICATION_EVENTS}
    _assert_neutral_student_notifications(rows)


def test_persisted_qr_mismatch_triggers_review_without_summary(
    client, student_headers, db
):
    application, run = _processing_application(client, student_headers, db)
    document = _add_document(db, application, "persisted-qr.png")
    db.add(
        DocumentQrResult(
            document_id=document.id,
            application_id=application.id,
            status="mismatch",
            status_text=QR_STATUS_MISMATCH,
            detected=True,
            fields={
                "aadhaar_last4": {
                    "qr": "9012",
                    "document": "9012",
                    "match": False,
                }
            },
            qr_last4="9012",
            signature_status="not_verifiable",
            signature_status_text=SIGNATURE_STATUS_NOT_VERIFIABLE,
            signature_verified=False,
            official_status="not_configured",
            official_confirmed=False,
            config_version=rules()["aadhaar"]["qr"]["config_version"],
            checked_at=utcnow(),
        )
    )
    db.commit()

    validation_service._sync_review(db, application, run, [], [])
    db.commit()

    assert application.status == CanonicalStatus.pending_admin_review.value
    review = _review_for(db, application.id)
    assert review.priority == 20
    assert review.reasons == [f"QR code: {QR_STATUS_MISMATCH}."]
    history = _latest_history(db, application.id)
    assert history.public_reason == NEUTRAL_PUBLIC_REASON
    counts = Counter(
        row.event_type for row in _notifications_for(db, application.id)
    )
    assert counts[NotificationEvent.pending_review.value] == 1
    assert counts[NotificationEvent.verification_failure.value] == 1
    assert NotificationEvent.rejected.value not in counts


def test_persisted_high_band_triggers_review_without_summary(
    client, student_headers, db
):
    application, run = _processing_application(client, student_headers, db)
    document = _add_document(db, application, "persisted-high.png")
    db.add(
        DocumentAuthenticity(
            document_id=document.id,
            score=88,
            band="high",
            indicators={},
            computed_at=utcnow(),
            config_version=rules()["authenticity"]["config_version"],
        )
    )
    db.commit()

    validation_service._sync_review(db, application, run, [], [])
    db.commit()

    assert application.status == CanonicalStatus.pending_admin_review.value
    review = _review_for(db, application.id)
    assert review.priority == 20
    assert review.reasons == [
        f"Authenticity band is High for document #{document.id} (score 88)."
    ]
    history = _latest_history(db, application.id)
    assert history.public_reason == NEUTRAL_PUBLIC_REASON
    assert "Authenticity band is High" in history.reason
    counts = Counter(
        row.event_type for row in _notifications_for(db, application.id)
    )
    assert counts[NotificationEvent.pending_review.value] == 1
    assert counts[NotificationEvent.suspicious_document.value] == 1
    assert NotificationEvent.rejected.value not in counts


def test_cross_application_duplicate_and_reuse_full_flow_admin_panel_queue_and_pdf(
    client, student_headers, other_headers, admin_headers, monkeypatch
):
    number = synthetic_aadhaar()
    sheet_bytes = make_png((1240, 1754), pattern="sheet")
    photo_one = make_png((360, 480), colour=(220, 205, 190), pattern="portrait")
    photo_two = make_png((360, 480), colour=(170, 190, 210), pattern="blocks")
    aadhaar_one = make_png((640, 480), pattern="diagonal")
    aadhaar_two = make_png((640, 480), pattern="sheet")
    register = "REG2026D099"
    payload = application_payload()
    payload["class_12"]["register_number"] = register

    _patch_ocr(
        monkeypatch,
        marksheet=_mark_sheet(register),
        supporting={"aadhaar": fake_aadhaar(number)},
    )

    first_id, first_reference = _new_application(
        client, student_headers, payload=payload
    )
    _upload(
        client, student_headers, first_id, "marksheet", "sheet.png", sheet_bytes
    )
    _upload(client, student_headers, first_id, "photo", "photo.png", photo_one)
    _upload(
        client,
        student_headers,
        first_id,
        "aadhaar",
        "aadhaar.png",
        aadhaar_one,
    )
    _validate(client, student_headers, first_id)

    second_id, _ = _new_application(client, other_headers, payload=payload)
    second_marksheet_id = _upload(
        client, other_headers, second_id, "marksheet", "sheet.png", sheet_bytes
    )
    _upload(client, other_headers, second_id, "photo", "photo.png", photo_two)
    second_aadhaar_id = _upload(
        client, other_headers, second_id, "aadhaar", "aadhaar.png", aadhaar_two
    )
    _validate(client, other_headers, second_id)

    student_detail = client.get(
        f"/api/applications/{second_id}", headers=other_headers
    )
    assert student_detail.status_code == 200, student_detail.text
    student_body = student_detail.json()
    assert student_body["status"] == CanonicalStatus.pending_admin_review.value
    assert any(
        row["status"] == CanonicalStatus.pending_admin_review.value
        and row["public_reason"] == NEUTRAL_PUBLIC_REASON
        for row in student_body["status_history"]
    )
    assert all(
        row["status"] != CanonicalStatus.rejected.value
        for row in student_body["status_history"]
    )
    _assert_student_private(student_body)
    assert "authenticity" not in student_body["latest_run"]["summary"]
    assert number not in json.dumps(student_body)
    for document in student_body["documents"]:
        assert "authenticity" not in document
        assert "qr_result" not in document
        assert "duplicates" not in document
        assert "reuse" not in document

    student_list = client.get("/api/applications", headers=other_headers)
    assert student_list.status_code == 200
    _assert_student_private(student_list.json())
    for document_id in (second_marksheet_id, second_aadhaar_id):
        extracted = client.get(
            f"/api/documents/{document_id}/extracted", headers=other_headers
        )
        assert extracted.status_code == 200
        _assert_student_private(extracted.json())
        meta = client.get(f"/api/documents/{document_id}/meta", headers=other_headers)
        assert meta.status_code == 200
        _assert_student_private(meta.json())
    student_notifications = client.get(
        "/api/notifications", headers=other_headers
    )
    assert student_notifications.status_code == 200
    assert "score" not in student_notifications.text.lower()
    assert "band" not in student_notifications.text.lower()
    assert "authenticity" not in student_notifications.text.lower()
    assert "duplicate" not in student_notifications.text.lower()

    admin_detail = client.get(
        f"/api/applications/{second_id}", headers=admin_headers
    )
    assert admin_detail.status_code == 200, admin_detail.text
    admin_body = admin_detail.json()
    assert admin_body["status"] == CanonicalStatus.pending_admin_review.value
    assert admin_body["review"]["status"] == ReviewStatus.open.value
    assert admin_body["review"]["priority"] == 20
    assert any(
        "duplicates" in reason or "reused" in reason
        for reason in admin_body["review"]["reasons"]
    )
    documents = {doc["id"]: doc for doc in admin_body["documents"]}
    sheet_doc = documents[second_marksheet_id]
    assert isinstance(sheet_doc["authenticity"]["score"], int)
    assert sheet_doc["authenticity"]["band"] in {"low", "medium", "high"}
    assert isinstance(sheet_doc["authenticity"]["indicators"], dict)
    assert any(
        match["other_application_id"] == first_id
        and match["other_application_reference"] == first_reference
        and match["match_type"] == "exact"
        for match in sheet_doc["duplicates"]
    )
    assert any(
        match["reuse_kind"] == "register_number"
        for match in sheet_doc["reuse"]
    )
    aadhaar_doc = documents[second_aadhaar_id]
    assert any(
        match["reuse_kind"] == "aadhaar"
        and match["other_application_id"] == first_id
        for match in aadhaar_doc["reuse"]
    )
    assert number not in json.dumps(admin_body)

    admin_extracted = client.get(
        f"/api/documents/{second_marksheet_id}/extracted", headers=admin_headers
    )
    assert admin_extracted.status_code == 200
    assert (
        admin_extracted.json()["authenticity"]["score"]
        == sheet_doc["authenticity"]["score"]
    )
    assert isinstance(
        admin_extracted.json()["authenticity"]["indicators"], dict
    )
    admin_meta = client.get(
        f"/api/documents/{second_marksheet_id}/meta", headers=admin_headers
    )
    assert admin_meta.status_code == 200
    assert admin_meta.json()["authenticity"]["band"] == sheet_doc["authenticity"]["band"]

    queue = client.get("/api/admin/reviews", headers=admin_headers)
    assert queue.status_code == 200, queue.text
    queue_item = next(
        item for item in queue.json()["items"] if item["application_id"] == second_id
    )
    assert queue_item["high_risk"] is True
    assert all(isinstance(item["high_risk"], bool) for item in queue.json()["items"])

    session = TestingSession()
    try:
        rows = session.scalars(
            select(Notification).where(Notification.application_id == second_id)
        ).all()
        counts = Counter(row.event_type for row in rows)
        assert counts[NotificationEvent.pending_review.value] == 1
        assert counts[NotificationEvent.suspicious_document.value] == 1
        assert counts[NotificationEvent.verification_failure.value] == 1
        assert NotificationEvent.rejected.value not in counts
    finally:
        session.close()

    student_pdf = _pdf_text(client, other_headers, second_id)
    admin_pdf = _pdf_text(client, admin_headers, second_id)
    assert "Authenticity summary" not in student_pdf
    assert "Cross-application duplicates" not in student_pdf
    assert "Reused values across applications" not in student_pdf
    assert first_reference not in student_pdf
    assert "Authenticity summary" in admin_pdf
    assert "Cross-application duplicates" in admin_pdf
    assert "Reused values across applications" in admin_pdf
    assert first_reference in admin_pdf
    assert number not in student_pdf
    assert number not in admin_pdf


def test_qr_mismatch_full_flow_routes_to_review_admin_panel_queue_and_pdf(
    client, student_headers, admin_headers, monkeypatch
):
    number = synthetic_aadhaar()
    other = synthetic_aadhaar("11234567890")
    extraction = _aadhaar_extraction(number, qr_payload=_xml_payload(other))
    (
        application_id,
        student_body,
        admin_body,
        aadhaar_document_id,
    ) = _run_validation(
        client, student_headers, admin_headers, monkeypatch, extraction
    )

    assert student_body["status"] == CanonicalStatus.pending_admin_review.value
    assert any(
        row["status"] == CanonicalStatus.pending_admin_review.value
        and row["public_reason"] == NEUTRAL_PUBLIC_REASON
        for row in student_body["status_history"]
    )
    assert all(
        row["status"] != CanonicalStatus.rejected.value
        for row in student_body["status_history"]
    )
    _assert_student_private(student_body)
    assert "authenticity" not in student_body["latest_run"]["summary"]
    assert number not in json.dumps(student_body)

    assert admin_body["status"] == CanonicalStatus.pending_admin_review.value
    assert admin_body["review"]["status"] == ReviewStatus.open.value
    assert admin_body["review"]["priority"] == 20
    assert any("QR code" in reason for reason in admin_body["review"]["reasons"])
    aadhaar_doc = next(
        doc for doc in admin_body["documents"] if doc["id"] == aadhaar_document_id
    )
    assert aadhaar_doc["qr_result"]["status"] == "mismatch"
    assert aadhaar_doc["qr_result"]["status_text"] == QR_STATUS_MISMATCH
    assert isinstance(aadhaar_doc["authenticity"]["score"], int)
    assert isinstance(aadhaar_doc["authenticity"]["indicators"], dict)
    assert "authenticity" in admin_body["latest_run"]["summary"]
    assert number not in json.dumps(admin_body)

    admin_extracted = client.get(
        f"/api/documents/{aadhaar_document_id}/extracted", headers=admin_headers
    )
    assert admin_extracted.status_code == 200
    assert admin_extracted.json()["qr_result"]["status"] == "mismatch"
    assert isinstance(admin_extracted.json()["authenticity"]["indicators"], dict)

    queue = client.get("/api/admin/reviews", headers=admin_headers)
    assert queue.status_code == 200, queue.text
    queue_item = next(
        item for item in queue.json()["items"] if item["application_id"] == application_id
    )
    assert queue_item["high_risk"] is True

    session = TestingSession()
    try:
        rows = session.scalars(
            select(Notification).where(
                Notification.application_id == application_id
            )
        ).all()
        counts = Counter(row.event_type for row in rows)
        assert counts[NotificationEvent.pending_review.value] == 1
        assert counts[NotificationEvent.verification_failure.value] == 1
        assert NotificationEvent.rejected.value not in counts
        admin_events = {
            row.event_type
            for row in rows
            if row.recipient_role == Role.admin.value
        }
        assert admin_events <= {
            event.value for event in ADMIN_NOTIFICATION_EVENTS
        }
        student_rows = [
            row for row in rows if row.recipient_role == Role.student.value
        ]
        assert student_rows
        for row in student_rows:
            text = " ".join(
                [row.title_en, row.message_en, row.title_ta, row.message_ta]
            ).lower()
            for token in ("score", "band", "authenticity", "duplicate", "suspicious"):
                assert token not in text, (token, row.message_en)
    finally:
        session.close()

    student_pdf = _pdf_text(client, student_headers, application_id)
    admin_pdf = _pdf_text(client, admin_headers, application_id)
    assert "Authenticity summary" not in student_pdf
    assert number not in student_pdf
    assert "Authenticity summary" in admin_pdf
    assert QR_STATUS_MISMATCH in admin_pdf
    assert number not in admin_pdf
    assert other not in admin_pdf
