from __future__ import annotations

import importlib.util
import io
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image
from sqlalchemy import func, select

from app.models.access_log import DocumentAccessLog
from app.models.document import ExtractedMark
from tests.conftest import TestingSession
from tests.payloads import application_payload

NAMES = {
    "student@test.example": "Test Student",
    "other@test.example": "Other Student",
    "admin@test.example": "Test Admin",
}


def _png(size: tuple[int, int] = (360, 480), colour=(220, 210, 190)) -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", size, colour)
    image.save(buffer, format="PNG", compress_level=0)
    return buffer.getvalue()


def _create_application(client, headers) -> int:
    response = client.post(
        "/api/applications", json=application_payload(), headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _upload(
    client, headers, application_id: int, *, name: str = "sheet.png", colour=(220, 210, 190)
) -> int:
    response = client.post(
        f"/api/applications/{application_id}/documents",
        headers=headers,
        data={"kind": "marksheet"},
        files={"file": (name, _png(colour=colour), "image/png")},
    )
    assert response.status_code == 201, response.text
    return response.json()["document"]["id"]


def _add_row(
    *,
    action: str,
    created_at: datetime,
    user: dict | None = None,
    user_name: str | None = None,
    user_role: str | None = None,
    user_email: str | None = None,
    document_id: int | None = None,
    application_id: int | None = None,
    filename: str | None = "sheet.png",
    ip: str | None = "10.0.0.5",
    user_agent: str | None = "pytest-agent/1.0",
) -> int:
    session = TestingSession()
    try:
        if user is not None:
            user_id = user["id"]
            resolved_role = user["role"]
            resolved_email = user["email"]
            resolved_name = user_name or NAMES.get(user["email"], user["email"])
        else:
            user_id = None
            resolved_role = user_role or "anonymous"
            resolved_email = user_email
            resolved_name = user_name
        row = DocumentAccessLog(
            user_id=user_id,
            user_role=resolved_role,
            user_name=resolved_name,
            user_email=resolved_email,
            document_id=document_id,
            application_id=application_id,
            action=action,
            filename=filename,
            ip=ip,
            user_agent=user_agent,
            created_at=created_at,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return row.id
    finally:
        session.close()


def _rows() -> list[DocumentAccessLog]:
    session = TestingSession()
    try:
        return list(
            session.scalars(select(DocumentAccessLog).order_by(DocumentAccessLog.id))
        )
    finally:
        session.close()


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


def test_application_document_access_is_role_aware_and_never_leaks_to_students(
    client,
    student,
    other_student,
    admin,
    student_headers,
    other_headers,
    admin_headers,
):
    application_id = _create_application(client, student_headers)
    document_id = _upload(client, student_headers, application_id)

    # Authorised rows: one by the student, two by an admin.
    preview = client.get(
        f"/api/documents/{document_id}/preview", headers=student_headers
    )
    assert preview.status_code == 200
    admin_view = client.get(
        f"/api/documents/{document_id}/extracted", headers=admin_headers
    )
    assert admin_view.status_code == 200
    admin_download = client.get(
        f"/api/documents/{document_id}/file?download=1", headers=admin_headers
    )
    assert admin_download.status_code == 200

    # Denied attempts: another student on the document and application, plus
    # an anonymous attempt on the application history itself.
    assert (
        client.get(
            f"/api/documents/{document_id}/preview", headers=other_headers
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/applications/{application_id}/document-access",
            headers=other_headers,
        ).status_code
        == 403
    )
    anonymous = client.get(f"/api/applications/{application_id}/document-access")
    assert anonymous.status_code == 401
    assert anonymous.headers["www-authenticate"] == "Bearer"

    student_response = client.get(
        f"/api/applications/{application_id}/document-access",
        headers=student_headers,
    )
    assert student_response.status_code == 200
    student_body = student_response.json()
    assert set(student_body) == {"items", "total"}
    assert student_body["total"] == 3
    assert len(student_body["items"]) == 3
    assert [item["action"] for item in student_body["items"]] == [
        "download",
        "view",
        "preview",
    ]
    assert [item["role_label"] for item in student_body["items"]] == [
        "Maatram reviewer",
        "Maatram reviewer",
        "You",
    ]
    for item in student_body["items"]:
        assert set(item) == {"action", "created_at", "role_label"}
        assert item["created_at"]

    student_text = student_response.text
    for forbidden in (
        admin["email"],
        "Test Admin",
        other_student["email"],
        "Other Student",
        "10.0.0.5",
        "testclient",
        "pytest-agent",
        "denied",
    ):
        assert forbidden not in student_text
    student_keys = _all_keys(student_body)
    for forbidden_key in (
        "user_id",
        "user_name",
        "user_email",
        "user_role",
        "document_id",
        "application_id",
        "filename",
        "ip",
        "user_agent",
    ):
        assert forbidden_key not in student_keys

    admin_response = client.get(
        f"/api/applications/{application_id}/document-access",
        headers=admin_headers,
    )
    assert admin_response.status_code == 200
    admin_body = admin_response.json()
    assert admin_body["total"] == 6
    assert [item["action"] for item in admin_body["items"]] == [
        "denied",
        "denied",
        "denied",
        "download",
        "view",
        "preview",
    ]
    admin_items = admin_body["items"]
    assert admin_items[0]["user_id"] is None
    assert admin_items[0]["user_role"] == "anonymous"
    assert admin_items[0]["document_id"] is None
    assert admin_items[0]["filename"] is None
    assert admin_items[1]["user_id"] == other_student["id"]
    assert admin_items[1]["user_role"] == "student"
    assert admin_items[2]["user_id"] == other_student["id"]
    assert admin_items[2]["document_id"] == document_id
    assert admin_items[3]["user_id"] == admin["id"]
    assert admin_items[3]["user_role"] == "admin"
    assert admin_items[3]["user_name"] == "Test Admin"
    assert admin_items[3]["user_email"] == admin["email"]
    assert admin_items[3]["ip"]
    assert admin_items[3]["user_agent"]
    assert admin_items[3]["filename"] == "sheet.png"
    assert admin_items[5]["user_id"] == student["id"]

    # The student view request itself must not add an access row, and still
    # excludes everything denied.
    assert len(_rows()) == 6


def test_admin_document_access_filters_and_pagination(
    client,
    student,
    other_student,
    admin,
    student_headers,
    other_headers,
    admin_headers,
):
    application_id = _create_application(client, student_headers)
    document_id = _upload(client, student_headers, application_id, name="sheet.png")
    other_application = _create_application(client, other_headers)
    other_document = _upload(
        client, other_headers, other_application, name="other.png", colour=(200, 200, 220)
    )

    row_ids = {
        "preview": _add_row(
            action="preview",
            created_at=datetime(2026, 1, 10, 9, 0, tzinfo=timezone.utc),
            user=student,
            document_id=document_id,
            application_id=application_id,
            filename="sheet.png",
        ),
        "view": _add_row(
            action="view",
            created_at=datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc),
            user=admin,
            document_id=document_id,
            application_id=application_id,
            filename="sheet.png",
            ip="10.0.0.9",
        ),
        "download": _add_row(
            action="download",
            created_at=datetime(2026, 1, 11, 0, 0, tzinfo=timezone.utc),
            user=admin,
            document_id=other_document,
            application_id=other_application,
            filename="other.png",
            ip="10.0.0.9",
        ),
        "denied": _add_row(
            action="denied",
            created_at=datetime(2026, 1, 11, 23, 59, tzinfo=timezone.utc),
            user_role="anonymous",
            document_id=other_document,
            application_id=other_application,
            filename="other.png",
            ip="10.0.0.7",
        ),
        "correct": _add_row(
            action="correct-value",
            created_at=datetime(2026, 1, 12, 10, 0, tzinfo=timezone.utc),
            user=admin,
            document_id=document_id,
            application_id=application_id,
            filename="sheet.png",
            ip="10.0.0.9",
        ),
    }

    response = client.get("/api/admin/document-access", headers=admin_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 5
    assert body["page"] == 1
    assert body["page_size"] == 20
    assert [item["action"] for item in body["items"]] == [
        "correct-value",
        "denied",
        "download",
        "view",
        "preview",
    ]
    assert body["items"][0]["id"] == row_ids["correct"]
    assert body["items"][1]["user_role"] == "anonymous"
    assert body["items"][1]["user_id"] is None
    assert body["items"][2]["ip"] == "10.0.0.9"
    assert body["items"][2]["user_agent"] == "pytest-agent/1.0"
    assert set(body["items"][0]) == {
        "id",
        "action",
        "created_at",
        "user_id",
        "user_name",
        "user_email",
        "user_role",
        "document_id",
        "application_id",
        "filename",
        "ip",
        "user_agent",
    }

    def filtered(**params) -> dict:
        result = client.get(
            "/api/admin/document-access", params=params, headers=admin_headers
        )
        assert result.status_code == 200, result.text
        return result.json()

    assert [item["id"] for item in filtered(document_id=document_id)["items"]] == [
        row_ids["correct"],
        row_ids["view"],
        row_ids["preview"],
    ]
    assert [item["id"] for item in filtered(application_id=other_application)["items"]] == [
        row_ids["denied"],
        row_ids["download"],
    ]
    denied = filtered(action="denied")
    assert denied["total"] == 1
    assert denied["items"][0]["id"] == row_ids["denied"]
    assert filtered(action="correct-value")["items"][0]["id"] == row_ids["correct"]
    assert filtered(user="admin@test.example")["total"] == 3
    assert filtered(user="Test Admin")["total"] == 3
    assert filtered(user=str(admin["id"]))["total"] == 3
    assert filtered(user="nobody@example.com")["total"] == 0
    assert filtered(date_from="2026-01-11")["total"] == 3
    assert filtered(date_to="2026-01-10")["total"] == 2
    assert filtered(date_from="2026-01-11", date_to="2026-01-11")["total"] == 2
    combined = filtered(action="view", document_id=document_id)
    assert combined["total"] == 1
    assert combined["items"][0]["id"] == row_ids["view"]

    first_page = filtered(page=1, page_size=2)
    second_page = filtered(page=2, page_size=2)
    third_page = filtered(page=3, page_size=2)
    assert first_page["total"] == second_page["total"] == third_page["total"] == 5
    assert len(first_page["items"]) == len(second_page["items"]) == 2
    assert len(third_page["items"]) == 1
    assert [item["id"] for item in first_page["items"]] == [
        row_ids["correct"],
        row_ids["denied"],
    ]
    assert [item["id"] for item in second_page["items"]] == [
        row_ids["download"],
        row_ids["view"],
    ]
    assert [item["id"] for item in third_page["items"]] == [row_ids["preview"]]

    assert (
        client.get(
            "/api/admin/document-access",
            params={"action": "viewed"},
            headers=admin_headers,
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/admin/document-access",
            params={"date_from": "2026-01-12", "date_to": "2026-01-11"},
            headers=admin_headers,
        ).status_code
        == 422
    )
    assert (
        client.get("/api/admin/document-access", headers=student_headers).status_code
        == 403
    )
    anonymous = client.get("/api/admin/document-access")
    assert anonymous.status_code == 401
    assert anonymous.headers["www-authenticate"] == "Bearer"


def test_mark_correction_logs_correct_value_and_student_sees_neutral_label(
    client, student, admin, student_headers, admin_headers, monkeypatch
):
    from app.api.routes import admin as admin_route

    monkeypatch.setattr(admin_route, "run_validation", lambda *args, **kwargs: None)
    application_id = _create_application(client, student_headers)
    document_id = _upload(client, student_headers, application_id, name="sheet.png")

    session = TestingSession()
    try:
        mark = ExtractedMark(
            document_id=document_id,
            application_id=application_id,
            subject_raw="Mathematics",
            subject_norm="Mathematics",
            marks_obtained=88,
            max_marks=100,
            grade="A",
            confidence=90.0,
            page=1,
        )
        session.add(mark)
        session.commit()
        session.refresh(mark)
        mark_id = mark.id
    finally:
        session.close()

    url = f"/api/admin/documents/{document_id}/marks/{mark_id}"
    denied = client.patch(
        url,
        json={"marks_obtained": 85, "subject": "Mathematics"},
        headers=student_headers,
    )
    assert denied.status_code == 403

    response = client.patch(
        url,
        json={"marks_obtained": 85, "subject": "Mathematics"},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["mark"]["corrected_marks"] == 85

    rows = _rows()
    assert len(rows) == 1
    entry = rows[0]
    assert entry.action == "correct-value"
    assert entry.user_id == admin["id"]
    assert entry.user_role == "admin"
    assert entry.user_name == "Test Admin"
    assert entry.user_email == admin["email"]
    assert entry.document_id == document_id
    assert entry.application_id == application_id
    assert entry.filename == "sheet.png"
    assert entry.ip
    assert entry.user_agent

    student_response = client.get(
        f"/api/applications/{application_id}/document-access",
        headers=student_headers,
    )
    assert student_response.status_code == 200
    body = student_response.json()
    assert body["total"] == 1
    assert body["items"] == [
        {
            "action": "correct-value",
            "created_at": body["items"][0]["created_at"],
            "role_label": "Maatram reviewer",
        }
    ]
    assert admin["email"] not in student_response.text
    assert "Test Admin" not in student_response.text


def test_reset_demo_clears_document_access_log(client, student, student_headers):
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "reset_demo.py"
    spec = importlib.util.spec_from_file_location("reset_demo_for_test", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    original_session_local = module.SessionLocal
    module.SessionLocal = TestingSession
    try:
        application_id = _create_application(client, student_headers)
        assert application_id == 1
        document_id = _upload(client, student_headers, application_id)
        _add_row(
            action="preview",
            created_at=datetime(2026, 1, 10, 9, 0, tzinfo=timezone.utc),
            user=student,
            document_id=document_id,
            application_id=application_id,
        )
        _add_row(
            action="denied",
            created_at=datetime(2026, 1, 10, 9, 5, tzinfo=timezone.utc),
            user_role="anonymous",
            application_id=application_id,
        )

        session = TestingSession()
        try:
            assert session.scalar(select(func.count()).select_from(DocumentAccessLog)) == 2
        finally:
            session.close()

        assert module.main() == 0

        session = TestingSession()
        try:
            assert (
                session.scalar(select(func.count()).select_from(DocumentAccessLog)) == 0
            )
        finally:
            session.close()
    finally:
        module.SessionLocal = original_session_local
