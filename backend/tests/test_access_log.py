from __future__ import annotations

import pytest
from starlette.requests import Request
from sqlalchemy import select

from app.models.access_log import DocumentAccessLog
from app.models.document import Document
from app.models.user import User
from app.services.access_log import (
    ACCESS_ACTIONS,
    AccessAction,
    log_denied_access,
    log_document_access,
)
from tests.conftest import TestingSession, make_user


def _request(user_agent: str = "pytest-agent/1.0") -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/documents/1/preview",
            "headers": [(b"user-agent", user_agent.encode("utf-8"))],
            "client": ("127.0.0.1", 50000),
        }
    )


def test_all_seven_actions_are_accepted_and_unknown_rejected(db):
    assert ACCESS_ACTIONS == (
        "preview",
        "view",
        "download",
        "replace",
        "correct-value",
        "delete",
        "denied",
    )
    for action in ACCESS_ACTIONS:
        entry = log_document_access(
            db,
            action=action,
            user_id=1,
            user_role="student",
            user_name="Test Student",
            user_email="student@example.com",
            document_id=5,
            application_id=9,
        )
        assert entry.action == action
        assert entry.id is not None

    with pytest.raises(ValueError):
        log_document_access(db, action="viewed", user_id=1)
    assert db.query(DocumentAccessLog).count() == 7


def test_snapshot_is_sanitized_and_never_stores_full_aadhaar(db, student):
    user = db.get(User, student["id"])
    assert user is not None
    user.full_name = "Asha 1234 5678 9012"
    user.email = "aadhaar.1234-5678-9012@example.com"
    document = Document(
        id=77,
        application_id=13,
        original_filename="1234 5678 9012 marksheet.pdf",
    )

    entry = log_document_access(
        db,
        action=AccessAction.preview,
        user=user,
        document=document,
        request=_request("agent 1234 5678 9012"),
    )

    fields = {
        column.name: getattr(entry, column.name)
        for column in DocumentAccessLog.__table__.columns
    }
    serialized = " ".join(str(value) for value in fields.values() if value is not None)
    assert "1234 5678 9012" not in serialized
    assert "123456789012" not in serialized
    assert entry.user_name == "Asha XXXX XXXX 9012"
    assert "XXXX XXXX 9012" in entry.user_email
    assert entry.filename == "aadhaar-9012 marksheet.pdf"
    assert entry.ip == "127.0.0.1"
    assert "XXXX XXXX 9012" in entry.user_agent
    assert entry.document_id == 77
    assert entry.application_id == 13
    assert set(DocumentAccessLog.__table__.columns.keys()) == {
        "id",
        "user_id",
        "user_role",
        "user_name",
        "user_email",
        "document_id",
        "application_id",
        "action",
        "filename",
        "ip",
        "user_agent",
        "created_at",
    }


def test_denied_access_commits_before_the_route_raises(db, student):
    user = db.get(User, student["id"])
    assert user is not None
    document = Document(
        id=88,
        application_id=21,
        original_filename="123456789012 income.pdf",
    )

    entry = log_denied_access(
        db,
        request=_request(),
        user=user,
        document=document,
    )
    assert entry.action == "denied"
    assert entry.user_id == student["id"]
    assert entry.user_role == "student"
    assert entry.document_id == 88
    assert entry.application_id == 21
    assert entry.filename == "aadhaar-9012 income.pdf"

    # Simulate the request session rolling back as the HTTPException unwinds.
    db.rollback()

    fresh = TestingSession()
    try:
        stored = fresh.execute(
            select(DocumentAccessLog).where(DocumentAccessLog.id == entry.id)
        ).scalar_one_or_none()
        assert stored is not None
        assert stored.action == "denied"
        assert stored.ip == "127.0.0.1"
    finally:
        fresh.close()


def test_anonymous_denied_attempt_is_logged_without_actor(db):
    entry = log_denied_access(
        db,
        request=_request(),
        document_id=3,
        application_id=2,
        filename="aadhaar-1234.png",
    )
    assert entry.user_id is None
    assert entry.user_name is None
    assert entry.user_email is None
    assert entry.user_role == "anonymous"
    assert entry.document_id == 3
    assert entry.application_id == 2
    assert entry.action == "denied"

    fresh = TestingSession()
    try:
        stored = fresh.get(DocumentAccessLog, entry.id)
        assert stored is not None
        assert stored.action == "denied"
        assert stored.user_role == "anonymous"
    finally:
        fresh.close()


def test_user_snapshot_redacts_long_user_agent_and_email(db):
    created = make_user(
        "long-user@test.example", "Student@2026", "student", "Long User"
    )
    user = db.get(User, created["id"])
    assert user is not None
    entry = log_document_access(
        db,
        action="view",
        user=user,
        request=_request("A" * 400),
    )
    assert entry.user_name == "Long User"
    assert entry.user_email == "long-user@test.example"
    assert entry.user_role == "student"
    assert entry.user_agent is not None
    assert len(entry.user_agent) == 255
