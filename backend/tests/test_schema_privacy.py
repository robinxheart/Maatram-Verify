from __future__ import annotations

import io
import json
from datetime import datetime, timezone

import fitz
from PIL import Image
from sqlalchemy import select

from app.core.config import rules
from app.models.access_log import DocumentAccessLog
from app.models.document import (
    Document,
    DocumentAuthenticity,
    DocumentQrResult,
    ExtractedMark,
    OcrResult,
)
from app.models.review import AuditLog, ReviewItem
from app.models.validation import Finding, ValidationRun
from app.services.audit import write_audit
from tests.conftest import TestingSession
from tests.payloads import application_payload

NUMBER = "123456789012"
SPACED = "1234 5678 9012"
MASKED = "XXXX XXXX 9012"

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


def _png(size: tuple[int, int] = (360, 480), colour=(226, 216, 196)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="PNG")
    return buffer.getvalue()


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


def _assert_student_safe(payload) -> None:
    keys = _all_keys(payload)
    for token in STUDENT_FORBIDDEN_TOKENS:
        offending = sorted(key for key in keys if token in key)
        assert not offending, (token, offending)
    text = json.dumps(payload)
    assert NUMBER not in text
    assert SPACED not in text


def _create_application(client, headers) -> int:
    response = client.post(
        "/api/applications", json=application_payload(), headers=headers
    )
    assert response.status_code == 201, response.text
    body = response.json()
    _assert_student_safe(body)
    return body["id"]


def _upload(
    client,
    headers,
    application_id: int,
    *,
    kind: str,
    name: str,
    data: bytes | None = None,
) -> dict:
    response = client.post(
        f"/api/applications/{application_id}/documents",
        headers=headers,
        data={"kind": kind},
        files={"file": (name, data or _png(), "image/png")},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    _assert_student_safe(body)
    return body["document"]


def _seed_sensitive_application(client, student_headers):
    application_id = _create_application(client, student_headers)
    marksheet = _upload(
        client,
        student_headers,
        application_id,
        kind="marksheet",
        name="sheet.png",
    )
    photo = _upload(
        client,
        student_headers,
        application_id,
        kind="photo",
        name="portrait.png",
        data=_png((300, 400)),
    )
    marksheet_id = marksheet["id"]
    photo_id = photo["id"]

    summary = {
        "verdict": f"All checks passed for Aadhaar {SPACED}.",
        "matched": 4,
        "mismatched": 0,
        "missing": 0,
        "extra": 0,
        "critical": 0,
        "warnings": 0,
        "subjects_on_sheet": 4,
        "marksheets": 1,
        "photos": 1,
        "supporting_documents": 0,
        "document_failures": 0,
        "photo_failures": 0,
        "photo_warnings": 0,
        "photo_metrics": [{"width": 300, "height": 400, "faces": 1, "brightness": 151.0}],
        "ocr_confidence": 91.4,
        "engine": "tesseract",
        "documents_read": 1,
        "identity_matrix": {
            "fields": [
                {
                    "field": "name",
                    "label": "Name",
                    "status": "match",
                    "detail": f"Agrees with the Aadhaar {NUMBER}",
                    "values": [
                        {
                            "source": "Application",
                            "kind": "application",
                            "document_id": None,
                            "filename": None,
                            "value": f"Test {SPACED}",
                            "status": "baseline",
                            "similarity": None,
                        },
                        {
                            "source": "Class 12 mark sheet",
                            "kind": "marksheet_12",
                            "document_id": marksheet_id,
                            "filename": "sheet.png",
                            "value": "Test Student",
                            "status": "match",
                            "similarity": 95.0,
                        },
                    ],
                }
            ],
            "checked": 1,
            "mismatched": 0,
        },
        "identity_mismatches": 0,
        "consistency_findings": 3,
        "authenticity": {
            "status": "completed",
            "config_version": rules()["authenticity"]["config_version"],
            "documents": [
                {
                    "document_id": marksheet_id,
                    "score": 84,
                    "band": "high",
                    "indicators": {"ela": {"triggered": True}},
                }
            ],
            "duplicates": [
                {
                    "document_id": marksheet_id,
                    "other_document_id": 999,
                    "other_application_id": 77,
                    "other_application_reference": "MV-OTHER-0001",
                    "match_type": "exact",
                }
            ],
            "reuse": [
                {
                    "document_id": marksheet_id,
                    "reuse_kind": "register_number",
                    "other_application_id": 77,
                    "other_application_reference": "MV-OTHER-0001",
                }
            ],
        },
        "documents": [
            {
                "id": marksheet_id,
                "kind": "marksheet_12",
                "label": "Class 12 mark sheet",
                "filename": f"sheet-{NUMBER}.png",
                "status": "pass",
                "findings": 2,
                "critical": 0,
                "warnings": 0,
                "classification": {"method": "override", "confidence": 100.0},
                "masked_aadhaar": None,
            }
        ],
    }

    session = TestingSession()
    try:
        marksheet_row = session.get(Document, marksheet_id)
        photo_row = session.get(Document, photo_id)
        assert marksheet_row is not None and photo_row is not None
        marksheet_row.original_filename = f"sheet-{NUMBER}.png"
        marksheet_row.classification = {
            "method": "override",
            "requested": "marksheet",
            "confidence": 100.0,
            "debug": NUMBER,
        }
        photo_row.duplicate_of_id = marksheet_id
        session.add(
            OcrResult(
                document_id=marksheet_id,
                engine="tesseract",
                status="completed",
                raw_text=f"RAW SECRET {NUMBER}",
                fields={
                    "kind": "marksheet_12",
                    "classification": {"kind": "marksheet_12", "score": 9},
                    "name": "Test Student",
                    "register_number": "REG123",
                    "exam_year": 2026,
                    "attributes": {
                        "aadhaar_number": SPACED,
                        "father_name": f"Aadhaar {NUMBER}",
                        "certificate_number_confidence": 77.7,
                        "qr_status": "match",
                        "checksum_valid": True,
                        "authenticity_score": 0.9,
                        "fraud_flag": False,
                        "engine": "tesseract",
                        "meta": {"internal": True},
                        "nested": {"confidence": 88, "safe": f"value {SPACED}"},
                    },
                    "warnings": ["INTERNAL WARNING DO NOT SHOW"],
                },
                confidence={"name": 91.2},
                page_count=1,
            )
        )
        run = ValidationRun(
            application_id=application_id,
            status="completed",
            overall="pass",
            summary=summary,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
        )
        session.add(run)
        session.flush()
        session.add(
            Finding(
                run_id=run.id,
                application_id=application_id,
                category="mark",
                field="Mathematics",
                subject_norm="Mathematics",
                result="match",
                entered_value=f"85 {SPACED}",
                uploaded_value="85",
                measured_value="85",
                required_value="85",
                difference=0.0,
                detail=f"Entered 85 matching the sheet for {NUMBER}.",
                severity="info",
                confidence=91.2,
                meta={
                    "document_id": marksheet_id,
                    "clause": "subject marks agree",
                    "qr_status": "match",
                },
                sort_order=0,
            )
        )
        session.add(
            DocumentAuthenticity(
                document_id=marksheet_id,
                score=84,
                band="high",
                indicators={
                    "ela": {
                        "name": "ela",
                        "triggered": True,
                        "strength": 0.8,
                        "reliable": True,
                        "explanation": "Error level analysis differs from a camera image.",
                        "evidence": {"ratio": 0.42},
                        "weight": 0.2,
                        "ignored": False,
                        "contribution": 0.16,
                    },
                    "metadata": {
                        "name": "metadata",
                        "triggered": False,
                        "strength": 0.0,
                        "reliable": False,
                        "explanation": "No EXIF metadata was available.",
                        "evidence": {},
                        "weight": 0.1,
                        "ignored": True,
                        "contribution": 0.0,
                    },
                },
                computed_at=datetime.now(timezone.utc),
                config_version=rules()["authenticity"]["config_version"],
            )
        )
        session.add(
            DocumentQrResult(
                document_id=marksheet_id,
                application_id=application_id,
                status="mismatch",
                status_text="QR content does not match document",
                detected=True,
                fields={"aadhaar_last4": {"qr": "9012", "document": "9012", "match": False}},
                qr_last4="9012",
                signature_status="not_verifiable",
                signature_status_text="Signature not verifiable offline",
                signature_verified=False,
                official_status="not_configured",
                official_confirmed=False,
                config_version=rules()["aadhaar"]["qr"]["config_version"],
                checked_at=datetime.now(timezone.utc),
            )
        )
        session.add(
            ExtractedMark(
                document_id=marksheet_id,
                application_id=application_id,
                subject_raw="Mathematics",
                subject_norm="Mathematics",
                marks_obtained=85,
                max_marks=100,
                grade="A",
                confidence=87.5,
                page=1,
                bbox={"x": 1, "y": 2},
            )
        )
        session.add(
            ReviewItem(
                application_id=application_id,
                run_id=run.id,
                status="open",
                priority=20,
                reasons=[f"Confirm details for {NUMBER}"],
            )
        )
        session.commit()
    finally:
        session.close()
    return application_id, marksheet_id, photo_id


def test_student_responses_use_allow_lists_on_every_endpoint(
    client, student_headers, admin_headers, monkeypatch
):
    from app.api.routes import applications as applications_route

    application_id, marksheet_id, photo_id = _seed_sensitive_application(
        client, student_headers
    )

    listing = client.get("/api/applications", headers=student_headers)
    assert listing.status_code == 200
    _assert_student_safe(listing.json())

    student_detail = client.get(
        f"/api/applications/{application_id}", headers=student_headers
    )
    assert student_detail.status_code == 200
    student_body = student_detail.json()
    _assert_student_safe(student_body)
    assert "review" not in student_body
    assert len(student_body["documents"]) == 2
    for document in student_body["documents"]:
        assert "classification" not in document
        assert "duplicate_of_id" not in document
    assert student_body["latest_run"]["findings"]
    for finding in student_body["latest_run"]["findings"]:
        assert "confidence" not in finding
        assert "meta" not in finding
    for mark in student_body["extracted_marks"]:
        assert "confidence" not in mark
    summary = student_body["latest_run"]["summary"]
    assert summary["verdict"].startswith("All checks passed")
    assert MASKED in summary["verdict"]
    assert summary["matched"] == 4
    assert summary["photo_metrics"][0]["faces"] == 1
    matrix = summary["identity_matrix"]
    assert matrix["checked"] == 1
    assert "similarity" not in matrix["fields"][0]["values"][0]
    assert "classification" not in student_body["latest_run"]["summary"]["documents"][0]
    assert "authenticity" not in summary
    for forbidden in ("score", "band", "indicators", "duplicate", "qr", "authenticity"):
        assert all(
            forbidden not in key for key in _all_keys(student_body)
        ), forbidden
    assert MASKED in summary["documents"][0]["filename"]

    extracted = client.get(
        f"/api/documents/{marksheet_id}/extracted", headers=student_headers
    )
    assert extracted.status_code == 200
    _assert_student_safe(extracted.json())

    meta = client.get(f"/api/documents/{marksheet_id}/meta", headers=student_headers)
    assert meta.status_code == 200
    meta_body = meta.json()
    _assert_student_safe(meta_body)
    assert "classification" not in meta_body
    assert "duplicate_of_id" not in meta_body

    access = client.get(
        f"/api/applications/{application_id}/document-access",
        headers=student_headers,
    )
    assert access.status_code == 200, access.text
    _assert_student_safe(access.json())
    notifications = client.get("/api/notifications", headers=student_headers)
    assert notifications.status_code == 200, notifications.text
    _assert_student_safe(notifications.json())

    report = client.get(
        f"/api/applications/{application_id}/report.pdf", headers=student_headers
    )
    assert report.status_code == 200
    assert report.content.startswith(b"%PDF-")
    document = fitz.open(stream=report.content, filetype="pdf")
    try:
        report_text = "\n".join(page.get_text() for page in document)
    finally:
        document.close()
    assert "Authenticity summary" not in report_text
    assert NUMBER not in report_text
    assert SPACED not in report_text

    admin_detail = client.get(
        f"/api/applications/{application_id}", headers=admin_headers
    )
    assert admin_detail.status_code == 200
    admin_body = admin_detail.json()
    assert NUMBER not in json.dumps(admin_body)
    assert SPACED not in json.dumps(admin_body)
    assert admin_body["review"]["status"] == "open"
    admin_marksheet = next(
        document for document in admin_body["documents"] if document["id"] == marksheet_id
    )
    admin_photo = next(
        document for document in admin_body["documents"] if document["id"] == photo_id
    )
    assert admin_marksheet["classification"]["method"] == "override"
    assert admin_marksheet["authenticity"]["score"] == 84
    assert admin_marksheet["authenticity"]["band"] == "high"
    assert admin_marksheet["authenticity"]["indicators"]["ela"]["triggered"] is True
    assert admin_marksheet["qr_result"]["status_text"] == "QR content does not match document"
    assert admin_marksheet["duplicates"][0]["other_application_reference"] == "MV-OTHER-0001"
    assert admin_marksheet["reuse"][0]["reuse_kind"] == "register_number"
    assert admin_photo["authenticity"] is None
    assert admin_photo["duplicate_of_id"] == marksheet_id
    assert admin_body["latest_run"]["summary"]["engine"] == "tesseract"
    assert admin_body["latest_run"]["summary"]["ocr_confidence"] == 91.4
    assert admin_body["latest_run"]["summary"]["authenticity"]["documents"][0]["score"] == 84
    assert NUMBER not in json.dumps(admin_body["latest_run"]["summary"]["authenticity"])
    assert SPACED not in json.dumps(admin_body["latest_run"]["summary"]["authenticity"])
    admin_matrix = admin_body["latest_run"]["summary"]["identity_matrix"]
    assert admin_matrix["fields"][0]["values"][1]["similarity"] == 95.0
    assert (
        "classification"
        in admin_body["latest_run"]["summary"]["documents"][0]
    )
    admin_finding = admin_body["latest_run"]["findings"][0]
    assert admin_finding["confidence"] == 91.2
    assert admin_finding["meta"]["clause"] == "subject marks agree"
    assert admin_body["extracted_marks"][0]["confidence"] == 87.5

    admin_meta = client.get(
        f"/api/documents/{marksheet_id}/meta", headers=admin_headers
    )
    assert admin_meta.status_code == 200
    assert admin_meta.json()["classification"]["method"] == "override"
    assert admin_meta.json()["duplicate_of_id"] is None
    assert admin_meta.json()["authenticity"]["score"] == 84
    assert admin_meta.json()["qr_result"]["status_text"] == "QR content does not match document"

    admin_extracted = client.get(
        f"/api/documents/{marksheet_id}/extracted", headers=admin_headers
    )
    assert admin_extracted.status_code == 200
    assert admin_extracted.json()["authenticity"]["band"] == "high"
    assert admin_extracted.json()["qr_result"]["status"] == "mismatch"
    assert extracted.status_code == 200
    assert "authenticity" not in extracted.json()
    assert "qr_result" not in extracted.json()

    monkeypatch.setattr(applications_route, "run_validation", lambda *a, **k: None)
    validated = client.post(
        f"/api/applications/{application_id}/validate", headers=student_headers
    )
    assert validated.status_code == 202, validated.text
    _assert_student_safe(validated.json())
    assert "review" not in validated.json()


def test_application_and_report_ownership_denials_are_logged(
    client,
    student,
    other_student,
    student_headers,
    other_headers,
):
    application_id = _create_application(client, student_headers)
    _upload(
        client,
        student_headers,
        application_id,
        kind="marksheet",
        name="sheet.png",
    )

    assert (
        client.get(
            f"/api/applications/{application_id}", headers=other_headers
        ).status_code
        == 403
    )
    anonymous_detail = client.get(f"/api/applications/{application_id}")
    assert anonymous_detail.status_code == 401
    assert anonymous_detail.headers["www-authenticate"] == "Bearer"

    assert (
        client.get(
            f"/api/applications/{application_id}/report.pdf",
            headers=other_headers,
        ).status_code
        == 403
    )
    anonymous_report = client.get(f"/api/applications/{application_id}/report.pdf")
    assert anonymous_report.status_code == 401
    assert anonymous_report.headers["www-authenticate"] == "Bearer"

    assert (
        client.post(
            f"/api/applications/{application_id}/validate",
            headers=other_headers,
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/applications/{application_id}", headers=other_headers
        ).status_code
        == 403
    )
    denied_upload = client.post(
        f"/api/applications/{application_id}/documents",
        headers=other_headers,
        data={"kind": "marksheet"},
        files={"file": ("other.png", _png(), "image/png")},
    )
    assert denied_upload.status_code == 403

    session = TestingSession()
    try:
        rows = list(
            session.scalars(
                select(DocumentAccessLog).order_by(DocumentAccessLog.id)
            )
        )
    finally:
        session.close()

    assert [row.action for row in rows] == ["denied"] * 7
    assert all(row.application_id == application_id for row in rows)
    assert all(row.document_id is None for row in rows)
    assert all(row.filename is None for row in rows)
    assert rows[0].user_id == other_student["id"]
    assert rows[0].user_role == "student"
    assert rows[1].user_id is None
    assert rows[1].user_role == "anonymous"
    assert rows[2].user_id == other_student["id"]
    assert rows[3].user_id is None
    assert rows[3].user_role == "anonymous"
    assert all(
        row.user_id == other_student["id"] for row in (rows[4], rows[5], rows[6])
    )
    assert all(row.user_id != student["id"] for row in rows)


def test_audit_details_redact_aadhaar_before_storage_and_on_read(
    client, admin_headers, student_headers, admin
):
    session = TestingSession()
    try:
        write_audit(
            session,
            action="test.redaction",
            entity_type="application",
            actor_id=admin["id"],
            actor_email=admin["email"],
            detail={
                "note": f"Aadhaar {NUMBER} checked",
                "spaced": f"Aadhaar {SPACED} checked",
                "nested": {
                    "values": [f"value {NUMBER}", f"value {SPACED}"],
                    "count": 3,
                    "flag": True,
                },
            },
        )
        # Simulate a legacy row written before redaction existed.
        session.add(
            AuditLog(
                action="legacy.redaction",
                entity_type="application",
                actor_email=admin["email"],
                detail={"note": f"legacy {NUMBER}", "count": 2},
                created_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
        stored = session.scalars(
            select(AuditLog).where(AuditLog.action == "test.redaction")
        ).one()
        serialized = json.dumps(stored.detail)
        assert NUMBER not in serialized
        assert SPACED not in serialized
        assert MASKED in stored.detail["note"]
        assert stored.detail["nested"]["count"] == 3
        assert stored.detail["nested"]["flag"] is True
        assert all(NUMBER not in value for value in stored.detail["nested"]["values"])
    finally:
        session.close()

    page = client.get("/api/admin/audit", headers=admin_headers)
    assert page.status_code == 200
    body = page.json()
    serialized_page = json.dumps(body)
    assert NUMBER not in serialized_page
    assert SPACED not in serialized_page
    legacy = next(
        entry for entry in body["items"] if entry["action"] == "legacy.redaction"
    )
    assert MASKED in legacy["detail"]["note"]
    assert legacy["detail"]["count"] == 2
    assert (
        client.get("/api/admin/audit", headers=student_headers).status_code == 403
    )
