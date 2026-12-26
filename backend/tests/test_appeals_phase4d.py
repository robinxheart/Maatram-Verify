from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.application import Application
from app.models.appeal import Appeal
from app.models.decision import ApplicationDecision
from app.models.document import Document
from app.models.enums import (
    CanonicalStatus,
    NotificationEvent,
    ReviewStatus,
    Role,
    RunStatus,
)
from app.models.notification import Notification
from app.models.review import AuditLog, ReviewItem
from app.models.status_history import ApplicationStatusHistory
from app.models.validation import ValidationRun
from app.services import appeals as appeal_service
from app.services import validation as validation_service
from app.services.status import (
    ALLOWED_TRANSITIONS,
    IllegalStatusTransition,
    change_status,
)
from tests.test_decisions_phase4c import (
    _extraction,
    _patch_extraction,
    eligible_payload,
)
from tests.test_reviews import _review
from tests.test_validation_api import (
    attach_documents,
    create_application,
    make_png,
    passing_photo,
)

RAW_AADHAAR = "123456789012"
SPACED_AADHAAR = "1234 5678 9012"
MASKED_AADHAAR = "XXXX XXXX 9012"

APPEAL_STUDENT_KEYS = {
    "id",
    "application_id",
    "status",
    "reason",
    "deadline",
    "document_ids",
    "decision_reason",
    "decided_at",
    "created_at",
}

APPEAL_ADMIN_KEYS = APPEAL_STUDENT_KEYS | {
    "application_reference",
    "applicant_name",
    "application_status",
    "rejection_decision_id",
    "decided_by_id",
    "decided_by_email",
    "updated_at",
    "student_id",
}


@pytest.fixture(autouse=True)
def _default_photo(monkeypatch):
    monkeypatch.setattr(
        validation_service,
        "analyze_photo",
        lambda data, mime_type=None: passing_photo(),
    )


def _eligible_application(client, headers, *, docs: bool = False) -> int:
    application_id = create_application(client, headers, eligible_payload())
    if docs:
        attach_documents(client, headers, application_id)
    return application_id


def _override(
    client,
    admin_headers,
    application_id: int,
    outcome: str,
    comment: str = "Phase 4D deterministic test decision.",
) -> dict:
    response = client.post(
        f"/api/admin/applications/{application_id}/override",
        json={"outcome": outcome, "comment": comment},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _reviewed_override(
    client,
    admin_headers,
    db,
    application_id: int,
    outcome: str,
    comment: str = "Phase 4D deterministic test decision.",
) -> dict:
    _review(db, application_id)
    return _override(client, admin_headers, application_id, outcome, comment)


def _student_detail(client, headers, application_id: int) -> dict:
    response = client.get(
        f"/api/applications/{application_id}", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _admin_detail(client, admin_headers, application_id: int) -> dict:
    return _student_detail(client, admin_headers, application_id)


def _submit_appeal(
    client,
    headers,
    application_id: int,
    *,
    reason: str = "The percentage was taken from an old mark sheet.",
    document_ids: list[int] | None = None,
):
    return client.post(
        f"/api/applications/{application_id}/appeals",
        json={"reason": reason, "document_ids": document_ids or []},
        headers=headers,
    )


def _documents(db, application_id: int) -> list[Document]:
    db.expire_all()
    return list(
        db.scalars(
            select(Document)
            .where(Document.application_id == application_id)
            .order_by(Document.id)
        )
    )


def _rejection_histories(db, application_id: int) -> list[ApplicationStatusHistory]:
    db.expire_all()
    return list(
        db.scalars(
            select(ApplicationStatusHistory)
            .where(
                ApplicationStatusHistory.application_id == application_id,
                ApplicationStatusHistory.to_status == CanonicalStatus.rejected.value,
            )
            .order_by(ApplicationStatusHistory.id)
        )
    )


def _set_rejection_time(db, application_id: int, when: datetime) -> None:
    rows = _rejection_histories(db, application_id)
    assert rows, "expected a rejection history row"
    rows[-1].created_at = when
    db.commit()
    db.expire_all()


def _set_review_open(db, application_id: int) -> ReviewItem:
    db.expire_all()
    item = db.scalar(
        select(ReviewItem).where(ReviewItem.application_id == application_id)
    )
    assert item is not None
    item.status = ReviewStatus.open.value
    item.decision_comment = None
    item.decided_by = None
    item.decided_at = None
    db.commit()
    db.expire_all()
    return item


def _audits(db, action: str, application_id: int | None = None) -> list[AuditLog]:
    db.expire_all()
    statement = select(AuditLog).where(AuditLog.action == action)
    if application_id is not None:
        statement = statement.where(AuditLog.application_id == application_id)
    return list(db.scalars(statement.order_by(AuditLog.id)))


def _notifications(db, application_id: int) -> list[Notification]:
    db.expire_all()
    return list(
        db.scalars(
            select(Notification)
            .where(Notification.application_id == application_id)
            .order_by(Notification.id)
        )
    )


def _assert_no_raw_aadhaar(value) -> None:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    assert RAW_AADHAAR not in text
    assert SPACED_AADHAAR not in text


def _submit_rejected_appeal(
    client,
    student_headers,
    admin_headers,
    db,
    *,
    with_docs: bool = True,
) -> tuple[int, dict]:
    application_id = _eligible_application(client, student_headers, docs=with_docs)
    _reviewed_override(client, admin_headers, db, application_id, "REJECTED")
    response = _submit_appeal(client, student_headers, application_id)
    assert response.status_code == 201, response.text
    return application_id, response.json()


def test_deadline_displayed_uses_db_window_and_closes_when_expired(
    client, student_headers, admin_headers, db
):
    updated = client.patch(
        "/api/admin/settings",
        json={
            "appeal_window_days": 5,
            "comment": "Phase 4D appeal window test",
        },
        headers=admin_headers,
    )
    assert updated.status_code == 200, updated.text

    application_id = _eligible_application(client, student_headers)
    _reviewed_override(client, admin_headers, db, application_id, "REJECTED")

    detail = _student_detail(client, student_headers, application_id)
    assert detail["status"] == "REJECTED"
    assert detail["appeal_window_open"] is True
    assert detail["appeal_deadline"] is not None
    assert detail["appeals"] == []

    rejection_row = _rejection_histories(db, application_id)[-1]
    expected_deadline = rejection_row.created_at + timedelta(days=5)
    shown_deadline = datetime.fromisoformat(detail["appeal_deadline"]).replace(
        tzinfo=None
    )
    assert abs(shown_deadline - expected_deadline) < timedelta(seconds=2)

    admin_detail = _admin_detail(client, admin_headers, application_id)
    assert admin_detail["appeal_deadline"] == detail["appeal_deadline"]
    assert admin_detail["appeal_window_open"] is True

    _set_rejection_time(
        db,
        application_id,
        datetime.now(timezone.utc) - timedelta(days=6),
    )
    expired = _student_detail(client, student_headers, application_id)
    assert expired["status"] == "REJECTED"
    assert expired["appeal_window_open"] is False
    assert expired["appeal_deadline"] is not None
    assert expired["appeals"] == []


def test_window_boundary_service_just_inside_and_outside(
    client, student_headers, admin_headers, db
):
    application_id = _eligible_application(client, student_headers)
    _reviewed_override(client, admin_headers, db, application_id, "REJECTED")
    db.expire_all()
    application = db.get(Application, application_id)
    rejected_at, decision_id = appeal_service.latest_rejection_cycle(db, application)
    assert rejected_at is not None
    assert rejected_at.tzinfo is not None
    assert decision_id is not None

    settings = {"appeal_window_days": 7}
    deadline = rejected_at + timedelta(days=7)
    assert appeal_service.appeal_window_state(
        db, application, settings, now=deadline
    ) == (True, deadline)
    assert appeal_service.appeal_window_state(
        db, application, settings, now=deadline + timedelta(microseconds=1)
    )[0] is False

    assert appeal_service.edit_block_reason(
        db, application, settings, now=deadline
    ) is None
    outside_edit = appeal_service.edit_block_reason(
        db, application, settings, now=deadline + timedelta(microseconds=1)
    )
    assert outside_edit is not None and "appeal window" in outside_edit.lower()

    assert appeal_service.reverification_block_reason(
        db, application, settings, now=deadline
    ) is None
    outside_reverify = appeal_service.reverification_block_reason(
        db, application, settings, now=deadline + timedelta(microseconds=1)
    )
    assert outside_reverify is not None
    assert "appeal window" in outside_reverify.lower()


def test_api_window_boundaries_just_inside_and_just_outside(
    client, student_headers, admin_headers, db, monkeypatch
):
    import app.api.routes.applications as applications_route
    import app.services.appeals as appeals_service_module

    base = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(applications_route, "utcnow", lambda: base)
    monkeypatch.setattr(appeals_service_module, "utcnow", lambda: base)

    inside_id = _eligible_application(client, student_headers)
    _reviewed_override(client, admin_headers, db, inside_id, "REJECTED")
    _set_rejection_time(db, inside_id, base)
    at_deadline = base + timedelta(days=7)
    monkeypatch.setattr(applications_route, "utcnow", lambda: at_deadline)
    monkeypatch.setattr(appeals_service_module, "utcnow", lambda: at_deadline)

    inside = _submit_appeal(client, student_headers, inside_id)
    assert inside.status_code == 201, inside.text
    assert inside.json()["status"] == "pending"

    outside_id = _eligible_application(client, student_headers, docs=True)
    _reviewed_override(client, admin_headers, db, outside_id, "REJECTED")
    _set_rejection_time(db, outside_id, base)
    just_outside = at_deadline + timedelta(microseconds=1)
    monkeypatch.setattr(applications_route, "utcnow", lambda: just_outside)
    monkeypatch.setattr(appeals_service_module, "utcnow", lambda: just_outside)

    expired_detail = _student_detail(client, student_headers, outside_id)
    assert expired_detail["appeal_window_open"] is False
    assert expired_detail["appeal_deadline"] is not None

    expired_appeal = _submit_appeal(client, student_headers, outside_id)
    assert expired_appeal.status_code == 409
    assert "appeal window has closed" in expired_appeal.json()["detail"].lower()

    edit = client.patch(
        f"/api/applications/{outside_id}",
        json={"applicant_name": "Late Change"},
        headers=student_headers,
    )
    assert edit.status_code == 409

    upload = client.post(
        f"/api/applications/{outside_id}/documents",
        headers=student_headers,
        data={"kind": "photo"},
        files={
            "file": (
                "portrait.png",
                make_png((360, 480), (190, 170, 150), "portrait"),
                "image/png",
            )
        },
    )
    assert upload.status_code == 409

    reverify = client.post(
        f"/api/applications/{outside_id}/reverification",
        headers=student_headers,
    )
    assert reverify.status_code == 409
    assert "appeal window has closed" in reverify.json()["detail"].lower()


def test_student_edit_values_audit_field_names_and_access_guards(
    client, student_headers, other_headers, admin_headers, student, admin, db
):
    payload = eligible_payload()
    application_id = create_application(client, student_headers, payload)
    updated_class_12 = dict(payload["class_12"])
    updated_class_12["marks"] = [
        {
            **mark,
            "marks_obtained": (
                86 if mark["subject"] == "Mathematics" else mark["marks_obtained"]
            ),
        }
        for mark in payload["class_12"]["marks"]
    ]

    response = client.patch(
        f"/api/applications/{application_id}",
        json={
            "applicant_name": "Updated Student",
            "phone": "+91 90000 11111",
            "class_12": updated_class_12,
        },
        headers=student_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applicant_name"] == "Updated Student"
    assert body["phone"] == "+91 90000 11111"
    class_12 = next(
        record for record in body["education"] if record["class_level"] == 12
    )
    mathematics = next(
        mark for mark in class_12["marks"] if mark["subject"] == "Mathematics"
    )
    assert mathematics["marks_obtained"] == 86

    rows = _audits(db, "application.updated", application_id)
    assert len(rows) == 1
    detail = rows[0].detail
    assert set(detail["fields"]) == {"applicant_name", "phone", "class_12"}
    assert detail["class_levels"] == [12]
    assert rows[0].actor_id == student["id"]
    assert rows[0].actor_email == student["email"]
    serialized = json.dumps(detail)
    assert "Updated Student" not in serialized
    assert "+91 90000 11111" not in serialized

    assert (
        client.patch(
            f"/api/applications/{application_id}", json={}, headers=student_headers
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/applications/{application_id}",
            json={"class_10": None},
            headers=student_headers,
        ).status_code
        == 422
    )

    assert (
        client.patch(
            f"/api/applications/{application_id}",
            json={"applicant_name": "Anonymous"},
        ).status_code
        == 401
    )
    assert (
        client.patch(
            f"/api/applications/{application_id}",
            json={"applicant_name": "Other Student"},
            headers=other_headers,
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/applications/{application_id}",
            json={"applicant_name": "Admin Edit"},
            headers=admin_headers,
        ).status_code
        == 403
    )

    approved_id = _eligible_application(client, student_headers)
    _reviewed_override(client, admin_headers, db, approved_id, "APPROVED")
    blocked = client.patch(
        f"/api/applications/{approved_id}",
        json={"applicant_name": "Too Late"},
        headers=student_headers,
    )
    assert blocked.status_code == 409

    correction_id = _eligible_application(client, student_headers)
    _reviewed_override(
        client, admin_headers, db, correction_id, "CORRECTION REQUIRED"
    )
    corrected = client.patch(
        f"/api/applications/{correction_id}",
        json={"address": "14, New Street, Chennai 600001"},
        headers=student_headers,
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["address"] == "14, New Street, Chennai 600001"

    rejected_id = _eligible_application(client, student_headers)
    _reviewed_override(client, admin_headers, db, rejected_id, "REJECTED")
    inside = client.patch(
        f"/api/applications/{rejected_id}",
        json={"applicant_name": "Appeal Window Edit"},
        headers=student_headers,
    )
    assert inside.status_code == 200, inside.text
    _set_rejection_time(
        db,
        rejected_id,
        datetime.now(timezone.utc) - timedelta(days=8),
    )
    outside = client.patch(
        f"/api/applications/{rejected_id}",
        json={"applicant_name": "After Window"},
        headers=student_headers,
    )
    assert outside.status_code == 409


def test_document_upload_and_delete_edit_guards_and_access(
    client, student_headers, other_headers, admin_headers, db
):
    application_id = _eligible_application(client, student_headers)
    attach_documents(client, student_headers, application_id)
    docs = _documents(db, application_id)
    assert len(docs) == 2
    photo_id = next(doc.id for doc in docs if doc.kind == "photo")
    marksheet_id = next(doc.id for doc in docs if doc.kind != "photo")

    deleted = client.delete(
        f"/api/documents/{photo_id}", headers=student_headers
    )
    assert deleted.status_code == 204, deleted.text
    uploaded = client.post(
        f"/api/applications/{application_id}/documents",
        headers=student_headers,
        data={"kind": "photo"},
        files={
            "file": (
                "portrait.png",
                make_png((360, 480), (190, 170, 150), "portrait"),
                "image/png",
            )
        },
    )
    assert uploaded.status_code == 201, uploaded.text

    assert (
        client.post(
            f"/api/applications/{application_id}/documents",
            headers=other_headers,
            data={"kind": "photo"},
            files={"file": ("portrait.png", make_png((360, 480)), "image/png")},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/documents/{marksheet_id}", headers=other_headers
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/applications/{application_id}/documents",
            data={"kind": "photo"},
            files={"file": ("portrait.png", make_png((360, 480)), "image/png")},
        ).status_code
        == 401
    )
    assert client.delete(f"/api/documents/{marksheet_id}").status_code == 401

    approved_id = _eligible_application(client, student_headers, docs=True)
    _reviewed_override(client, admin_headers, db, approved_id, "APPROVED")
    approved_docs = _documents(db, approved_id)
    approved_photo_id = next(doc.id for doc in approved_docs if doc.kind == "photo")
    assert (
        client.delete(
            f"/api/documents/{approved_photo_id}", headers=student_headers
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/applications/{approved_id}/documents",
            headers=student_headers,
            data={"kind": "photo"},
            files={
                "file": (
                    "portrait.png",
                    make_png((360, 480), (190, 170, 150), "portrait"),
                    "image/png",
                )
            },
        ).status_code
        == 409
    )
    admin_upload = client.post(
        f"/api/applications/{approved_id}/documents",
        headers=admin_headers,
        data={"kind": "photo"},
        files={
            "file": (
                "portrait-admin.png",
                make_png((360, 480), (180, 160, 140), "portrait"),
                "image/png",
            )
        },
    )
    assert admin_upload.status_code == 201, admin_upload.text
    approved_marksheet = next(
        doc.id for doc in approved_docs if doc.kind != "photo"
    )
    assert (
        client.delete(
            f"/api/documents/{approved_marksheet}", headers=admin_headers
        ).status_code
        == 204
    )

    rejected_id = _eligible_application(client, student_headers, docs=True)
    _reviewed_override(client, admin_headers, db, rejected_id, "REJECTED")
    rejected_photo = next(
        doc.id for doc in _documents(db, rejected_id) if doc.kind == "photo"
    )
    assert (
        client.delete(
            f"/api/documents/{rejected_photo}", headers=student_headers
        ).status_code
        == 204
    )
    assert (
        client.post(
            f"/api/applications/{rejected_id}/documents",
            headers=student_headers,
            data={"kind": "photo"},
            files={
                "file": (
                    "portrait.png",
                    make_png((360, 480), (190, 170, 150), "portrait"),
                    "image/png",
                )
            },
        ).status_code
        == 201
    )
    _set_rejection_time(
        db,
        rejected_id,
        datetime.now(timezone.utc) - timedelta(days=8),
    )
    assert (
        client.post(
            f"/api/applications/{rejected_id}/documents",
            headers=student_headers,
            data={"kind": "photo"},
            files={"file": ("portrait.png", make_png((360, 480)), "image/png")},
        ).status_code
        == 409
    )
    remaining = _documents(db, rejected_id)
    assert (
        client.delete(
            f"/api/documents/{remaining[0].id}", headers=student_headers
        ).status_code
        == 409
    )

    appeal_id = _eligible_application(client, student_headers, docs=True)
    _reviewed_override(client, admin_headers, db, appeal_id, "REJECTED")
    appeal_docs = _documents(db, appeal_id)
    assert _submit_appeal(client, student_headers, appeal_id).status_code == 201
    assert (
        client.post(
            f"/api/applications/{appeal_id}/documents",
            headers=student_headers,
            data={"kind": "photo"},
            files={"file": ("portrait.png", make_png((360, 480)), "image/png")},
        ).status_code
        == 409
    )
    assert (
        client.delete(
            f"/api/documents/{appeal_docs[0].id}", headers=student_headers
        ).status_code
        == 409
    )


def test_active_validation_run_blocks_edits_and_reverification(
    client, student_headers, admin_headers, db
):
    application_id = _eligible_application(client, student_headers, docs=True)
    _review(db, application_id)
    _override(client, admin_headers, application_id, "CORRECTION REQUIRED")
    db.expire_all()
    active = ValidationRun(
        application_id=application_id, status=RunStatus.pending.value
    )
    db.add(active)
    db.commit()
    db.refresh(active)
    document = _documents(db, application_id)[0]

    patch = client.patch(
        f"/api/applications/{application_id}",
        json={"applicant_name": "Busy Edit"},
        headers=student_headers,
    )
    assert patch.status_code == 409
    assert "running" in patch.json()["detail"].lower()

    upload = client.post(
        f"/api/applications/{application_id}/documents",
        headers=student_headers,
        data={"kind": "photo"},
        files={"file": ("portrait.png", make_png((360, 480)), "image/png")},
    )
    assert upload.status_code == 409
    delete = client.delete(
        f"/api/documents/{document.id}", headers=student_headers
    )
    assert delete.status_code == 409
    reverify = client.post(
        f"/api/applications/{application_id}/reverification",
        headers=student_headers,
    )
    assert reverify.status_code == 409
    assert "running" in reverify.json()["detail"].lower()


def test_student_appeal_submission_redaction_notifications_audit_and_frozen_deadline(
    client, student_headers, admin_headers, student, admin, db
):
    application_id = _eligible_application(client, student_headers, docs=True)
    _reviewed_override(client, admin_headers, db, application_id, "REJECTED")
    marksheet = next(
        doc for doc in _documents(db, application_id) if doc.kind != "photo"
    )
    reason = f"The marks total is wrong for Aadhaar {SPACED_AADHAAR} on the sheet."

    response = _submit_appeal(
        client,
        student_headers,
        application_id,
        reason=reason,
        document_ids=[marksheet.id],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == APPEAL_STUDENT_KEYS
    assert body["application_id"] == application_id
    assert body["status"] == "pending"
    assert body["document_ids"] == [marksheet.id]
    assert body["decision_reason"] is None
    assert body["decided_at"] is None
    assert MASKED_AADHAAR in body["reason"]
    assert body["deadline"] is not None
    _assert_no_raw_aadhaar(body)

    db.expire_all()
    appeal = db.get(Appeal, body["id"])
    assert appeal is not None
    assert appeal.status == "pending"
    assert appeal.student_id == student["id"]
    assert appeal.document_ids == [marksheet.id]
    assert MASKED_AADHAAR in appeal.reason
    rejection_decision = db.scalar(
        select(ApplicationDecision)
        .where(
            ApplicationDecision.application_id == application_id,
            ApplicationDecision.outcome == CanonicalStatus.rejected.value,
        )
        .order_by(ApplicationDecision.id.desc())
    )
    assert rejection_decision is not None
    assert appeal.rejection_decision_id == rejection_decision.id

    detail = _student_detail(client, student_headers, application_id)
    assert detail["status"] == "APPEAL PENDING"
    assert detail["appeal_deadline"] is not None
    assert set(detail["appeals"][0]) == APPEAL_STUDENT_KEYS
    assert detail["appeals"][0]["reason"] == appeal.reason
    _assert_no_raw_aadhaar(detail)

    admin_detail = _admin_detail(client, admin_headers, application_id)
    assert set(admin_detail["appeals"][0]) == APPEAL_ADMIN_KEYS
    assert admin_detail["appeals"][0]["student_id"] == student["id"]

    list_response = client.get(
        f"/api/applications/{application_id}/appeals", headers=student_headers
    )
    assert list_response.status_code == 200
    assert len(list_response.json()) == 1
    assert set(list_response.json()[0]) == APPEAL_STUDENT_KEYS
    admin_list_response = client.get(
        f"/api/applications/{application_id}/appeals", headers=admin_headers
    )
    assert admin_list_response.status_code == 200
    assert set(admin_list_response.json()[0]) == APPEAL_ADMIN_KEYS

    changed_settings = client.patch(
        "/api/admin/settings",
        json={
            "appeal_window_days": 20,
            "comment": "Phase 4D freeze deadline check",
        },
        headers=admin_headers,
    )
    assert changed_settings.status_code == 200
    after_settings = _student_detail(client, student_headers, application_id)
    original_deadline = datetime.fromisoformat(body["deadline"]).replace(
        tzinfo=None
    )
    frozen_deadline = datetime.fromisoformat(
        after_settings["appeal_deadline"]
    ).replace(tzinfo=None)
    assert frozen_deadline == original_deadline

    audit_rows = _audits(db, "appeal.submitted", application_id)
    assert len(audit_rows) == 1
    audit = audit_rows[0]
    assert audit.actor_id == student["id"]
    assert audit.actor_email == student["email"]
    assert audit.entity_type == "appeal"
    assert audit.entity_id == appeal.id
    assert audit.detail["document_ids"] == [marksheet.id]
    assert MASKED_AADHAAR in audit.detail["reason"]
    _assert_no_raw_aadhaar(audit.detail)

    notifications = _notifications(db, application_id)
    events = [row.event_type for row in notifications]
    assert events.count(NotificationEvent.appeal_received.value) == 1
    assert events.count(NotificationEvent.new_appeal.value) == 1
    received = next(
        row
        for row in notifications
        if row.event_type == NotificationEvent.appeal_received.value
    )
    assert received.recipient_user_id == student["id"]
    assert received.recipient_role == Role.student.value
    assert received.message_en
    new_appeal = next(
        row
        for row in notifications
        if row.event_type == NotificationEvent.new_appeal.value
    )
    assert new_appeal.recipient_user_id == admin["id"]
    assert new_appeal.recipient_role == Role.admin.value
    for row in notifications:
        _assert_no_raw_aadhaar(row.title_en)
        _assert_no_raw_aadhaar(row.title_ta)
        _assert_no_raw_aadhaar(row.message_en)
        _assert_no_raw_aadhaar(row.message_ta)

    duplicate = _submit_appeal(client, student_headers, application_id)
    assert duplicate.status_code == 409


def test_appeal_illegal_statuses_invalid_documents_and_short_reason(
    client, student_headers, other_headers, admin_headers, db
):
    application_id = _eligible_application(client, student_headers)
    not_rejected = _submit_appeal(client, student_headers, application_id)
    assert not_rejected.status_code == 409
    assert "rejected" in not_rejected.json()["detail"].lower()

    other_id = _eligible_application(client, other_headers, docs=True)
    other_doc = _documents(db, other_id)[0]

    _reviewed_override(client, admin_headers, db, application_id, "REJECTED")
    short = _submit_appeal(client, student_headers, application_id, reason="no")
    assert short.status_code == 422
    invalid_doc = _submit_appeal(
        client,
        student_headers,
        application_id,
        document_ids=[other_doc.id],
    )
    assert invalid_doc.status_code == 422
    missing_doc = _submit_appeal(
        client,
        student_headers,
        application_id,
        document_ids=[999999],
    )
    assert missing_doc.status_code == 422

    created = _submit_appeal(client, student_headers, application_id)
    assert created.status_code == 201, created.text
    appeal_id = created.json()["id"]
    rejected = client.post(
        f"/api/admin/appeals/{appeal_id}/reject",
        json={"reason": "The appeal did not provide new evidence."},
        headers=admin_headers,
    )
    assert rejected.status_code == 200, rejected.text

    again = _submit_appeal(client, student_headers, application_id)
    assert again.status_code == 409
    assert "already decided" in again.json()["detail"].lower()
    detail = _student_detail(client, student_headers, application_id)
    assert detail["status"] == "REJECTED"
    assert detail["appeal_window_open"] is False
    assert detail["appeals"][0]["status"] == "rejected"

    approved_id = _eligible_application(client, student_headers)
    _reviewed_override(client, admin_headers, db, approved_id, "APPROVED")
    approved_appeal = _submit_appeal(client, student_headers, approved_id)
    assert approved_appeal.status_code == 409


def test_admin_appeal_list_detail_access_matrix_and_filters(
    client,
    student_headers,
    other_headers,
    admin_headers,
    db,
):
    application_id, appeal = _submit_rejected_appeal(
        client, student_headers, admin_headers, db
    )
    appeal_id = appeal["id"]

    assert client.get("/api/admin/appeals").status_code == 401
    assert (
        client.get("/api/admin/appeals", headers=student_headers).status_code == 403
    )
    assert (
        client.get("/api/admin/appeals", headers=other_headers).status_code == 403
    )
    listing = client.get("/api/admin/appeals", headers=admin_headers)
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["total"] == 1
    assert body["page"] == 1
    assert body["page_size"] == 20
    assert body["counts"] == {"pending": 1, "approved": 0, "rejected": 0, "all": 1}
    assert len(body["items"]) == 1
    assert set(body["items"][0]) == APPEAL_ADMIN_KEYS
    assert body["items"][0]["application_id"] == application_id
    assert body["items"][0]["application_reference"]
    assert body["items"][0]["applicant_name"] == "Test Student"
    assert body["items"][0]["application_status"] == "APPEAL PENDING"

    pending = client.get(
        "/api/admin/appeals?status=pending", headers=admin_headers
    )
    assert pending.status_code == 200
    assert pending.json()["total"] == 1
    rejected_filter = client.get(
        "/api/admin/appeals?status=rejected", headers=admin_headers
    )
    assert rejected_filter.status_code == 200
    assert rejected_filter.json()["total"] == 0
    by_app = client.get(
        f"/api/admin/appeals?application_id={application_id}",
        headers=admin_headers,
    )
    assert by_app.status_code == 200
    assert by_app.json()["total"] == 1
    assert (
        client.get(
            "/api/admin/appeals?application_id=999999", headers=admin_headers
        ).json()["total"]
        == 0
    )
    assert (
        client.get(
            "/api/admin/appeals?status=bogus", headers=admin_headers
        ).status_code
        == 422
    )

    assert client.get(f"/api/admin/appeals/{appeal_id}").status_code == 401
    assert (
        client.get(
            f"/api/admin/appeals/{appeal_id}", headers=student_headers
        ).status_code
        == 403
    )
    detail = client.get(f"/api/admin/appeals/{appeal_id}", headers=admin_headers)
    assert detail.status_code == 200
    assert set(detail.json()) == APPEAL_ADMIN_KEYS
    assert detail.json()["id"] == appeal_id
    assert (
        client.get("/api/admin/appeals/999999", headers=admin_headers).status_code
        == 404
    )

    valid_reason = {"reason": "Checked by an admin."}
    assert (
        client.post(
            f"/api/admin/appeals/{appeal_id}/approve", json=valid_reason
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"/api/admin/appeals/{appeal_id}/approve",
            json=valid_reason,
            headers=student_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/admin/appeals/{appeal_id}/reject",
            json=valid_reason,
            headers=student_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/admin/appeals/{appeal_id}/decide",
            json={"outcome": "approved", **valid_reason},
            headers=student_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/admin/applications/{application_id}/reopen",
            json={"comment": "Reopen requested."},
            headers=student_headers,
        ).status_code
        == 403
    )

    assert (
        client.get(
            f"/api/applications/{application_id}/appeals"
        ).status_code
        == 401
    )
    assert (
        client.get(
            f"/api/applications/{application_id}/appeals",
            headers=other_headers,
        ).status_code
        == 403
    )
    owner_list = client.get(
        f"/api/applications/{application_id}/appeals", headers=student_headers
    )
    assert owner_list.status_code == 200
    assert set(owner_list.json()[0]) == APPEAL_STUDENT_KEYS
    admin_app_list = client.get(
        f"/api/applications/{application_id}/appeals", headers=admin_headers
    )
    assert admin_app_list.status_code == 200
    assert set(admin_app_list.json()[0]) == APPEAL_ADMIN_KEYS

    valid_update = {"applicant_name": "Someone Else"}
    assert (
        client.patch(
            f"/api/applications/{application_id}", json=valid_update
        ).status_code
        == 401
    )
    assert (
        client.patch(
            f"/api/applications/{application_id}",
            json=valid_update,
            headers=other_headers,
        ).status_code
        == 403
    )

    assert (
        client.post(
            f"/api/applications/{application_id}/reverification"
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"/api/applications/{application_id}/reverification",
            headers=other_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/applications/{application_id}/reverification",
            headers=admin_headers,
        ).status_code
        == 403
    )

    assert (
        _submit_appeal(client, other_headers, application_id).status_code == 403
    )
    assert (
        _submit_appeal(client, admin_headers, application_id).status_code == 403
    )
    assert _submit_appeal(
        client, student_headers, application_id
    ).status_code == 409


def test_admin_approve_appeal_decision_audit_notifications_and_review_closure(
    client, student_headers, admin_headers, student, admin, db
):
    application_id = _eligible_application(client, student_headers)
    _reviewed_override(client, admin_headers, db, application_id, "REJECTED")
    _set_review_open(db, application_id)
    appeal_response = _submit_appeal(client, student_headers, application_id)
    assert appeal_response.status_code == 201, appeal_response.text
    appeal_id = appeal_response.json()["id"]

    assert (
        client.post(
            f"/api/admin/appeals/{appeal_id}/approve",
            json={},
            headers=admin_headers,
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/admin/appeals/{appeal_id}/approve",
            json={"reason": "   "},
            headers=admin_headers,
        ).status_code
        == 422
    )

    admin_reason = f"Verified against Aadhaar {RAW_AADHAAR} and the original sheet."
    approved = client.post(
        f"/api/admin/appeals/{appeal_id}/approve",
        json={"comment": admin_reason},
        headers=admin_headers,
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["id"] == appeal_id
    assert body["status"] == "approved"
    assert body["outcome"] == "APPROVED"
    assert body["application_id"] == application_id
    assert body["application_status"] == "APPROVED"
    assert body["previous_status"] == "APPEAL PENDING"
    assert body["decided_by_email"] == admin["email"]
    assert MASKED_AADHAAR in body["appeal"]["decision_reason"]
    _assert_no_raw_aadhaar(body)
    assert set(body["decision"]) >= {"id", "outcome", "rule_trace", "comment"}
    assert body["decision"]["outcome"] == "APPROVED"
    assert body["decision"]["decided_by"] == admin["email"]
    assert body["decision"]["rule_trace"][0]["rule_id"] == "appeal_decision"
    assert body["decision"]["comment"] == body["appeal"]["decision_reason"]

    db.expire_all()
    application = db.get(Application, application_id)
    assert application.status == CanonicalStatus.approved.value
    appeal = db.get(Appeal, appeal_id)
    assert appeal.status == "approved"
    assert MASKED_AADHAAR in appeal.decision_reason
    assert appeal.decided_by_id == admin["id"]
    assert appeal.decided_by_email == admin["email"]
    assert appeal.decided_at is not None

    decisions = list(
        db.scalars(
            select(ApplicationDecision)
            .where(ApplicationDecision.application_id == application_id)
            .order_by(ApplicationDecision.id)
        )
    )
    assert [row.outcome for row in decisions] == ["REJECTED", "APPROVED"]
    assert decisions[1].rule_trace[0]["rule_id"] == "appeal_decision"
    assert decisions[1].decided_by == admin["email"]
    assert MASKED_AADHAAR in decisions[1].comment

    review_item = db.scalar(
        select(ReviewItem).where(ReviewItem.application_id == application_id)
    )
    assert review_item is not None
    assert review_item.status == ReviewStatus.approved.value
    assert MASKED_AADHAAR in review_item.decision_comment
    assert review_item.decided_by == admin["id"]
    assert review_item.decided_at is not None

    audit_rows = _audits(db, "appeal.approved", application_id)
    assert len(audit_rows) == 1
    audit = audit_rows[0]
    assert audit.actor_id == admin["id"]
    assert audit.actor_email == admin["email"]
    assert audit.entity_id == appeal_id
    assert audit.detail["outcome"] == "approved"
    assert audit.detail["decision_id"] == decisions[1].id
    assert MASKED_AADHAAR in audit.detail["reason"]
    _assert_no_raw_aadhaar(audit.detail)

    notifications = _notifications(db, application_id)
    events = [row.event_type for row in notifications]
    assert events.count(NotificationEvent.appeal_decision.value) == 1
    assert events.count(NotificationEvent.approved.value) == 0
    decision_note = next(
        row
        for row in notifications
        if row.event_type == NotificationEvent.appeal_decision.value
    )
    assert decision_note.recipient_user_id == student["id"]
    assert decision_note.recipient_role == Role.student.value
    for row in notifications:
        _assert_no_raw_aadhaar(row.message_en)
        _assert_no_raw_aadhaar(row.message_ta)

    student_detail = _student_detail(client, student_headers, application_id)
    assert student_detail["status"] == "APPROVED"
    assert student_detail["decision"]["outcome"] == "APPROVED"
    assert [row["outcome"] for row in student_detail["decisions"]] == [
        "REJECTED",
        "APPROVED",
    ]
    assert student_detail["appeals"][0]["status"] == "approved"
    assert MASKED_AADHAAR in student_detail["appeals"][0]["decision_reason"]
    assert student_detail["appeals"][0]["deadline"] is not None
    _assert_no_raw_aadhaar(student_detail)

    for path, payload in (
        (f"/api/admin/appeals/{appeal_id}/approve", {"reason": "Again please"}),
        (f"/api/admin/appeals/{appeal_id}/reject", {"reason": "Again please"}),
        (
            f"/api/admin/appeals/{appeal_id}/decide",
            {"outcome": "approved", "reason": "Again please"},
        ),
    ):
        again = client.post(path, json=payload, headers=admin_headers)
        assert again.status_code == 409

    assert (
        client.patch(
            f"/api/applications/{application_id}",
            json={"applicant_name": "Blocked"},
            headers=student_headers,
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/applications/{application_id}/reverification",
            headers=student_headers,
        ).status_code
        == 409
    )


def test_admin_reject_appeal_route_finality_and_no_extra_status_notification(
    client, student_headers, admin_headers, db
):
    application_id = _eligible_application(client, student_headers, docs=True)
    _reviewed_override(client, admin_headers, db, application_id, "REJECTED")
    appeal_response = _submit_appeal(client, student_headers, application_id)
    assert appeal_response.status_code == 201
    appeal_id = appeal_response.json()["id"]

    assert (
        client.post(
            f"/api/admin/appeals/{appeal_id}/reject",
            json={},
            headers=admin_headers,
        ).status_code
        == 422
    )
    rejected = client.post(
        f"/api/admin/appeals/{appeal_id}/reject",
        json={"reason": "No new evidence was supplied."},
        headers=admin_headers,
    )
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert body["status"] == "rejected"
    assert body["outcome"] == "REJECTED"
    assert body["application_status"] == "REJECTED"
    assert body["previous_status"] == "APPEAL PENDING"

    audit_rows = _audits(db, "appeal.rejected", application_id)
    assert len(audit_rows) == 1
    assert audit_rows[0].actor_id is not None
    assert audit_rows[0].detail["outcome"] == "rejected"

    notifications = _notifications(db, application_id)
    events = [row.event_type for row in notifications]
    assert events.count(NotificationEvent.rejected.value) == 1
    assert events.count(NotificationEvent.appeal_decision.value) == 1
    assert events.count(NotificationEvent.approved.value) == 0

    detail = _student_detail(client, student_headers, application_id)
    assert detail["status"] == "REJECTED"
    assert detail["appeal_window_open"] is False
    assert detail["appeals"][0]["status"] == "rejected"
    assert [row["outcome"] for row in detail["decisions"]] == [
        "REJECTED",
        "REJECTED",
    ]

    assert _submit_appeal(
        client, student_headers, application_id
    ).status_code == 409
    assert (
        client.patch(
            f"/api/applications/{application_id}",
            json={"applicant_name": "No longer editable"},
            headers=student_headers,
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/applications/{application_id}/documents",
            headers=student_headers,
            data={"kind": "photo"},
            files={"file": ("portrait.png", make_png((360, 480)), "image/png")},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/applications/{application_id}/reverification",
            headers=student_headers,
        ).status_code
        == 409
    )


def test_admin_decide_appeal_endpoint_approves_and_rejects(
    client, student_headers, admin_headers, db
):
    first_id, first_appeal = _submit_rejected_appeal(
        client, student_headers, admin_headers, db
    )
    second_id, second_appeal = _submit_rejected_appeal(
        client, student_headers, admin_headers, db
    )

    invalid_outcome = client.post(
        f"/api/admin/appeals/{first_appeal['id']}/decide",
        json={"outcome": "maybe", "reason": "Valid reason"},
        headers=admin_headers,
    )
    assert invalid_outcome.status_code == 422
    missing_reason = client.post(
        f"/api/admin/appeals/{first_appeal['id']}/decide",
        json={"outcome": "approved"},
        headers=admin_headers,
    )
    assert missing_reason.status_code == 422

    approved = client.post(
        f"/api/admin/appeals/{first_appeal['id']}/decide",
        json={"outcome": "approved", "reason": "Approved through decide endpoint."},
        headers=admin_headers,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["application_status"] == "APPROVED"
    assert approved.json()["application_id"] == first_id

    rejected = client.post(
        f"/api/admin/appeals/{second_appeal['id']}/decide",
        json={"outcome": "rejected", "reason": "Rejected through decide endpoint."},
        headers=admin_headers,
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["application_status"] == "REJECTED"
    assert rejected.json()["application_id"] == second_id

    for application_id in (first_id, second_id):
        events = [row.event_type for row in _notifications(db, application_id)]
        assert events.count(NotificationEvent.appeal_decision.value) == 1


def test_admin_reopen_after_window_audit_redaction_notifications_and_flow(
    client, student_headers, admin_headers, admin, db, monkeypatch
):
    import app.api.routes.applications as applications_route

    application_id = _eligible_application(client, student_headers, docs=True)
    _reviewed_override(client, admin_headers, db, application_id, "REJECTED")
    _set_rejection_time(
        db,
        application_id,
        datetime.now(timezone.utc) - timedelta(days=10),
    )
    assert _submit_appeal(
        client, student_headers, application_id
    ).status_code == 409
    assert (
        client.post(
            f"/api/applications/{application_id}/reverification",
            headers=student_headers,
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/applications/{application_id}",
            json={"applicant_name": "Too Late"},
            headers=student_headers,
        ).status_code
        == 409
    )

    assert (
        client.post(
            f"/api/admin/applications/{application_id}/reopen",
            json={"comment": "Reopen after window."},
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"/api/admin/applications/{application_id}/reopen",
            json={"comment": "Reopen after window."},
            headers=student_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/admin/applications/{application_id}/reopen",
            json={},
            headers=admin_headers,
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/admin/applications/{application_id}/reopen",
            json={"comment": "   "},
            headers=admin_headers,
        ).status_code
        == 422
    )

    reopen_comment = f"Manual review of Aadhaar {RAW_AADHAAR} approved reopening."
    reopened = client.post(
        f"/api/admin/applications/{application_id}/reopen",
        json={"comment": reopen_comment},
        headers=admin_headers,
    )
    assert reopened.status_code == 200, reopened.text
    body = reopened.json()
    assert body["application_id"] == application_id
    assert body["status"] == "REVERIFICATION PENDING"
    assert body["previous_status"] == "REJECTED"
    assert body["reopened_by_email"] == admin["email"]
    assert MASKED_AADHAAR in body["comment"]
    _assert_no_raw_aadhaar(body)

    db.expire_all()
    application = db.get(Application, application_id)
    assert application.status == CanonicalStatus.reverification_pending.value
    history = list(
        db.scalars(
            select(ApplicationStatusHistory)
            .where(ApplicationStatusHistory.application_id == application_id)
            .order_by(ApplicationStatusHistory.id)
        )
    )
    assert history[-1].from_status == CanonicalStatus.rejected.value
    assert history[-1].to_status == CanonicalStatus.reverification_pending.value

    audit_rows = _audits(db, "application.reopened", application_id)
    assert len(audit_rows) == 1
    audit = audit_rows[0]
    assert audit.actor_id == admin["id"]
    assert audit.actor_email == admin["email"]
    assert MASKED_AADHAAR in audit.detail["comment"]
    _assert_no_raw_aadhaar(audit.detail)
    notifications = _notifications(db, application_id)
    events = [row.event_type for row in notifications]
    assert events.count(NotificationEvent.verification_progress.value) >= 1

    detail = _student_detail(client, student_headers, application_id)
    assert detail["status"] == "REVERIFICATION PENDING"
    assert detail["appeal_window_open"] is False

    edited = client.patch(
        f"/api/applications/{application_id}",
        json={"applicant_name": "Reopened Student"},
        headers=student_headers,
    )
    assert edited.status_code == 200, edited.text
    uploaded = client.post(
        f"/api/applications/{application_id}/documents",
        headers=student_headers,
        data={"kind": "photo"},
        files={
            "file": (
                "portrait.png",
                make_png((360, 480), (190, 170, 150), "portrait"),
                "image/png",
            )
        },
    )
    assert uploaded.status_code == 201, uploaded.text

    monkeypatch.setattr(
        applications_route,
        "run_validation",
        lambda run_id, session_factory: None,
    )
    runs_before = len(
        list(
            db.scalars(
                select(ValidationRun).where(
                    ValidationRun.application_id == application_id
                )
            )
        )
    )
    reverify = client.post(
        f"/api/applications/{application_id}/reverification",
        headers=student_headers,
    )
    assert reverify.status_code == 202, reverify.text
    after_detail = _student_detail(client, student_headers, application_id)
    assert after_detail["status"] == "PROCESSING"
    db.expire_all()
    runs_after = list(
        db.scalars(
            select(ValidationRun)
            .where(ValidationRun.application_id == application_id)
            .order_by(ValidationRun.id)
        )
    )
    assert len(runs_after) == runs_before + 1

    reopen_again = client.post(
        f"/api/admin/applications/{application_id}/reopen",
        json={"comment": "Cannot reopen while processing."},
        headers=admin_headers,
    )
    assert reopen_again.status_code == 409

    approved_id = _eligible_application(client, student_headers)
    _reviewed_override(client, admin_headers, db, approved_id, "APPROVED")
    not_rejected = client.post(
        f"/api/admin/applications/{approved_id}/reopen",
        json={"comment": "Cannot reopen an approved application."},
        headers=admin_headers,
    )
    assert not_rejected.status_code == 409


def test_reverification_from_correction_runs_decision_engine_and_keeps_history(
    client, student_headers, admin_headers, student, db, monkeypatch
):
    application_id = _eligible_application(client, student_headers, docs=True)
    _review(db, application_id)
    _override(
        client,
        admin_headers,
        application_id,
        "CORRECTION REQUIRED",
        comment="Correct the address and replace the mark sheet.",
    )
    db.expire_all()
    old_runs = list(
        db.scalars(
            select(ValidationRun)
            .where(ValidationRun.application_id == application_id)
            .order_by(ValidationRun.id)
        )
    )
    assert len(old_runs) == 1
    old_run_id = old_runs[0].id
    old_decisions = list(
        db.scalars(
            select(ApplicationDecision)
            .where(ApplicationDecision.application_id == application_id)
            .order_by(ApplicationDecision.id)
        )
    )
    assert [row.outcome for row in old_decisions] == ["CORRECTION REQUIRED"]

    edited = client.patch(
        f"/api/applications/{application_id}",
        json={"address": "14, Updated Street, Chennai 600001"},
        headers=student_headers,
    )
    assert edited.status_code == 200, edited.text
    # Upload a distinctly different marksheet image (solid red color so
    # phash won't match the original beige marksheet, avoiding duplicate detection)
    replacement = client.post(
        f"/api/applications/{application_id}/documents",
        headers=student_headers,
        data={"kind": "marksheet"},
        files={
            "file": (
                "sheet2.png",
                make_png((1240, 1754), (255, 0, 0), "solid"),
                "image/png",
            )
        },
    )
    assert replacement.status_code == 201, replacement.text

    _patch_extraction(monkeypatch, _extraction())
    reverify = client.post(
        f"/api/applications/{application_id}/reverification",
        headers=student_headers,
    )
    assert reverify.status_code == 202, reverify.text
    run_body = reverify.json()
    assert run_body["id"] != old_run_id

    detail = _student_detail(client, student_headers, application_id)
    db.expire_all()
    debug_run = db.get(ValidationRun, run_body["id"])
    print("DEBUG WARNINGS", [(f.category, f.field, f.severity, f.detail) for f in debug_run.findings if f.severity in ("warning", "critical")])
    print("DEBUG DECISION", json.dumps(detail.get("decision", {}), default=str))
    assert detail["status"] == "APPROVED"
    assert detail["decision"]["outcome"] == "APPROVED"
    assert len(detail["decisions"]) == 2
    assert [row["outcome"] for row in detail["decisions"]] == [
        "CORRECTION REQUIRED",
        "APPROVED",
    ]

    db.expire_all()
    runs = list(
        db.scalars(
            select(ValidationRun)
            .where(ValidationRun.application_id == application_id)
            .order_by(ValidationRun.id)
        )
    )
    assert [row.id for row in runs] == [old_run_id, run_body["id"]]
    assert runs[0].status == RunStatus.completed.value
    assert runs[1].status == RunStatus.completed.value
    decisions = list(
        db.scalars(
            select(ApplicationDecision)
            .where(ApplicationDecision.application_id == application_id)
            .order_by(ApplicationDecision.id)
        )
    )
    assert [row.outcome for row in decisions] == [
        "CORRECTION REQUIRED",
        "APPROVED",
    ]
    history = list(
        db.scalars(
            select(ApplicationStatusHistory)
            .where(ApplicationStatusHistory.application_id == application_id)
            .order_by(ApplicationStatusHistory.id)
        )
    )
    statuses = [row.to_status for row in history]
    assert "CORRECTION REQUIRED" in statuses
    assert "REVERIFICATION PENDING" in statuses
    assert "PROCESSING" in statuses
    assert statuses[-1] == "APPROVED"

    reverify_audits = _audits(db, "reverification.requested", application_id)
    assert len(reverify_audits) == 1
    assert reverify_audits[0].actor_id == student["id"]
    assert reverify_audits[0].actor_email == student["email"]
    assert reverify_audits[0].detail["run_id"] == run_body["id"]
    started_audits = _audits(db, "validation.started", application_id)
    assert any(
        row.entity_id == run_body["id"] and row.entity_type == "validation_run"
        for row in started_audits
    )

    events = [row.event_type for row in _notifications(db, application_id)]
    assert events.count(NotificationEvent.approved.value) == 1
    assert events.count(NotificationEvent.verification_progress.value) >= 1


def test_reverification_from_rejected_window_and_document_requirements(
    client,
    student_headers,
    other_headers,
    admin_headers,
    db,
    monkeypatch,
):
    import app.api.routes.applications as applications_route

    rejected_id = _eligible_application(client, student_headers, docs=True)
    _review(db, rejected_id)
    _override(client, admin_headers, rejected_id, "REJECTED")
    db.expire_all()
    old_runs = list(
        db.scalars(
            select(ValidationRun)
            .where(ValidationRun.application_id == rejected_id)
            .order_by(ValidationRun.id)
        )
    )
    rejection_decisions = list(
        db.scalars(
            select(ApplicationDecision)
            .where(ApplicationDecision.application_id == rejected_id)
            .order_by(ApplicationDecision.id)
        )
    )
    monkeypatch.setattr(
        applications_route,
        "run_validation",
        lambda run_id, session_factory: None,
    )

    assert (
        client.post(
            f"/api/applications/{rejected_id}/reverification"
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"/api/applications/{rejected_id}/reverification",
            headers=other_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/applications/{rejected_id}/reverification",
            headers=admin_headers,
        ).status_code
        == 403
    )

    reverify = client.post(
        f"/api/applications/{rejected_id}/reverification",
        headers=student_headers,
    )
    assert reverify.status_code == 202, reverify.text
    new_run_id = reverify.json()["id"]
    detail = _student_detail(client, student_headers, rejected_id)
    assert detail["status"] == "PROCESSING"
    db.expire_all()
    runs = list(
        db.scalars(
            select(ValidationRun)
            .where(ValidationRun.application_id == rejected_id)
            .order_by(ValidationRun.id)
        )
    )
    assert [row.id for row in runs] == [old_runs[0].id, new_run_id]
    decisions = list(
        db.scalars(
            select(ApplicationDecision)
            .where(ApplicationDecision.application_id == rejected_id)
            .order_by(ApplicationDecision.id)
        )
    )
    assert [row.id for row in decisions] == [row.id for row in rejection_decisions]
    assert len(_audits(db, "reverification.requested", rejected_id)) == 1
    assert len(_audits(db, "validation.started", rejected_id)) == 1

    empty_id = _eligible_application(client, student_headers)
    missing_marksheet = client.post(
        f"/api/applications/{empty_id}/reverification",
        headers=student_headers,
    )
    assert missing_marksheet.status_code == 422
    assert "mark sheet" in missing_marksheet.json()["detail"].lower()
    marksheet = client.post(
        f"/api/applications/{empty_id}/documents",
        headers=student_headers,
        data={"kind": "marksheet"},
        files={
            "file": (
                "sheet.png",
                make_png((1240, 1754)),
                "image/png",
            )
        },
    )
    assert marksheet.status_code == 201
    missing_photo = client.post(
        f"/api/applications/{empty_id}/reverification",
        headers=student_headers,
    )
    assert missing_photo.status_code == 422
    assert "photograph" in missing_photo.json()["detail"].lower()
    photo = client.post(
        f"/api/applications/{empty_id}/documents",
        headers=student_headers,
        data={"kind": "photo"},
        files={
            "file": (
                "portrait.png",
                make_png((360, 480), (190, 170, 150), "portrait"),
                "image/png",
            )
        },
    )
    assert photo.status_code == 201
    success = client.post(
        f"/api/applications/{empty_id}/reverification",
        headers=student_headers,
    )
    assert success.status_code == 202, success.text

    approved_id = _eligible_application(client, student_headers, docs=True)
    _reviewed_override(client, admin_headers, db, approved_id, "APPROVED")
    assert (
        client.post(
            f"/api/applications/{approved_id}/reverification",
            headers=student_headers,
        ).status_code
        == 409
    )

    appeal_id = _eligible_application(client, student_headers, docs=True)
    _reviewed_override(client, admin_headers, db, appeal_id, "REJECTED")
    assert _submit_appeal(client, student_headers, appeal_id).status_code == 201
    assert (
        client.post(
            f"/api/applications/{appeal_id}/reverification",
            headers=student_headers,
        ).status_code
        == 409
    )


def test_status_machine_phase4d_transitions_and_illegal_changes():
    assert ALLOWED_TRANSITIONS[CanonicalStatus.rejected] >= {
        CanonicalStatus.appeal_pending,
        CanonicalStatus.reverification_pending,
    }
    assert ALLOWED_TRANSITIONS[CanonicalStatus.approved] == frozenset()
    assert ALLOWED_TRANSITIONS[CanonicalStatus.appeal_pending] == frozenset(
        {CanonicalStatus.approved, CanonicalStatus.rejected}
    )
    assert ALLOWED_TRANSITIONS[CanonicalStatus.reverification_pending] == frozenset(
        {CanonicalStatus.processing}
    )
    for status in (
        CanonicalStatus.submitted,
        CanonicalStatus.processing,
        CanonicalStatus.verified,
        CanonicalStatus.pending_admin_review,
    ):
        assert CanonicalStatus.reverification_pending in ALLOWED_TRANSITIONS[status]

    def _application(status: str) -> Application:
        return Application(
            reference="MH26-PH4D001",
            student_id=1,
            applicant_name="Test Student",
            date_of_birth=date(2008, 4, 18),
            father_name="Ravi Student",
            mother_name="Lakshmi Student",
            phone="+91 98765 43210",
            address="12, Gandhi Street, Chennai 600028",
            status=status,
        )

    with pytest.raises(IllegalStatusTransition):
        change_status(
            _application(CanonicalStatus.approved.value),
            CanonicalStatus.processing,
            None,
            "Illegal approved transition.",
        )
    with pytest.raises(IllegalStatusTransition):
        change_status(
            _application(CanonicalStatus.rejected.value),
            CanonicalStatus.approved,
            None,
            "Illegal rejected transition.",
        )
    with pytest.raises(IllegalStatusTransition):
        change_status(
            _application(CanonicalStatus.appeal_pending.value),
            CanonicalStatus.processing,
            None,
            "Illegal appeal-pending transition.",
        )
