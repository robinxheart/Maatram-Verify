from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.application import Application
from app.models.enums import CanonicalStatus
from app.models.status_history import ApplicationStatusHistory
from app.models.user import User
from app.services.status import (
    ALLOWED_TRANSITIONS,
    IllegalStatusTransition,
    canonical_status,
    change_status,
    status_filter_values,
)
from tests.conftest import TestingSession
from tests.payloads import application_payload

CANONICAL = list(CanonicalStatus)
STATUS_PAIRS = [
    (source, target)
    for source in CANONICAL
    for target in CANONICAL
    if source != target
]


@pytest.mark.parametrize(
    ("legacy", "expected"),
    [
        ("draft", "SUBMITTED"),
        ("submitted", "SUBMITTED"),
        ("processing", "PROCESSING"),
        ("needs_review", "PENDING ADMIN REVIEW"),
        ("verified", "VERIFIED"),
        ("approved", "APPROVED"),
        ("rejected", "REJECTED"),
        ("CORRECTION REQUIRED", "CORRECTION REQUIRED"),
        ("REVERIFICATION PENDING", "REVERIFICATION PENDING"),
        ("PENDING ADMIN REVIEW", "PENDING ADMIN REVIEW"),
        ("APPEAL PENDING", "APPEAL PENDING"),
    ],
)
def test_canonical_status_maps_legacy_and_canonical_values(legacy, expected):
    assert canonical_status(legacy) == expected


def test_canonical_status_rejects_unknown_values():
    with pytest.raises(ValueError):
        canonical_status("not-a-status")


@pytest.mark.parametrize(
    ("source", "target"),
    STATUS_PAIRS,
    ids=lambda value: value.value if isinstance(value, CanonicalStatus) else str(value),
)
def test_every_canonical_transition_is_allowed_or_rejected(source, target):
    application = Application(status=source.value)
    application.id = 1
    should_allow = target in ALLOWED_TRANSITIONS[source]

    if should_allow:
        entry = change_status(application, target, None, "Test transition.")
        assert application.status == target.value
        assert entry is not None
        assert entry.from_status == source.value
        assert entry.to_status == target.value
        assert entry.changed_by == "system"
        assert entry.role_label == "system"
    else:
        with pytest.raises(IllegalStatusTransition) as error:
            change_status(application, target, None, "Illegal transition.")
        assert error.value.from_status == source.value
        assert error.value.to_status == target.value
        assert application.status == source.value
        assert len(application.status_history) == 0


@pytest.mark.parametrize("target", CANONICAL)
def test_initial_status_only_allows_submitted(target):
    application = Application(status=None)
    application.id = 1
    if target == CanonicalStatus.submitted:
        entry = change_status(application, target, None, "Application created.")
        assert entry is not None
        assert entry.from_status is None
        assert application.status == "SUBMITTED"
    else:
        with pytest.raises(IllegalStatusTransition):
            change_status(application, target, None, "Bad initial status.")
        assert application.status is None
        assert len(application.status_history) == 0


def test_same_status_is_an_idempotent_noop_and_keeps_legacy_storage():
    application = Application(status="submitted")
    application.id = 1
    assert change_status(application, "SUBMITTED", None, "No change.") is None
    assert application.status == "submitted"
    assert len(application.status_history) == 0


def test_change_status_records_user_actor_and_plain_reason():
    application = Application(status=CanonicalStatus.submitted.value)
    application.id = 9
    actor = SimpleNamespace(id=42, role="admin")
    entry = change_status(application, "PROCESSING", actor, "  Checks\n started.  ")
    assert entry is not None
    assert entry.application_id == 9
    assert entry.from_status == "SUBMITTED"
    assert entry.to_status == "PROCESSING"
    assert entry.changed_by == "42"
    assert entry.role_label == "admin"
    assert entry.reason == "Checks started."
    assert entry.public_reason is None


def test_change_status_records_optional_public_reason_separately():
    application = Application(status=CanonicalStatus.submitted.value)
    application.id = 9
    entry = change_status(
        application,
        "PROCESSING",
        None,
        "  Internal OCR detail: entered 92 but sheet reads 90.  ",
        public_reason="  Your documents are being checked  ",
    )
    assert entry is not None
    assert entry.reason == "Internal OCR detail: entered 92 but sheet reads 90."
    assert entry.public_reason == "Your documents are being checked"


def test_phase_four_transitions_are_declared():
    assert CanonicalStatus.appeal_pending in ALLOWED_TRANSITIONS[CanonicalStatus.rejected]
    assert ALLOWED_TRANSITIONS[CanonicalStatus.appeal_pending] == frozenset(
        {CanonicalStatus.approved, CanonicalStatus.rejected}
    )
    assert (
        CanonicalStatus.reverification_pending
        in ALLOWED_TRANSITIONS[CanonicalStatus.correction_required]
    )
    assert ALLOWED_TRANSITIONS[CanonicalStatus.reverification_pending] == frozenset(
        {CanonicalStatus.processing}
    )
    assert ALLOWED_TRANSITIONS[CanonicalStatus.approved] == frozenset()


def test_status_filter_values_match_canonical_and_legacy_aliases():
    assert status_filter_values("PENDING ADMIN REVIEW") == {
        "PENDING ADMIN REVIEW",
        "needs_review",
    }
    assert status_filter_values("needs_review") == {
        "PENDING ADMIN REVIEW",
        "needs_review",
    }
    assert status_filter_values("submitted") == {"SUBMITTED", "submitted", "draft"}
    assert status_filter_values("custom") == {"custom"}


def test_creation_records_student_history_and_admin_sees_actor(
    client, student, student_headers, admin_headers
):
    payload = application_payload()
    response = client.post("/api/applications", json=payload, headers=student_headers)
    assert response.status_code == 201, response.text
    application_id = response.json()["id"]

    student_view = client.get(
        f"/api/applications/{application_id}", headers=student_headers
    ).json()
    assert student_view["status"] == "SUBMITTED"
    assert len(student_view["status_history"]) == 1
    student_row = student_view["status_history"][0]
    assert set(student_row) == {"status", "public_reason", "created_at"}
    assert student_row["status"] == "SUBMITTED"
    assert student_row["public_reason"] == "Your application was submitted"

    admin_view = client.get(
        f"/api/applications/{application_id}", headers=admin_headers
    ).json()
    admin_row = admin_view["status_history"][0]
    assert set(admin_row) == {
        "status",
        "from_status",
        "changed_by",
        "role_label",
        "reason",
        "created_at",
    }
    assert admin_row["status"] == "SUBMITTED"
    assert admin_row["from_status"] is None
    assert admin_row["changed_by"] == str(student["id"])
    assert admin_row["role_label"] == "student"
    assert admin_row["reason"] == "Application submitted."

    session = TestingSession()
    try:
        stored = session.scalars(
            select(ApplicationStatusHistory).where(
                ApplicationStatusHistory.application_id == application_id
            )
        ).all()
        assert len(stored) == 1
        assert stored[0].to_status == "SUBMITTED"
        assert stored[0].reason == "Application submitted."
        assert stored[0].public_reason is None
    finally:
        session.close()


def test_legacy_status_is_serialized_canonically_and_filter_matches_both(
    client, student, student_headers, admin_headers
):
    payload = application_payload()
    created = client.post("/api/applications", json=payload, headers=student_headers).json()
    application_id = created["id"]

    session = TestingSession()
    try:
        application = session.get(Application, application_id)
        assert application is not None
        application.status = "needs_review"
        session.add(
            ApplicationStatusHistory(
                application_id=application_id,
                from_status=None,
                to_status="needs_review",
                changed_by="system",
                role_label="system",
                reason="Legacy status recorded.",
            )
        )
        session.commit()
    finally:
        session.close()

    student_view = client.get(
        f"/api/applications/{application_id}", headers=student_headers
    ).json()
    assert student_view["status"] == "PENDING ADMIN REVIEW"
    assert [row["status"] for row in student_view["status_history"]] == [
        "SUBMITTED",
        "PENDING ADMIN REVIEW",
    ]
    assert (
        student_view["status_history"][-1]["public_reason"]
        == "Your application needs additional verification"
    )
    assert "Legacy status recorded." not in str(student_view["status_history"])

    for query in ("PENDING ADMIN REVIEW", "needs_review"):
        listed = client.get(
            "/api/applications", params={"status": query}, headers=student_headers
        ).json()
        assert listed["total"] == 1, query
        assert listed["items"][0]["status"] == "PENDING ADMIN REVIEW"

    overview = client.get("/api/admin/overview", headers=admin_headers).json()
    assert overview["by_status"]["PENDING ADMIN REVIEW"] == 1
    assert "needs_review" not in overview["by_status"]

    session = TestingSession()
    try:
        stored = session.get(Application, application_id)
        assert stored is not None
        assert stored.status == "needs_review"
    finally:
        session.close()


def test_api_transition_history_persists_actor_and_plain_reason(
    client, student, student_headers, admin_headers
):
    created = client.post(
        "/api/applications", json=application_payload(), headers=student_headers
    ).json()
    application_id = created["id"]

    session = TestingSession()
    try:
        application = session.get(Application, application_id)
        admin = session.scalar(select(User).where(User.role == "admin"))
        assert application is not None and admin is not None
        change_status(application, "PROCESSING", student, "Checks started.")
        change_status(
            application,
            CanonicalStatus.pending_admin_review,
            admin,
            "Checks need a review.",
        )
        session.commit()
    finally:
        session.close()

    student_view = client.get(
        f"/api/applications/{application_id}", headers=student_headers
    ).json()
    assert [row["status"] for row in student_view["status_history"]] == [
        "SUBMITTED",
        "PROCESSING",
        "PENDING ADMIN REVIEW",
    ]
    assert [row["public_reason"] for row in student_view["status_history"]] == [
        "Your application was submitted",
        "Your documents are being checked",
        "Your application needs additional verification",
    ]
    for row in student_view["status_history"]:
        assert set(row) == {"status", "public_reason", "created_at"}
    assert "Checks started." not in str(student_view["status_history"])
    assert "Checks need a review." not in str(student_view["status_history"])

    admin_view = client.get(
        f"/api/applications/{application_id}", headers=admin_headers
    ).json()
    latest = admin_view["status_history"][-1]
    assert latest["status"] == "PENDING ADMIN REVIEW"
    assert latest["from_status"] == "PROCESSING"
    assert latest["changed_by"] == str(admin.id)
    assert latest["role_label"] == "admin"
    assert latest["reason"] == "Checks need a review."


def test_student_history_returns_explicit_public_reason_and_hides_internal_reason(
    client, student, student_headers, admin_headers
):
    created = client.post(
        "/api/applications", json=application_payload(), headers=student_headers
    ).json()
    application_id = created["id"]

    session = TestingSession()
    try:
        application = session.get(Application, application_id)
        assert application is not None
        change_status(
            application,
            CanonicalStatus.processing,
            None,
            "INTERNAL-SECRET: OCR mismatch on Mathematics 92 vs 90.",
            public_reason="Your documents are being checked",
        )
        session.commit()
    finally:
        session.close()

    student_response = client.get(
        f"/api/applications/{application_id}", headers=student_headers
    )
    assert student_response.status_code == 200
    assert "INTERNAL-SECRET" not in student_response.text
    student_history = student_response.json()["status_history"]
    latest = student_history[-1]
    assert set(latest) == {"status", "public_reason", "created_at"}
    assert latest["status"] == "PROCESSING"
    assert latest["public_reason"] == "Your documents are being checked"

    admin_view = client.get(
        f"/api/applications/{application_id}", headers=admin_headers
    ).json()
    assert (
        admin_view["status_history"][-1]["reason"]
        == "INTERNAL-SECRET: OCR mismatch on Mathematics 92 vs 90."
    )
