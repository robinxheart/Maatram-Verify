from __future__ import annotations

import io
import json
from datetime import date, timedelta

import pytest
from PIL import Image
from sqlalchemy import select

from app.models.application import Application
from app.models.decision import ApplicationDecision
from app.models.enums import (
    CanonicalStatus,
    NotificationEvent,
    Role,
    RunStatus,
)
from app.models.notification import Notification
from app.models.review import AuditLog, ReviewItem
from app.models.validation import ValidationRun
from app.ocr.types import Extraction, Field, OcrPage
from app.services import validation as validation_service
from app.services import settings as settings_service
from app.services.comparison import Check
from app.services import decisions as decision_service
from app.validators.aadhaar import QR_STATUS_MISMATCH
from tests.conftest import TestingSession
from tests.payloads import application_payload
from tests.test_phase3d_review_routing import _processing_application
from tests.test_reviews import _review
from tests.test_validation_api import (
    attach_documents,
    create_application,
    failing_photo,
    fake_extraction,
    passing_photo,
)

FORBIDDEN_STUDENT_TOKENS = (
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
NUMBER = "123456789012"
SPACED = "1234 5678 9012"
MASKED = "XXXX XXXX 9012"

TRACE_KEYS = {
    "rule_id",
    "required",
    "found",
    "status",
    "passed",
    "effect",
    "reason_en",
    "reason_ta",
}


@pytest.fixture(autouse=True)
def _default_photo(monkeypatch):
    monkeypatch.setattr(
        validation_service,
        "analyze_photo",
        lambda data, mime_type=None: passing_photo(),
    )


def eligible_payload(marks: list[dict] | None = None) -> dict:
    payload = application_payload()
    payload["class_12"]["marks"] = marks or [
        {"subject": "Mathematics", "marks_obtained": 85, "max_marks": 100},
        {"subject": "English", "marks_obtained": 92, "max_marks": 100},
        {"subject": "Physics", "marks_obtained": 81, "max_marks": 100},
        {"subject": "Chemistry", "marks_obtained": 79, "max_marks": 100},
        {"subject": "Computer Science", "marks_obtained": 92, "max_marks": 100},
    ]
    return payload


BELOW_MINIMUM_MARKS = [
    {"subject": "Mathematics", "marks_obtained": 60, "max_marks": 100},
    {"subject": "English", "marks_obtained": 92, "max_marks": 100},
    {"subject": "Physics", "marks_obtained": 81, "max_marks": 100},
    {"subject": "Chemistry", "marks_obtained": 79, "max_marks": 100},
    {"subject": "Computer Science", "marks_obtained": 80, "max_marks": 100},
]


def _setup_application(client, headers, payload: dict | None = None) -> int:
    application_id = create_application(
        client, headers, payload if payload is not None else eligible_payload()
    )
    attach_documents(client, headers, application_id)
    return application_id


def _extraction(
    *,
    math=85,
    computer_science=92,
    low_confidence: tuple[str, ...] = (),
    name: str = "Test Student",
    register_number: str = "REG2026A014",
) -> Extraction:
    extraction = fake_extraction(math=math, computer_science=computer_science)
    extraction.name = Field(value=name, confidence=95.0, page=1)
    extraction.register_number = Field(
        value=register_number, confidence=94.0, page=1
    )
    for row in extraction.subjects:
        if row.subject_raw in low_confidence:
            row.confidence = 40.0
    return extraction


def _income_extraction(amount: float, *, name: str = "Test Student") -> Extraction:
    return Extraction(
        pages=[OcrPage(number=1, width=1240, height=1754, words=[], text="")],
        name=Field(value=name, confidence=95.0, page=1),
        attributes={
            "certificate_number": "INC-2026-001",
            "annual_income": amount,
            "issue_date": date.today().isoformat(),
        },
        raw_text="synthetic income certificate",
        engine="tesseract",
    )


def _upload_income(client, headers, application_id: int) -> None:
    buffer = io.BytesIO()
    Image.effect_noise((1180, 1660), 80).convert("RGB").save(buffer, format="PNG")
    response = client.post(
        f"/api/applications/{application_id}/documents",
        headers=headers,
        data={"kind": "income_certificate"},
        files={"file": ("income.png", buffer.getvalue(), "image/png")},
    )
    assert response.status_code == 201, response.text


def _patch_extraction(monkeypatch, extraction: Extraction, *, side_effect=None) -> None:
    if side_effect is not None:
        monkeypatch.setattr(validation_service, "extract_document", side_effect)
    else:
        monkeypatch.setattr(
            validation_service,
            "extract_document",
            lambda data, mime, kind=None: extraction,
        )


def _validate(client, headers, application_id: int) -> dict:
    response = client.post(
        f"/api/applications/{application_id}/validate", headers=headers
    )
    assert response.status_code == 202, response.text
    return client.get(
        f"/api/applications/{application_id}", headers=headers
    ).json()


def _admin_detail(client, admin_headers, application_id: int) -> dict:
    response = client.get(
        f"/api/applications/{application_id}", headers=admin_headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _student_detail(client, student_headers, application_id: int) -> dict:
    response = client.get(
        f"/api/applications/{application_id}", headers=student_headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _update_settings(client, admin_headers, **payload) -> dict:
    payload.setdefault("comment", "Phase 4C test settings change")
    response = client.patch("/api/admin/settings", json=payload, headers=admin_headers)
    assert response.status_code == 200, response.text
    return response.json()


def _notifications(db, application_id: int) -> list[Notification]:
    return list(
        db.scalars(
            select(Notification).where(
                Notification.application_id == application_id
            )
        )
    )


def _assert_neutral_student_reasons(detail: dict) -> None:
    decision = detail.get("decision")
    if not decision:
        return
    for text in [*decision["reasons_en"], *decision["reasons_ta"]]:
        lowered = text.lower()
        for token in FORBIDDEN_STUDENT_TOKENS:
            assert token not in lowered, (token, text)


def test_eligible_application_is_approved_with_trace_decision_and_notification(
    client, student_headers, admin_headers, db, monkeypatch
):
    application_id = _setup_application(client, student_headers)
    _patch_extraction(monkeypatch, _extraction())

    student = _validate(client, student_headers, application_id)
    assert student["status"] == CanonicalStatus.approved.value
    decision = student["decision"]
    assert decision["outcome"] == "APPROVED"
    assert set(decision) == {
        "id",
        "outcome",
        "reasons_en",
        "reasons_ta",
        "created_at",
    }
    assert decision["reasons_en"] == ["All eligibility rules passed."]
    assert decision["reasons_ta"]
    assert len(student["decisions"]) == 1
    assert set(student["decisions"][0]) == set(decision)
    _assert_neutral_student_reasons(student)
    assert student["status_history"][-1]["status"] == "APPROVED"
    assert student["status_history"][-1]["public_reason"] == (
        "Your application was approved"
    )

    admin = _admin_detail(client, admin_headers, application_id)
    admin_decision = admin["decision"]
    assert admin_decision["outcome"] == "APPROVED"
    assert admin_decision["decided_by"] == "system"
    assert admin_decision["comment"] is None
    assert admin_decision["settings_version"] == 1
    assert admin_decision["run_id"] == admin["latest_run"]["id"]
    assert admin["decisions"][0]["id"] == admin_decision["id"]
    trace = admin_decision["rule_trace"]
    assert [entry["rule_id"] for entry in trace] == [
        "qualifying_class",
        "academic_group",
        "marks_verification",
        "minimum_percentage",
        "mandatory_subjects",
        "course_rules",
        "income_limit",
        "identity",
        "photo",
        "open_findings",
        "review_triggers",
        "AUTO_APPROVE_ENABLED",
    ]
    for entry in trace:
        assert TRACE_KEYS <= set(entry)
    by_rule = {entry["rule_id"]: entry for entry in trace}
    assert by_rule["qualifying_class"]["status"] == "pass"
    assert by_rule["academic_group"]["found"] == "Computer Science"
    assert by_rule["marks_verification"]["status"] == "pass"
    assert by_rule["minimum_percentage"]["found"] == "85.80%"
    assert by_rule["minimum_percentage"]["passed"] is True
    assert by_rule["mandatory_subjects"]["status"] == "pass"
    assert by_rule["course_rules"]["status"] == "skipped"
    assert by_rule["income_limit"]["status"] == "pass"
    assert by_rule["identity"]["status"] == "pass"
    assert by_rule["photo"]["status"] == "pass"
    assert by_rule["open_findings"]["status"] == "pass"
    assert by_rule["review_triggers"]["status"] == "pass"
    assert by_rule["AUTO_APPROVE_ENABLED"]["status"] == "pass"

    db.expire_all()
    stored = db.scalars(
        select(ApplicationDecision).where(
            ApplicationDecision.application_id == application_id
        )
    ).all()
    assert len(stored) == 1
    assert stored[0].outcome == "APPROVED"
    assert stored[0].run_id == admin["latest_run"]["id"]
    assert stored[0].settings_version == 1
    assert db.query(ReviewItem).filter_by(application_id=application_id).count() == 0

    events = [row.event_type for row in _notifications(db, application_id)]
    assert NotificationEvent.approved.value in events
    assert NotificationEvent.rejected.value not in events


def test_entered_ocr_mismatch_is_correction_without_review_item(
    client, student_headers, admin_headers, db, monkeypatch
):
    application_id = _setup_application(client, student_headers)
    _patch_extraction(monkeypatch, _extraction(math=88))

    student = _validate(client, student_headers, application_id)
    assert student["status"] == "CORRECTION REQUIRED"
    assert student["decision"]["outcome"] == "CORRECTION REQUIRED"
    assert any(
        "Mathematics" in reason for reason in student["decision"]["reasons_en"]
    )
    assert "Mathematics" in student["status_history"][-1]["public_reason"]
    _assert_neutral_student_reasons(student)

    admin = _admin_detail(client, admin_headers, application_id)
    trace = {entry["rule_id"]: entry for entry in admin["decision"]["rule_trace"]}
    assert trace["marks_verification"]["status"] == "mismatch"
    assert trace["marks_verification"]["effect"] == "correction_required"
    assert trace["marks_verification"]["passed"] is False
    assert "Mathematics" in trace["marks_verification"]["found"]
    assert db.query(ReviewItem).filter_by(application_id=application_id).count() == 0
    events = [row.event_type for row in _notifications(db, application_id)]
    assert NotificationEvent.correction_requested.value in events
    assert NotificationEvent.rejected.value not in events


def test_low_confidence_marks_go_to_pending_not_rejected_with_db_threshold(
    client, student_headers, admin_headers, db, monkeypatch
):
    _update_settings(client, admin_headers, ocr_confidence_threshold=99)
    application_id = _setup_application(
        client, student_headers, eligible_payload(BELOW_MINIMUM_MARKS)
    )
    _patch_extraction(monkeypatch, _extraction(math=60, computer_science=80))

    student = _validate(client, student_headers, application_id)
    assert student["status"] == "PENDING ADMIN REVIEW"
    assert student["decision"]["outcome"] == "PENDING ADMIN REVIEW"
    _assert_neutral_student_reasons(student)

    admin = _admin_detail(client, admin_headers, application_id)
    assert admin["decision"]["settings_version"] == 2
    trace = {entry["rule_id"]: entry for entry in admin["decision"]["rule_trace"]}
    assert trace["marks_verification"]["status"] == "low_confidence"
    assert trace["marks_verification"]["effect"] == "pending_admin_review"
    assert trace["minimum_percentage"]["status"] == "fail"
    assert trace["minimum_percentage"]["effect"] == "pending_admin_review"
    assert "AUTO_REJECT_ENABLED" not in trace

    review = db.scalar(
        select(ReviewItem).where(ReviewItem.application_id == application_id)
    )
    assert review is not None and review.status == "open"
    events = [row.event_type for row in _notifications(db, application_id)]
    assert NotificationEvent.pending_review.value in events
    assert NotificationEvent.rejected.value not in events


def test_percentage_below_minimum_rejects_with_db_appeal_deadline(
    client, student_headers, admin_headers, db, monkeypatch
):
    updated = _update_settings(client, admin_headers, appeal_window_days=10)
    assert updated["version"] == 2
    application_id = _setup_application(
        client, student_headers, eligible_payload(BELOW_MINIMUM_MARKS)
    )
    _patch_extraction(monkeypatch, _extraction(math=60, computer_science=80))

    student = _validate(client, student_headers, application_id)
    assert student["status"] == "REJECTED"
    assert student["decision"]["outcome"] == "REJECTED"
    assert any(
        "percentage" in reason.lower()
        for reason in student["decision"]["reasons_en"]
    )
    assert "78.40%" in " ".join(student["decision"]["reasons_en"])
    _assert_neutral_student_reasons(student)

    admin = _admin_detail(client, admin_headers, application_id)
    assert admin["decision"]["settings_version"] == 2
    trace = {entry["rule_id"]: entry for entry in admin["decision"]["rule_trace"]}
    assert trace["minimum_percentage"]["status"] == "fail"
    assert trace["minimum_percentage"]["effect"] == "reject"
    assert trace["minimum_percentage"]["found"] == "78.40%"
    assert trace["AUTO_REJECT_ENABLED"]["status"] == "pass"

    rejected = [
        row
        for row in _notifications(db, application_id)
        if row.event_type == NotificationEvent.rejected.value
    ]
    assert len(rejected) == 1
    expected_deadline = (date.today() + timedelta(days=10)).isoformat()
    assert expected_deadline in rejected[0].message_en
    assert (
        rejected[0].recipient_role == Role.student.value
    )


def test_percentage_uses_exact_decimal_and_never_rounds_across_threshold(
    client, student_headers, admin_headers, monkeypatch
):
    marks = [
        {"subject": "Mathematics", "marks_obtained": 79.99, "max_marks": 100},
        {"subject": "English", "marks_obtained": 92, "max_marks": 100},
        {"subject": "Physics", "marks_obtained": 81, "max_marks": 100},
        {"subject": "Chemistry", "marks_obtained": 79, "max_marks": 100},
        {"subject": "Computer Science", "marks_obtained": 68, "max_marks": 100},
    ]
    application_id = _setup_application(
        client, student_headers, eligible_payload(marks)
    )
    _patch_extraction(monkeypatch, _extraction(math=79.99, computer_science=68))

    result = _validate(client, student_headers, application_id)
    assert result["status"] == "REJECTED"
    admin = _admin_detail(client, admin_headers, application_id)
    trace = {entry["rule_id"]: entry for entry in admin["decision"]["rule_trace"]}
    assert trace["minimum_percentage"]["found"] == "80.00%"
    assert trace["minimum_percentage"]["status"] == "fail"
    assert trace["minimum_percentage"]["effect"] == "reject"


def test_confirmed_mandatory_missing_rejects(
    client, student_headers, admin_headers, db, monkeypatch
):
    _update_settings(
        client,
        admin_headers,
        mandatory_subjects=[
            {
                "group": "Computer Science",
                "subject": "Biology",
                "official_confirmed": True,
                "label": "Verified",
            }
        ],
    )
    application_id = _setup_application(client, student_headers)
    _patch_extraction(monkeypatch, _extraction())

    student = _validate(client, student_headers, application_id)
    assert student["status"] == "REJECTED"
    assert any(
        "Biology" in reason for reason in student["decision"]["reasons_en"]
    )
    _assert_neutral_student_reasons(student)
    admin = _admin_detail(client, admin_headers, application_id)
    trace = {entry["rule_id"]: entry for entry in admin["decision"]["rule_trace"]}
    assert trace["mandatory_subjects"]["status"] == "missing"
    assert trace["mandatory_subjects"]["effect"] == "reject"
    assert trace["mandatory_subjects"]["passed"] is False
    assert NotificationEvent.rejected.value in {
        row.event_type for row in _notifications(db, application_id)
    }


def test_unconfirmed_mandatory_missing_is_pending_never_rejected(
    client, student_headers, admin_headers, db, monkeypatch
):
    _update_settings(
        client,
        admin_headers,
        mandatory_subjects=[
            {
                "group": "Computer Science",
                "subject": "Biology",
                "official_confirmed": False,
                "label": "SAMPLE",
            }
        ],
    )
    application_id = _setup_application(client, student_headers)
    _patch_extraction(monkeypatch, _extraction())

    student = _validate(client, student_headers, application_id)
    assert student["status"] == "PENDING ADMIN REVIEW"
    assert student["decision"]["outcome"] == "PENDING ADMIN REVIEW"
    _assert_neutral_student_reasons(student)
    admin = _admin_detail(client, admin_headers, application_id)
    trace = {entry["rule_id"]: entry for entry in admin["decision"]["rule_trace"]}
    assert trace["mandatory_subjects"]["status"] == "missing"
    assert trace["mandatory_subjects"]["effect"] == "pending_admin_review"
    events = [row.event_type for row in _notifications(db, application_id)]
    assert NotificationEvent.rejected.value not in events
    assert NotificationEvent.pending_review.value in events


def test_unknown_academic_group_is_pending_never_rejected(
    client, student_headers, admin_headers, db, monkeypatch
):
    application_id = _setup_application(
        client, student_headers, application_payload()
    )
    _patch_extraction(monkeypatch, _extraction(computer_science=None))

    student = _validate(client, student_headers, application_id)
    assert student["status"] == "PENDING ADMIN REVIEW"
    _assert_neutral_student_reasons(student)
    admin = _admin_detail(client, admin_headers, application_id)
    trace = {entry["rule_id"]: entry for entry in admin["decision"]["rule_trace"]}
    assert trace["academic_group"]["status"] == "pending"
    assert trace["academic_group"]["effect"] == "pending_admin_review"
    review = db.scalar(
        select(ReviewItem).where(ReviewItem.application_id == application_id)
    )
    assert review is not None and review.status == "open"
    events = [row.event_type for row in _notifications(db, application_id)]
    assert NotificationEvent.pending_review.value in events
    assert NotificationEvent.rejected.value not in events


def test_identity_difference_is_pending_never_rejected(
    client, student_headers, admin_headers, db, monkeypatch
):
    application_id = _setup_application(client, student_headers)
    _patch_extraction(
        monkeypatch, _extraction(register_number="REG2026A999")
    )

    student = _validate(client, student_headers, application_id)
    assert student["status"] == "PENDING ADMIN REVIEW"
    _assert_neutral_student_reasons(student)
    admin = _admin_detail(client, admin_headers, application_id)
    trace = {entry["rule_id"]: entry for entry in admin["decision"]["rule_trace"]}
    assert trace["identity"]["status"] == "fail"
    assert trace["identity"]["effect"] == "pending_admin_review"
    assert NotificationEvent.rejected.value not in {
        row.event_type for row in _notifications(db, application_id)
    }


def test_photo_failure_is_pending_never_rejected(
    client, student_headers, admin_headers, db, monkeypatch
):
    application_id = _setup_application(client, student_headers)
    _patch_extraction(monkeypatch, _extraction())
    monkeypatch.setattr(
        validation_service,
        "analyze_photo",
        lambda data, mime_type=None: failing_photo(),
    )

    student = _validate(client, student_headers, application_id)
    assert student["status"] == "PENDING ADMIN REVIEW"
    admin = _admin_detail(client, admin_headers, application_id)
    trace = {entry["rule_id"]: entry for entry in admin["decision"]["rule_trace"]}
    assert trace["photo"]["status"] == "fail"
    assert trace["photo"]["effect"] == "pending_admin_review"
    assert trace["open_findings"]["passed"] is False
    assert NotificationEvent.rejected.value not in {
        row.event_type for row in _notifications(db, application_id)
    }


def test_income_above_limit_is_pending_and_db_limit_governs_decision(
    client, student_headers, admin_headers, db, monkeypatch
):
    application_id = create_application(client, student_headers, eligible_payload())
    attach_documents(client, student_headers, application_id)
    _upload_income(client, student_headers, application_id)
    _patch_extraction(
        monkeypatch,
        _extraction(),
        side_effect=lambda data, mime, kind=None: (
            _income_extraction(280000)
            if kind == "income_certificate"
            else _extraction()
        ),
    )

    first = _validate(client, student_headers, application_id)
    assert first["status"] == "PENDING ADMIN REVIEW"
    assert first["decision"]["outcome"] == "PENDING ADMIN REVIEW"
    _assert_neutral_student_reasons(first)
    admin_first = _admin_detail(client, admin_headers, application_id)
    trace = {
        entry["rule_id"]: entry
        for entry in admin_first["decision"]["rule_trace"]
    }
    assert trace["income_limit"]["status"] == "fail"
    assert trace["income_limit"]["effect"] == "pending_admin_review"
    assert NotificationEvent.rejected.value not in {
        row.event_type for row in _notifications(db, application_id)
    }

    updated = _update_settings(client, admin_headers, income_limit=300000)
    assert updated["version"] == 2
    second = _validate(client, student_headers, application_id)
    assert second["status"] == "APPROVED"
    assert second["decision"]["outcome"] == "APPROVED"
    admin_second = _admin_detail(client, admin_headers, application_id)
    assert [row["settings_version"] for row in admin_second["decisions"]] == [1, 2]
    trace = {
        entry["rule_id"]: entry
        for entry in admin_second["decision"]["rule_trace"]
    }
    assert trace["income_limit"]["status"] == "pass"


def test_flag_gating_and_decision_history(
    client, student_headers, admin_headers, db, monkeypatch
):
    _update_settings(client, admin_headers, auto_approve_enabled=False)
    application_id = _setup_application(client, student_headers)
    _patch_extraction(monkeypatch, _extraction())

    first = _validate(client, student_headers, application_id)
    assert first["status"] == "PENDING ADMIN REVIEW"
    assert first["decision"]["outcome"] == "PENDING ADMIN REVIEW"
    _assert_neutral_student_reasons(first)
    admin_first = _admin_detail(client, admin_headers, application_id)
    assert admin_first["decision"]["settings_version"] == 2
    trace = {
        entry["rule_id"]: entry
        for entry in admin_first["decision"]["rule_trace"]
    }
    gate = trace["AUTO_APPROVE_ENABLED"]
    assert gate["status"] == "gated"
    assert gate["passed"] is False
    assert gate["effect"] == "pending_admin_review"
    assert gate["would_be_outcome"] == "APPROVED"
    assert "approved" not in json.dumps(first["decision"]).lower()
    assert NotificationEvent.approved.value not in {
        row.event_type for row in _notifications(db, application_id)
    }

    _update_settings(client, admin_headers, auto_approve_enabled=True)
    second = _validate(client, student_headers, application_id)
    assert second["status"] == "APPROVED"
    assert second["decision"]["outcome"] == "APPROVED"
    admin_second = _admin_detail(client, admin_headers, application_id)
    assert [row["outcome"] for row in admin_second["decisions"]] == [
        "PENDING ADMIN REVIEW",
        "APPROVED",
    ]
    assert [row["settings_version"] for row in admin_second["decisions"]] == [2, 3]
    assert admin_second["decision"]["outcome"] == "APPROVED"
    assert [row["outcome"] for row in second["decisions"]] == [
        "PENDING ADMIN REVIEW",
        "APPROVED",
    ]
    assert all(
        set(row) == {"id", "outcome", "reasons_en", "reasons_ta", "created_at"}
        for row in second["decisions"]
    )
    db.expire_all()
    review = db.scalar(
        select(ReviewItem).where(ReviewItem.application_id == application_id)
    )
    assert review is not None
    assert review.status == "approved"
    assert review.decision_comment == (
        "Closed automatically after a passing validation run."
    )
    events = [row.event_type for row in _notifications(db, application_id)]
    assert NotificationEvent.approved.value in events


def test_auto_reject_flag_gates_rejection(
    client, student_headers, admin_headers, db, monkeypatch
):
    _update_settings(client, admin_headers, auto_reject_enabled=False)
    application_id = _setup_application(
        client, student_headers, eligible_payload(BELOW_MINIMUM_MARKS)
    )
    _patch_extraction(monkeypatch, _extraction(math=60, computer_science=80))

    student = _validate(client, student_headers, application_id)
    assert student["status"] == "PENDING ADMIN REVIEW"
    assert student["decision"]["outcome"] == "PENDING ADMIN REVIEW"
    _assert_neutral_student_reasons(student)
    admin = _admin_detail(client, admin_headers, application_id)
    assert admin["decision"]["settings_version"] == 2
    trace = {entry["rule_id"]: entry for entry in admin["decision"]["rule_trace"]}
    gate = trace["AUTO_REJECT_ENABLED"]
    assert gate["status"] == "gated"
    assert gate["passed"] is False
    assert gate["effect"] == "pending_admin_review"
    assert gate["would_be_outcome"] == "REJECTED"
    events = [row.event_type for row in _notifications(db, application_id)]
    assert NotificationEvent.rejected.value not in events
    assert NotificationEvent.pending_review.value in events


@pytest.mark.parametrize("variant", ["high_band", "duplicate", "reuse", "qr"])
def test_review_triggers_route_to_pending_never_rejected(
    client, student_headers, db, variant
):
    application, run = _processing_application(client, student_headers, db)
    checks: list[Check] = []
    if variant == "high_band":
        run.summary = {
            "authenticity": {
                "status": "completed",
                "documents": [
                    {
                        "document_id": 7,
                        "status": "completed",
                        "score": 82,
                        "band": "high",
                    }
                ],
                "duplicates": [],
                "reuse": [],
            }
        }
    elif variant == "duplicate":
        run.summary = {
            "authenticity": {
                "status": "completed",
                "documents": [],
                "duplicates": [
                    {
                        "document_id": 7,
                        "other_application_reference": "MH26-OTHER",
                    }
                ],
                "reuse": [],
            }
        }
    elif variant == "reuse":
        run.summary = {
            "authenticity": {
                "status": "completed",
                "documents": [],
                "duplicates": [],
                "reuse": [
                    {
                        "document_id": 7,
                        "other_application_reference": "MH26-OTHER",
                        "reuse_kind": "aadhaar",
                    }
                ],
            }
        }
    else:
        run.summary = {}
        checks = [
            Check(
                category="identity",
                field="QR code",
                result="mismatch",
                severity="critical",
                detail=QR_STATUS_MISMATCH,
                meta={"qr_result": {"status": "mismatch"}},
            )
        ]
    db.commit()

    validation_service._sync_review(
        db, application, run, checks, ["Existing review reason."]
    )
    db.commit()

    assert application.status == "PENDING ADMIN REVIEW"
    decision = db.scalar(
        select(ApplicationDecision).where(
            ApplicationDecision.application_id == application.id
        )
    )
    assert decision is not None
    assert decision.outcome == "PENDING ADMIN REVIEW"
    trace = {entry["rule_id"]: entry for entry in decision.rule_trace}
    assert trace["review_triggers"]["status"] == "triggered"
    assert trace["review_triggers"]["effect"] == "pending_admin_review"
    assert all(
        row.event_type != NotificationEvent.rejected.value
        for row in _notifications(db, application.id)
    )
    assert any(
        row.event_type == NotificationEvent.pending_review.value
        for row in _notifications(db, application.id)
    )


def test_admin_override_validation_masking_decision_and_audit(
    client, student_headers, admin_headers, admin, db
):
    application_id = create_application(client, student_headers)
    _review(db, application_id)

    denied = client.post(
        f"/api/admin/applications/{application_id}/override",
        json={"outcome": "APPROVED", "comment": "Checked by reviewer."},
        headers=student_headers,
    )
    assert denied.status_code == 403

    missing_app = client.post(
        "/api/admin/applications/9999/override",
        json={"outcome": "APPROVED", "comment": "Checked by reviewer."},
        headers=admin_headers,
    )
    assert missing_app.status_code == 404

    invalid_outcome = client.post(
        f"/api/admin/applications/{application_id}/override",
        json={"outcome": "draft", "comment": "Checked by reviewer."},
        headers=admin_headers,
    )
    assert invalid_outcome.status_code == 422

    short_comment = client.post(
        f"/api/admin/applications/{application_id}/override",
        json={"outcome": "APPROVED", "comment": "  a  "},
        headers=admin_headers,
    )
    assert short_comment.status_code == 422

    override_comment = f"Original sheet checked by admin {SPACED}"
    response = client.post(
        f"/api/admin/applications/{application_id}/override",
        json={"outcome": "approved", "comment": override_comment},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "APPROVED"
    assert body["status"] == "APPROVED"
    decision = body["decision"]
    assert decision["outcome"] == "APPROVED"
    assert decision["decided_by"] == admin["email"]
    assert decision["settings_version"] == 1
    assert decision["comment"] == f"Original sheet checked by admin {MASKED}"
    assert decision["rule_trace"][0]["rule_id"] == "admin_override"
    assert TRACE_KEYS <= set(decision["rule_trace"][0])
    assert NUMBER not in response.text
    assert SPACED not in response.text

    db.expire_all()
    stored = db.get(ApplicationDecision, decision["id"])
    assert stored is not None
    assert stored.decided_by == admin["email"]
    assert stored.comment == f"Original sheet checked by admin {MASKED}"
    assert stored.rule_trace[0]["rule_id"] == "admin_override"
    review = db.scalar(
        select(ReviewItem).where(ReviewItem.application_id == application_id)
    )
    assert review is not None
    assert review.status == "approved"
    assert review.decision_comment == f"Original sheet checked by admin {MASKED}"
    assert review.decided_by == admin["id"]
    audits = db.scalars(
        select(AuditLog).where(AuditLog.action == "decision.overridden")
    ).all()
    assert len(audits) == 1
    audit = audits[0]
    assert audit.entity_type == "application_decision"
    assert audit.entity_id == decision["id"]
    assert audit.actor_email == admin["email"]
    assert audit.application_id == application_id
    assert audit.detail["outcome"] == "APPROVED"
    assert audit.detail["previous_status"] == "PENDING ADMIN REVIEW"
    assert audit.detail["settings_version"] == 1
    assert audit.detail["comment"] == f"Original sheet checked by admin {MASKED}"
    assert NUMBER not in json.dumps(audit.detail)
    assert SPACED not in json.dumps(audit.detail)

    admin_detail = _admin_detail(client, admin_headers, application_id)
    assert admin_detail["decision"]["id"] == decision["id"]
    assert admin_detail["decisions"][-1]["decided_by"] == admin["email"]
    student_detail = _student_detail(client, student_headers, application_id)
    assert student_detail["decision"]["outcome"] == "APPROVED"
    assert set(student_detail["decision"]) == {
        "id",
        "outcome",
        "reasons_en",
        "reasons_ta",
        "created_at",
    }
    assert set(student_detail["decisions"][0]) == set(student_detail["decision"])
    assert "Original sheet checked" not in json.dumps(student_detail)
    assert NUMBER not in json.dumps(student_detail)
    assert SPACED not in json.dumps(student_detail)
    _assert_neutral_student_reasons(student_detail)
    assert admin_detail["review"]["status"] == "approved"
    events = [row.event_type for row in _notifications(db, application_id)]
    assert NotificationEvent.approved.value in events

    illegal = client.post(
        f"/api/admin/applications/{application_id}/override",
        json={"outcome": "REJECTED", "comment": "Changing a final decision."},
        headers=admin_headers,
    )
    assert illegal.status_code == 409
    db.expire_all()
    assert (
        db.scalar(
            select(ApplicationDecision.id).where(
                ApplicationDecision.application_id == application_id
            )
        )
        is not None
    )
    assert (
        len(
            db.scalars(
                select(ApplicationDecision).where(
                    ApplicationDecision.application_id == application_id
                )
            ).all()
        )
        == 1
    )
    assert (
        len(
            db.scalars(
                select(AuditLog).where(AuditLog.action == "decision.overridden")
            ).all()
        )
        == 1
    )


def test_admin_override_to_rejected_correction_and_pending(
    client, student_headers, admin_headers, admin, db
):
    first_id = create_application(client, student_headers)
    _review(db, first_id)
    _update_settings(client, admin_headers, appeal_window_days=9)
    rejected = client.post(
        f"/api/admin/applications/{first_id}/override",
        json={"outcome": "REJECTED", "comment": "Confirmed ineligible after review."},
        headers=admin_headers,
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["outcome"] == "REJECTED"
    assert rejected.json()["status"] == "REJECTED"
    db.expire_all()
    review = db.scalar(
        select(ReviewItem).where(ReviewItem.application_id == first_id)
    )
    assert review.status == "rejected"
    assert review.decision_comment == "Confirmed ineligible after review."
    rejected_rows = [
        row
        for row in _notifications(db, first_id)
        if row.event_type == NotificationEvent.rejected.value
    ]
    assert len(rejected_rows) == 1
    expected_deadline = (date.today() + timedelta(days=9)).isoformat()
    assert expected_deadline in rejected_rows[0].message_en
    assert rejected_rows[0].recipient_role == Role.student.value
    student = _student_detail(client, student_headers, first_id)
    assert student["decision"]["outcome"] == "REJECTED"
    _assert_neutral_student_reasons(student)

    second_id = create_application(client, student_headers)
    _review(db, second_id)
    corrected = client.post(
        f"/api/admin/applications/{second_id}/override",
        json={"outcome": "CORRECTION REQUIRED", "comment": "Fix the subject detail."},
        headers=admin_headers,
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["status"] == "CORRECTION REQUIRED"
    db.expire_all()
    review = db.scalar(
        select(ReviewItem).where(ReviewItem.application_id == second_id)
    )
    assert review.status == "approved"
    assert review.decision_comment == "Fix the subject detail."
    events = [row.event_type for row in _notifications(db, second_id)]
    assert NotificationEvent.correction_requested.value in events

    third_id = create_application(client, student_headers)
    _review(db, third_id)
    pending = client.post(
        f"/api/admin/applications/{third_id}/override",
        json={"outcome": "PENDING ADMIN REVIEW", "comment": "Needs a second reviewer."},
        headers=admin_headers,
    )
    assert pending.status_code == 200, pending.text
    assert pending.json()["status"] == "PENDING ADMIN REVIEW"
    db.expire_all()
    review = db.scalar(
        select(ReviewItem).where(ReviewItem.application_id == third_id)
    )
    assert review.status == "open"
    assert review.reasons == ["Admin override: Needs a second reviewer."]
    assert review.decision_comment is None
    assert review.decided_by is None
    assert review.decided_at is None


def test_admin_review_endpoints_store_decisions_and_db_deadline(
    client, student_headers, admin_headers, admin, db
):
    approved_id = create_application(client, student_headers)
    approve_item = _review(db, approved_id)
    approved = client.post(
        f"/api/admin/reviews/{approve_item.id}/approve",
        json={"comment": "Checked the original sheet."},
        headers=admin_headers,
    )
    assert approved.status_code == 200, approved.text
    admin_detail = _admin_detail(client, admin_headers, approved_id)
    last = admin_detail["decision"]
    assert last["outcome"] == "APPROVED"
    assert last["decided_by"] == admin["email"]
    assert last["comment"] == "Checked the original sheet."
    assert last["run_id"] == approve_item.run_id
    assert last["settings_version"] == 1
    assert last["rule_trace"][0]["rule_id"] == "admin_review"
    assert any(
        row.action == "review.approved"
        for row in db.scalars(select(AuditLog)).all()
    )

    rejected_id = create_application(client, student_headers)
    reject_item = _review(db, rejected_id)
    _update_settings(client, admin_headers, appeal_window_days=11)
    rejected = client.post(
        f"/api/admin/reviews/{reject_item.id}/reject",
        json={"comment": "The mark sheet does not support this entry."},
        headers=admin_headers,
    )
    assert rejected.status_code == 200, rejected.text
    admin_detail = _admin_detail(client, admin_headers, rejected_id)
    last = admin_detail["decision"]
    assert last["outcome"] == "REJECTED"
    assert last["decided_by"] == admin["email"]
    assert last["comment"] == "The mark sheet does not support this entry."
    assert last["settings_version"] == 2
    assert last["rule_trace"][0]["rule_id"] == "admin_review"
    rejected_rows = [
        row
        for row in _notifications(db, rejected_id)
        if row.event_type == NotificationEvent.rejected.value
    ]
    assert len(rejected_rows) == 1
    expected_deadline = (date.today() + timedelta(days=11)).isoformat()
    assert expected_deadline in rejected_rows[0].message_en
    assert any(
        row.action == "review.rejected"
        for row in db.scalars(select(AuditLog)).all()
    )


def test_evaluate_decision_missing_qualifying_record_and_malformed_setting(
    client, student_headers, db
):
    application_id = create_application(client, student_headers)
    application = db.get(Application, application_id)
    record = application.class_12
    db.delete(record)
    db.commit()
    db.expire_all()
    application = db.get(Application, application_id)
    run = ValidationRun(
        application_id=application.id,
        status=RunStatus.running.value,
        overall=None,
        summary={},
    )
    db.add(run)
    db.flush()
    version, values = settings_service.effective_settings(db)

    result = decision_service.evaluate_decision(
        db,
        application,
        run,
        [],
        [],
        settings_version=version,
        settings=values,
    )
    assert result["outcome"] == "PENDING ADMIN REVIEW"
    trace = {entry["rule_id"]: entry for entry in result["rule_trace"]}
    assert trace["qualifying_class"]["status"] == "pending"
    assert trace["qualifying_class"]["effect"] == "pending_admin_review"

    malformed = dict(values)
    malformed["qualifying_class"] = "Class ?"
    result = decision_service.evaluate_decision(
        db,
        application,
        run,
        [],
        [],
        settings_version=version,
        settings=malformed,
    )
    assert result["outcome"] == "PENDING ADMIN REVIEW"
    trace = {entry["rule_id"]: entry for entry in result["rule_trace"]}
    assert trace["qualifying_class"]["status"] == "pending"
    assert trace["qualifying_class"]["found"] == "unreadable"
