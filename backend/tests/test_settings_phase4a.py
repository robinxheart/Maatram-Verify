from __future__ import annotations

from datetime import date

from sqlalchemy import select

from app.models import (
    AppSettings,
    Application,
    ApplicationDecision,
    AuditLog,
    SettingsVersion,
)
from app.services.settings import effective_settings


def _audit_rows(db) -> list[AuditLog]:
    db.expire_all()
    return list(
        db.scalars(
            select(AuditLog)
            .where(AuditLog.action.like("settings.%"))
            .order_by(AuditLog.id)
        ).all()
    )


def test_defaults_come_from_rules_yaml_and_initialize_version_one(
    client, admin_headers, db
):
    response = client.get("/api/admin/settings", headers=admin_headers)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["version"] == 1
    assert body["updated_by_id"] is None
    assert body["updated_by_email"] == "system"
    assert body["updated_at"]
    settings = body["settings"]
    assert settings["minimum_percentage"] == 80
    assert settings["qualifying_class"] == "Class 12"
    assert settings["ocr_confidence_threshold"] == 62
    assert settings["income_limit"] == 250000
    assert settings["appeal_window_days"] == 7
    assert settings["auto_approve_enabled"] is True
    assert settings["auto_reject_enabled"] is True
    assert settings["notifications"] == {
        "enabled": True,
        "in_app": True,
        "email": False,
        "sms": False,
        "whatsapp": False,
    }
    rules = settings["mandatory_subjects"]
    assert len(rules) == 5
    assert all(rule["official_confirmed"] is False for rule in rules)
    assert all(rule["label"] == "SAMPLE" for rule in rules)
    assert all(bool(rule["group"]) != bool(rule["course"]) for rule in rules)
    assert {
        (rule["group"], rule["course"], rule["subject"]) for rule in rules
    } == {
        ("Bio-Maths", None, "Biology"),
        ("Computer Science", None, "Computer Science"),
        ("Commerce", None, "Accountancy"),
        (None, "B.E. Computer Science", "Mathematics"),
        (None, "B.Sc. Nursing", "Biology"),
    }

    db.expire_all()
    current = db.get(AppSettings, 1)
    assert current is not None
    assert current.version == 1
    version_rows = list(
        db.scalars(select(SettingsVersion).order_by(SettingsVersion.version)).all()
    )
    assert len(version_rows) == 1
    assert version_rows[0].version == 1
    assert version_rows[0].comment == "Defaults from rules.yaml"
    assert version_rows[0].changed_by_id is None
    assert version_rows[0].changed_by_email == "system"
    assert _audit_rows(db) == []

    versions = client.get("/api/admin/settings/versions", headers=admin_headers)
    assert versions.status_code == 200
    listed = versions.json()["versions"]
    assert len(listed) == 1
    assert listed[0]["version"] == 1
    assert listed[0]["comment"] == "Defaults from rules.yaml"
    assert listed[0]["changed_by_id"] is None
    assert listed[0]["changed_by_email"] == "system"
    assert listed[0]["settings"] == settings

    # Repeated reads do not create extra versions or audits.
    again = client.get("/api/admin/settings", headers=admin_headers)
    assert again.status_code == 200
    assert again.json()["version"] == 1
    assert _audit_rows(db) == []

    version, effective = effective_settings(db)
    assert version == 1
    assert effective == settings


def test_versioning_updates_keep_immutable_history_and_audit(
    client, admin_headers, admin, db
):
    initial = client.get("/api/admin/settings", headers=admin_headers)
    assert initial.status_code == 200
    assert initial.json()["version"] == 1

    updated = client.put(
        "/api/admin/settings",
        json={
            "comment": "Raise minimum percentage and enable email",
            "minimum_percentage": 85,
            "qualifying_class": "Class 12",
            "notifications": {"email": True},
        },
        headers=admin_headers,
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["version"] == 2
    assert body["settings"]["minimum_percentage"] == 85
    assert body["settings"]["notifications"] == {
        "enabled": True,
        "in_app": True,
        "email": True,
        "sms": False,
        "whatsapp": False,
    }
    assert body["updated_by_id"] == admin["id"]
    assert body["updated_by_email"] == admin["email"]

    audits = _audit_rows(db)
    assert len(audits) == 1
    audit = audits[0]
    assert audit.action == "settings.updated"
    assert audit.entity_type == "settings"
    assert audit.entity_id == 2
    assert audit.actor_id == admin["id"]
    assert audit.actor_email == admin["email"]
    assert audit.detail["version"] == 2
    assert audit.detail["previous_version"] == 1
    assert audit.detail["comment"] == "Raise minimum percentage and enable email"
    assert audit.detail["changed_fields"] == ["minimum_percentage", "notifications"]

    # Nested settings and uppercase aliases are accepted.
    nested = client.put(
        "/api/admin/settings",
        json={
            "comment": "Disable auto approve and raise income limit",
            "settings": {
                "AUTO_APPROVE_ENABLED": False,
                "income_limit": 300000,
            },
        },
        headers=admin_headers,
    )
    assert nested.status_code == 200, nested.text
    nested_body = nested.json()
    assert nested_body["version"] == 3
    assert nested_body["settings"]["auto_approve_enabled"] is False
    assert nested_body["settings"]["auto_reject_enabled"] is True
    assert nested_body["settings"]["minimum_percentage"] == 85
    assert nested_body["settings"]["income_limit"] == 300000

    # PATCH works as an alias for partial updates, including rule replacement.
    new_rules = [
        {
            "group": "Bio-Maths",
            "subject": "Botany",
            "official_confirmed": False,
            "label": "SAMPLE",
        },
        {
            "course": "B.E. Computer Science",
            "subject": "Physics",
            "official_confirmed": True,
            "label": "SAMPLE",
        },
    ]
    patched = client.patch(
        "/api/admin/settings",
        json={
            "comment": "Replace mandatory rules and extend appeal window",
            "appeal_window_days": 10,
            "mandatory_subjects": new_rules,
            "notifications": {"sms": True},
        },
        headers=admin_headers,
    )
    assert patched.status_code == 200, patched.text
    patched_body = patched.json()
    assert patched_body["version"] == 4
    assert patched_body["settings"]["appeal_window_days"] == 10
    assert patched_body["settings"]["notifications"]["sms"] is True
    assert patched_body["settings"]["notifications"]["email"] is True
    assert patched_body["settings"]["mandatory_subjects"] == [
        {
            "group": "Bio-Maths",
            "course": None,
            "subject": "Botany",
            "official_confirmed": False,
            "label": "SAMPLE",
        },
        {
            "group": None,
            "course": "B.E. Computer Science",
            "subject": "Physics",
            "official_confirmed": True,
            "label": "SAMPLE",
        },
    ]

    current = client.get("/api/admin/settings", headers=admin_headers)
    assert current.status_code == 200
    assert current.json()["version"] == 4
    assert current.json()["settings"] == patched_body["settings"]

    versions_response = client.get(
        "/api/admin/settings/versions", headers=admin_headers
    )
    assert versions_response.status_code == 200
    versions = versions_response.json()["versions"]
    assert [version["version"] for version in versions] == [4, 3, 2, 1]
    assert versions[0]["comment"] == "Replace mandatory rules and extend appeal window"
    assert versions[0]["changed_by_id"] == admin["id"]
    assert versions[0]["changed_by_email"] == admin["email"]
    assert versions[0]["settings"] == patched_body["settings"]
    assert versions[1]["comment"] == "Disable auto approve and raise income limit"
    assert versions[2]["comment"] == "Raise minimum percentage and enable email"
    assert versions[2]["settings"]["minimum_percentage"] == 85
    assert versions[3]["comment"] == "Defaults from rules.yaml"
    assert versions[3]["changed_by_id"] is None
    assert versions[3]["settings"]["minimum_percentage"] == 80
    assert versions[3]["settings"]["notifications"]["email"] is False
    assert len(versions[3]["settings"]["mandatory_subjects"]) == 5

    audits = _audit_rows(db)
    assert [audit.action for audit in audits] == [
        "settings.updated",
        "settings.updated",
        "settings.updated",
    ]
    assert [audit.entity_id for audit in audits] == [2, 3, 4]
    assert [audit.detail["version"] for audit in audits] == [2, 3, 4]
    assert [audit.detail["previous_version"] for audit in audits] == [1, 2, 3]
    assert audits[2].detail["comment"] == (
        "Replace mandatory rules and extend appeal window"
    )
    assert audits[2].detail["changed_fields"] == [
        "appeal_window_days",
        "mandatory_subjects",
        "notifications",
    ]
    assert all(audit.actor_id == admin["id"] for audit in audits)


def test_comment_is_required_and_no_op_or_invalid_updates_are_rejected(
    client, admin_headers, db
):
    baseline = client.get("/api/admin/settings", headers=admin_headers)
    assert baseline.status_code == 200

    missing = client.put(
        "/api/admin/settings",
        json={"minimum_percentage": 85},
        headers=admin_headers,
    )
    assert missing.status_code == 422

    blank = client.put(
        "/api/admin/settings",
        json={"comment": "   ", "minimum_percentage": 85},
        headers=admin_headers,
    )
    assert blank.status_code == 422

    empty = client.put(
        "/api/admin/settings", json={"comment": ""}, headers=admin_headers
    )
    assert empty.status_code == 422

    no_fields = client.put(
        "/api/admin/settings",
        json={"comment": "Nothing supplied"},
        headers=admin_headers,
    )
    assert no_fields.status_code == 400

    same_value = client.put(
        "/api/admin/settings",
        json={"comment": "No actual change", "minimum_percentage": 80},
        headers=admin_headers,
    )
    assert same_value.status_code == 400

    out_of_range = client.put(
        "/api/admin/settings",
        json={"comment": "Too high", "minimum_percentage": 150},
        headers=admin_headers,
    )
    assert out_of_range.status_code == 422

    zero_days = client.put(
        "/api/admin/settings",
        json={"comment": "Zero days", "appeal_window_days": 0},
        headers=admin_headers,
    )
    assert zero_days.status_code == 422

    both_scopes = client.put(
        "/api/admin/settings",
        json={
            "comment": "Bad rule",
            "mandatory_subjects": [
                {
                    "group": "Bio-Maths",
                    "course": "B.Sc. Nursing",
                    "subject": "Biology",
                }
            ],
        },
        headers=admin_headers,
    )
    assert both_scopes.status_code == 422

    no_scope = client.put(
        "/api/admin/settings",
        json={
            "comment": "Bad rule",
            "mandatory_subjects": [{"subject": "Biology"}],
        },
        headers=admin_headers,
    )
    assert no_scope.status_code == 422

    null_notification = client.put(
        "/api/admin/settings",
        json={
            "comment": "Null notification flag",
            "notifications": {"email": None},
        },
        headers=admin_headers,
    )
    assert null_notification.status_code == 422

    db.expire_all()
    assert _audit_rows(db) == []
    versions = list(db.scalars(select(SettingsVersion)).all())
    assert [version.version for version in versions] == [1]
    assert db.get(AppSettings, 1).version == 1

    trimmed = client.put(
        "/api/admin/settings",
        json={"comment": "  Trimmed comment  ", "income_limit": 260000},
        headers=admin_headers,
    )
    assert trimmed.status_code == 200, trimmed.text
    assert trimmed.json()["version"] == 2
    listed = client.get("/api/admin/settings/versions", headers=admin_headers).json()
    assert listed["versions"][0]["comment"] == "Trimmed comment"


def test_access_matrix_and_denied_attempts_are_audited(
    client, student_headers, admin_headers, student, db
):
    # Anonymous callers remain 401 and are not audited as student denials.
    for method, path, payload in (
        ("get", "/api/admin/settings", None),
        ("put", "/api/admin/settings", {"comment": "x", "income_limit": 1}),
        ("get", "/api/admin/settings/versions", None),
    ):
        if payload is None:
            response = getattr(client, method)(path)
        else:
            response = getattr(client, method)(path, json=payload)
        assert response.status_code == 401
    assert _audit_rows(db) == []

    # Authenticated students are denied on every settings endpoint.
    denied_requests = [
        client.get("/api/admin/settings", headers=student_headers),
        client.put(
            "/api/admin/settings",
            json={"comment": "Student attempt", "income_limit": 1},
            headers=student_headers,
        ),
        client.patch(
            "/api/admin/settings",
            json={"comment": "Student attempt", "income_limit": 1},
            headers=student_headers,
        ),
        client.get("/api/admin/settings/versions", headers=student_headers),
    ]
    for response in denied_requests:
        assert response.status_code == 403
        assert response.json()["detail"] == "Admin access required."

    db.expire_all()
    assert db.get(AppSettings, 1) is None
    audits = _audit_rows(db)
    assert len(audits) == 4
    expected_requests = [
        ("GET", "/api/admin/settings"),
        ("PUT", "/api/admin/settings"),
        ("PATCH", "/api/admin/settings"),
        ("GET", "/api/admin/settings/versions"),
    ]
    for audit, (method, path) in zip(audits, expected_requests):
        assert audit.action == "settings.access_denied"
        assert audit.entity_type == "settings"
        assert audit.entity_id is None
        assert audit.application_id is None
        assert audit.actor_id == student["id"]
        assert audit.actor_email == student["email"]
        assert audit.detail == {
            "method": method,
            "path": path,
            "role": "student",
        }

    # Admins can read, update and list versions.
    read = client.get("/api/admin/settings", headers=admin_headers)
    assert read.status_code == 200
    update = client.put(
        "/api/admin/settings",
        json={"comment": "Admin access verified", "income_limit": 275000},
        headers=admin_headers,
    )
    assert update.status_code == 200, update.text
    assert update.json()["version"] == 2
    listed = client.get("/api/admin/settings/versions", headers=admin_headers)
    assert listed.status_code == 200
    assert [item["version"] for item in listed.json()["versions"]] == [2, 1]
    actions = [audit.action for audit in _audit_rows(db)]
    assert actions.count("settings.access_denied") == 4
    assert actions.count("settings.updated") == 1


def test_application_decision_round_trip(db, student):
    application = Application(
        reference="MH26-DEC001",
        student_id=student["id"],
        applicant_name="Test Student",
        date_of_birth=date(2008, 1, 1),
        father_name="Test Father",
        mother_name="Test Mother",
        phone="9876543210",
        address="1 Test Street, Chennai",
    )
    db.add(application)
    db.commit()
    db.refresh(application)

    trace = [
        {"rule": "minimum_percentage", "passed": True, "actual": 84.5, "required": 80},
        {"rule": "mandatory_subjects", "passed": True},
    ]
    decision = ApplicationDecision(
        application_id=application.id,
        run_id=None,
        outcome="APPROVED",
        rule_trace=trace,
        reasons_en=["All eligibility rules passed."],
        reasons_ta=["அனைத்து தகுதி விதிகளும் நிறைவடைந்தன."],
        settings_version=2,
        decided_by="system",
        comment="Auto-approved under settings version 2",
    )
    db.add(decision)
    db.commit()
    db.refresh(decision)

    stored = db.get(ApplicationDecision, decision.id)
    assert stored is not None
    assert stored.application_id == application.id
    assert stored.run_id is None
    assert stored.outcome == "APPROVED"
    assert stored.rule_trace == trace
    assert stored.reasons_en == ["All eligibility rules passed."]
    assert stored.reasons_ta == ["அனைத்து தகுதி விதிகளும் நிறைவடைந்தன."]
    assert stored.settings_version == 2
    assert stored.decided_by == "system"
    assert stored.comment == "Auto-approved under settings version 2"
    assert stored.created_at is not None
