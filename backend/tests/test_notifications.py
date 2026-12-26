from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import delete, select

from app.core.config import Settings
from app.models.application import Application
from app.models.enums import (
    ADMIN_NOTIFICATION_EVENTS,
    STUDENT_NOTIFICATION_EVENTS,
    CanonicalStatus,
    NotificationEvent,
    NotificationOutboxStatus,
    ReviewStatus,
    Role,
    RunStatus,
)
from app.models.notification import (
    Notification,
    NotificationOutbox,
    UserNotificationPreferences,
)
from app.models.review import ReviewItem
from app.models.user import User
from app.models.validation import ValidationRun
from app.services import validation as validation_service
from app.services.comparison import Check
from app.services.notification_catalogue import (
    CATALOGUE,
    TAMIL_REVIEW_STATUS,
    render_event,
)
from app.services.notification_providers import (
    ConsoleProvider,
    InAppProvider,
    OutboundMessage,
    SMTPEmailProvider,
    TwilioProvider,
    get_provider,
)
from app.services.notifications import (
    appeal_deadline_days,
    notify,
    notify_status_change,
    short_message_limit,
)
from app.services.status import change_status
from tests.payloads import application_payload

PAYLOAD = application_payload()
ALL_EVENTS = sorted(
    list(STUDENT_NOTIFICATION_EVENTS) + list(ADMIN_NOTIFICATION_EVENTS),
    key=lambda item: item.value,
)


def _create_application(client, headers) -> dict:
    response = client.post("/api/applications", json=PAYLOAD, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _purge_notifications(db) -> None:
    db.execute(delete(NotificationOutbox))
    db.execute(delete(Notification))
    db.commit()
    db.expire_all()


def _opt_in_all_channels(client, headers) -> None:
    response = client.put(
        "/api/notifications/preferences",
        json={
            "email_enabled": True,
            "sms_enabled": True,
            "whatsapp_enabled": True,
            "email": "student@test.example",
            "phone": "+91 98765 43210",
            "whatsapp": "+91 90000 11111",
            "confirm_contacts": True,
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text


def test_submission_wires_student_and_admin_notifications(
    client, student_headers, admin_headers, db
):
    created = _create_application(client, student_headers)

    student_list = client.get("/api/notifications", headers=student_headers).json()
    assert student_list["total"] == 1
    assert student_list["unread"] == 1
    item = student_list["items"][0]
    assert item["event_type"] == "submitted"
    assert item["application_id"] == created["id"]
    assert item["title_en"] and item["title_ta"]
    assert item["message_en"] and item["message_ta"]
    assert created["reference"] in item["message_en"]

    admin_list = client.get("/api/notifications", headers=admin_headers).json()
    assert admin_list["total"] == 1
    assert admin_list["items"][0]["event_type"] == "new_application"
    assert admin_list["items"][0]["application_id"] == created["id"]

    outbox = db.scalars(select(NotificationOutbox)).all()
    assert len(outbox) == 2
    assert {row.channel for row in outbox} == {"in_app"}
    assert all(row.status == "sent" for row in outbox)
    assert all(row.notification_id is not None for row in outbox)
    rows = db.scalars(select(Notification)).all()
    recipients = {row.recipient_user_id for row in rows}
    assert len(recipients) == 2


@pytest.mark.parametrize("event", ALL_EVENTS, ids=lambda item: item.value)
def test_each_event_creates_the_right_notification_and_outbox_row(
    client, student_headers, admin, student, db, event
):
    created = _create_application(client, student_headers)
    _purge_notifications(db)
    application = db.get(Application, created["id"])
    assert application is not None

    rows = notify(
        event,
        application,
        db=db,
        public_reason="Your application needs attention",
        appeal_deadline="2027-01-15",
    )
    db.commit()

    assert len(rows) == 1
    notification = db.scalar(select(Notification))
    assert notification is not None
    assert notification.event_type == event.value
    assert notification.application_id == created["id"]
    assert notification.title_en and notification.title_ta
    assert notification.message_en and notification.message_ta
    if event in STUDENT_NOTIFICATION_EVENTS:
        assert notification.recipient_user_id == student["id"]
        assert notification.recipient_role == Role.student.value
    else:
        assert notification.recipient_user_id == admin["id"]
        assert notification.recipient_role == Role.admin.value

    outbox = db.scalars(
        select(NotificationOutbox).where(
            NotificationOutbox.notification_id == notification.id
        )
    ).all()
    assert len(outbox) == 1
    assert outbox[0].channel == "in_app"
    assert outbox[0].status == "sent"
    assert outbox[0].attempts == 1
    assert outbox[0].sent_at is not None
    assert outbox[0].payload["event"] == event.value

    if event == NotificationEvent.rejected:
        assert "Your application needs attention" in notification.message_en
        assert "2027-01-15" in notification.message_en
        assert notification.message_ta


def test_console_provider_records_skipped_outbox_rows(
    client, student_headers, student, db
):
    direct = ConsoleProvider("email").send(
        OutboundMessage(
            channel="email",
            recipient="student@test.example",
            payload={"subject": "Test", "body": "No real message"},
        )
    )
    assert direct.status == NotificationOutboxStatus.skipped.value

    created = _create_application(client, student_headers)
    _opt_in_all_channels(client, student_headers)
    _purge_notifications(db)
    application = db.get(Application, created["id"])

    notify(NotificationEvent.verification_progress, application, db=db)
    db.commit()

    outbox = db.scalars(
        select(NotificationOutbox).order_by(NotificationOutbox.id)
    ).all()
    by_channel = {row.channel: row for row in outbox}
    assert set(by_channel) == {"in_app", "email", "sms", "whatsapp"}
    assert by_channel["in_app"].status == "sent"
    assert by_channel["in_app"].attempts == 1
    for channel, recipient in (
        ("email", "student@test.example"),
        ("sms", "+91 98765 43210"),
        ("whatsapp", "+91 90000 11111"),
    ):
        row = by_channel[channel]
        assert row.status == "skipped"
        assert row.attempts == 0
        assert row.sent_at is None
        assert row.recipient == recipient
        assert "Console provider" in (row.error or "")
        assert row.payload["body"]
    assert by_channel["email"].payload["body"] == by_channel["in_app"].payload["body_en"]

    # Turning external channels off stops external outbox rows immediately.
    response = client.put(
        "/api/notifications/preferences",
        json={
            "email_enabled": False,
            "sms_enabled": False,
            "whatsapp_enabled": False,
        },
        headers=student_headers,
    )
    assert response.status_code == 200
    _purge_notifications(db)
    notify(NotificationEvent.approved, application, db=db)
    db.commit()
    channels = set(db.scalars(select(NotificationOutbox.channel)).all())
    assert channels == {"in_app"}


class _FakeSMTP:
    instances: list["_FakeSMTP"] = []

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.started_tls = False
        self.logged_in = None
        self.sent = []
        _FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self):
        self.started_tls = True

    def login(self, username, password):
        self.logged_in = (username, password)

    def send_message(self, message):
        self.sent.append(message)


def test_smtp_adapter_works_with_mocked_server(monkeypatch):
    _FakeSMTP.instances.clear()
    provider = SMTPEmailProvider(
        host="smtp.test.example",
        port=2525,
        from_email="no-reply@test.example",
        username="mailer",
        password="test-only-password",
        use_tls=True,
        timeout=5,
        smtp_factory=_FakeSMTP,
    )
    result = provider.send(
        OutboundMessage(
            channel="email",
            recipient="student@test.example",
            payload={
                "subject": "Maatram Verify update",
                "body": "Your application was submitted.",
            },
        )
    )
    assert result.status == "sent"
    assert len(_FakeSMTP.instances) == 1
    server = _FakeSMTP.instances[0]
    assert server.host == "smtp.test.example"
    assert server.port == 2525
    assert server.timeout == 5
    assert server.started_tls is True
    assert server.logged_in == ("mailer", "test-only-password")
    assert len(server.sent) == 1
    message = server.sent[0]
    assert message["From"] == "no-reply@test.example"
    assert message["To"] == "student@test.example"
    assert message["Subject"] == "Maatram Verify update"
    assert "Your application was submitted." in message.get_content()

    class FailingSMTP:
        def __init__(self, *args, **kwargs):
            raise OSError("connection refused")

    failing = SMTPEmailProvider(
        host="smtp.test.example",
        port=587,
        from_email="no-reply@test.example",
        password="test-only-password",
        smtp_factory=FailingSMTP,
    ).send(
        OutboundMessage(
            channel="email",
            recipient="student@test.example",
            payload={"subject": "x", "body": "y"},
        )
    )
    assert failing.status == "failed"
    assert "test-only-password" not in (failing.error or "")


def test_provider_selection_defaults_to_console_until_configured():
    settings = Settings(
        _env_file=None,
        app_env="development",
        notification_provider="smtp_twilio",
        smtp_host="smtp.test.example",
        smtp_from_email="no-reply@test.example",
    )
    assert isinstance(get_provider("in_app", settings), InAppProvider)
    assert isinstance(get_provider("email", settings), ConsoleProvider)
    assert isinstance(get_provider("sms", settings), ConsoleProvider)

    production = settings.model_copy(update={"app_env": "production"})
    assert isinstance(get_provider("email", production), SMTPEmailProvider)
    # Twilio channels stay disabled without credentials.
    assert isinstance(get_provider("sms", production), ConsoleProvider)
    assert isinstance(get_provider("whatsapp", production), ConsoleProvider)

    twilio_ready = production.model_copy(
        update={
            "twilio_account_sid": "AC-test",
            "twilio_auth_token": "token-test",
            "twilio_sms_from": "+15005550006",
            "twilio_whatsapp_from": "+15005550006",
        }
    )
    assert isinstance(get_provider("sms", twilio_ready), TwilioProvider)
    assert isinstance(get_provider("whatsapp", twilio_ready), TwilioProvider)


def test_twilio_adapter_uses_mocked_http_transport():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = request.content.decode()
        return httpx.Response(201, json={"sid": "SM123"})

    provider = TwilioProvider(
        channel="whatsapp",
        account_sid="AC-test",
        auth_token="token-test",
        from_number="+15005550006",
        timeout=5,
        transport=httpx.MockTransport(handler),
    )
    result = provider.send(
        OutboundMessage(
            channel="whatsapp",
            recipient="+91 90000 11111",
            payload={"body": "Maatram Verify: Your application was submitted."},
        )
    )
    assert result.status == "sent"
    assert "AC-test/Messages.json" in captured["url"]
    assert captured["auth"].startswith("Basic ")
    assert "whatsapp%3A%2B15005550006" in captured["body"]
    assert "Maatram+Verify" in captured["body"]


def test_student_notification_isolation_and_read_endpoints(
    client, student_headers, other_headers, admin_headers, db
):
    first = _create_application(client, student_headers)
    second = _create_application(client, other_headers)

    first_list = client.get("/api/notifications", headers=student_headers).json()
    second_list = client.get("/api/notifications", headers=other_headers).json()
    assert first_list["total"] == 1
    assert second_list["total"] == 1
    first_item = first_list["items"][0]
    second_item = second_list["items"][0]
    assert first_item["application_id"] == first["id"]
    assert second_item["application_id"] == second["id"]
    assert first_item["event_type"] == "submitted"

    # One student cannot see or mark another student's notification.
    assert client.post(
        f"/api/notifications/{first_item['id']}/read", headers=other_headers
    ).status_code == 404
    assert client.get(
        "/api/notifications/unread-count", headers=student_headers
    ).json()["unread"] == 1

    # Admin notifications only go to admins and are invisible to students.
    admin_list = client.get("/api/notifications", headers=admin_headers).json()
    assert {item["event_type"] for item in admin_list["items"]} == {
        "new_application"
    }
    assert client.post(
        f"/api/notifications/{admin_list['items'][0]['id']}/read",
        headers=student_headers,
    ).status_code == 404

    # Mark one read.
    marked = client.post(
        f"/api/notifications/{first_item['id']}/read", headers=student_headers
    )
    assert marked.status_code == 200
    assert marked.json()["is_read"] is True
    assert client.get(
        "/api/notifications/unread-count", headers=student_headers
    ).json()["unread"] == 0

    # Mark all read only touches the caller's rows.
    client.post(
        f"/api/notifications/{second_item['id']}/read", headers=other_headers
    )
    _create_application(client, student_headers)
    assert client.get(
        "/api/notifications/unread-count", headers=student_headers
    ).json()["unread"] == 1
    assert client.get(
        "/api/notifications/unread-count", headers=other_headers
    ).json()["unread"] == 0
    all_read = client.post("/api/notifications/read-all", headers=other_headers)
    assert all_read.status_code == 200
    assert all_read.json()["updated"] == 0
    assert client.get(
        "/api/notifications/unread-count", headers=student_headers
    ).json()["unread"] == 1
    student_all = client.post(
        "/api/notifications/read-all", headers=student_headers
    )
    assert student_all.status_code == 200
    assert student_all.json()["updated"] == 1
    assert student_all.json()["unread"] == 0
    unread_only = client.get(
        "/api/notifications?unread_only=true", headers=student_headers
    ).json()
    assert unread_only["items"] == []


def test_notification_preferences_require_confirmed_opt_in(
    client, student_headers, student, db
):
    default = client.get(
        "/api/notifications/preferences", headers=student_headers
    ).json()
    assert default == {
        "email_enabled": False,
        "sms_enabled": False,
        "whatsapp_enabled": False,
        "email": student["email"],
        "phone": None,
        "whatsapp": None,
        "contacts_confirmed": False,
        "contacts_confirmed_at": None,
    }

    unconfirmed = client.put(
        "/api/notifications/preferences",
        json={"email_enabled": True},
        headers=student_headers,
    )
    assert unconfirmed.status_code == 422
    assert client.get(
        "/api/notifications/preferences", headers=student_headers
    ).json()["email_enabled"] is False
    assert db.scalar(select(UserNotificationPreferences)) is None

    invalid_phone = client.put(
        "/api/notifications/preferences",
        json={"phone": "12ab", "confirm_contacts": True},
        headers=student_headers,
    )
    assert invalid_phone.status_code == 422

    opted_in = client.put(
        "/api/notifications/preferences",
        json={
            "email_enabled": True,
            "sms_enabled": True,
            "whatsapp_enabled": True,
            "email": student["email"],
            "phone": "+91 98765 43210",
            "whatsapp": "+91 90000 11111",
            "confirm_contacts": True,
        },
        headers=student_headers,
    )
    assert opted_in.status_code == 200, opted_in.text
    body = opted_in.json()
    assert body["email_enabled"] is True
    assert body["sms_enabled"] is True
    assert body["whatsapp_enabled"] is True
    assert body["contacts_confirmed"] is True
    assert body["contacts_confirmed_at"] is not None
    assert body["phone"] == "+91 98765 43210"
    assert body["whatsapp"] == "+91 90000 11111"

    stored = db.scalar(
        select(UserNotificationPreferences).where(
            UserNotificationPreferences.user_id == student["id"]
        )
    )
    assert stored is not None
    assert stored.email == student["email"]
    assert stored.phone == "+91 98765 43210"

    # Turning everything off allows updating a contact, but clears confirmation.
    changed = client.put(
        "/api/notifications/preferences",
        json={
            "email_enabled": False,
            "sms_enabled": False,
            "whatsapp_enabled": False,
            "phone": "+91 90000 22222",
        },
        headers=student_headers,
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["phone"] == "+91 90000 22222"
    assert changed.json()["contacts_confirmed"] is False

    # Re-enabling SMS needs a fresh confirmation.
    assert client.put(
        "/api/notifications/preferences",
        json={"sms_enabled": True},
        headers=student_headers,
    ).status_code == 422
    reconfirmed = client.put(
        "/api/notifications/preferences",
        json={"sms_enabled": True, "confirm_contacts": True},
        headers=student_headers,
    )
    assert reconfirmed.status_code == 200, reconfirmed.text
    assert reconfirmed.json()["sms_enabled"] is True
    assert reconfirmed.json()["contacts_confirmed"] is True


def test_short_messages_avoid_sensitive_content_and_aadhaar_is_always_masked(
    client, student_headers, db
):
    created = _create_application(client, student_headers)
    _opt_in_all_channels(client, student_headers)
    _purge_notifications(db)
    application = db.get(Application, created["id"])
    assertion = "Mathematics marks 94/100, document marksheet_12.pdf, Aadhaar 1234 5678 9012"

    notify(
        NotificationEvent.rejected,
        application,
        db=db,
        public_reason=assertion,
        appeal_deadline="2027-01-15",
    )
    db.commit()

    notification = db.scalar(select(Notification))
    assert notification is not None
    for text in (
        notification.title_en,
        notification.title_ta,
        notification.message_en,
        notification.message_ta,
    ):
        assert "1234 5678 9012" not in text
        assert "123456789012" not in text
    assert "XXXX XXXX 9012" in notification.message_en
    assert "XXXX XXXX 9012" in notification.message_ta
    assert "was rejected" in notification.message_en
    assert "2027-01-15" in notification.message_en

    outbox = db.scalars(select(NotificationOutbox)).all()
    assert len(outbox) == 4
    limit = short_message_limit()
    for row in outbox:
        serialized = str(row.payload)
        assert "1234 5678 9012" not in serialized
        assert "123456789012" not in serialized
        if row.channel in ("sms", "whatsapp"):
            for body in (row.payload["body"], row.payload["body_ta"]):
                assert len(body) <= limit
                for forbidden in (
                    "94",
                    "Mathematics",
                    "marksheet",
                    "1234",
                    "5678",
                    "9012",
                    "XXXX",
                ):
                    assert forbidden not in body

    api_item = client.get("/api/notifications", headers=student_headers).json()[
        "items"
    ][0]
    assert "1234 5678 9012" not in str(api_item)
    assert "XXXX XXXX 9012" in api_item["message_en"]


def test_catalogue_has_english_tamil_and_short_messages_within_limit():
    assert TAMIL_REVIEW_STATUS == "needs-native-speaker-review"
    assert set(CATALOGUE) == set(ALL_EVENTS)
    limit = short_message_limit()
    for event, template in CATALOGUE.items():
        assert template.title_en and template.title_ta
        assert template.body_en and template.body_ta
        assert template.short_en and template.short_ta
        rendered = render_event(
            event,
            reference="MH26-TEST",
            public_reason="Your application was rejected",
            appeal_deadline="2027-01-15",
        )
        assert len(rendered.short_en) <= limit, event
        assert len(rendered.short_ta) <= limit, event
        for text in (
            rendered.title_en,
            rendered.title_ta,
            rendered.message_en,
            rendered.message_ta,
            rendered.short_en,
            rendered.short_ta,
        ):
            assert "{" not in text
            assert "}" not in text


def _open_review_for_application(db, application_id: int) -> ReviewItem:
    run = ValidationRun(
        application_id=application_id,
        status=RunStatus.completed.value,
        overall="fail",
        summary={"verdict": "One mark mismatch."},
        finished_at=datetime.now(timezone.utc),
    )
    db.add(run)
    db.flush()
    application = db.get(Application, application_id)
    change_status(
        application,
        CanonicalStatus.processing,
        None,
        "Verification checks are running.",
    )
    change_status(
        application,
        CanonicalStatus.pending_admin_review,
        None,
        "Checks need a review by a Maatram reviewer.",
    )
    item = ReviewItem(
        application_id=application_id,
        run_id=run.id,
        status=ReviewStatus.open.value,
        priority=20,
        reasons=["Entered 92 but the sheet reads 90."],
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def test_review_rejection_notifies_student_with_safe_reason_and_deadline(
    client, student_headers, admin_headers, db
):
    created = _create_application(client, student_headers)
    item = _open_review_for_application(db, created["id"])
    _purge_notifications(db)
    secret_comment = "INTERNAL: Aadhaar 1234 5678 9012 and mark mismatch 94 vs 90"

    response = client.post(
        f"/api/admin/reviews/{item.id}/reject",
        json={"comment": secret_comment},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text

    body = client.get("/api/notifications", headers=student_headers).json()
    assert body["total"] == 1
    notification = body["items"][0]
    assert notification["event_type"] == "rejected"
    expected_deadline = (
        datetime.now(timezone.utc).date() + timedelta(days=appeal_deadline_days())
    ).isoformat()
    assert expected_deadline in notification["message_en"]
    assert "You may appeal by" in notification["message_en"]
    assert "Your application was rejected" in notification["message_en"]
    combined = " ".join(
        (
            notification["title_en"],
            notification["title_ta"],
            notification["message_en"],
            notification["message_ta"],
        )
    )
    assert secret_comment not in combined
    assert "INTERNAL" not in combined
    assert "Application rejected after review." not in combined
    assert "1234 5678 9012" not in combined
    assert "Entered 92" not in combined

    outbox = db.scalars(select(NotificationOutbox)).all()
    assert len(outbox) == 1
    assert outbox[0].channel == "in_app"
    assert "INTERNAL" not in str(outbox[0].payload)


def test_review_approval_notifies_student_and_hides_admin_comment(
    client, student_headers, admin_headers, db
):
    created = _create_application(client, student_headers)
    item = _open_review_for_application(db, created["id"])
    _purge_notifications(db)
    response = client.post(
        f"/api/admin/reviews/{item.id}/approve",
        json={"comment": "Private reviewer note that students must not see."},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text

    body = client.get("/api/notifications", headers=student_headers).json()
    assert body["total"] == 1
    notification = body["items"][0]
    assert notification["event_type"] == "approved"
    assert "approved" in notification["message_en"].lower()
    assert "Private reviewer note" not in str(notification)


def test_validation_finished_wires_progress_and_pending_review(
    client, student_headers, admin_headers, db
):
    first = _create_application(client, student_headers)
    _purge_notifications(db)
    application = db.get(Application, first["id"])
    run = ValidationRun(
        application_id=application.id,
        status=RunStatus.running.value,
        overall=None,
        summary={},
    )
    db.add(run)
    db.flush()
    change_status(
        application,
        CanonicalStatus.processing,
        None,
        "Verification checks are running.",
    )
    validation_service._sync_review(db, application, run, [], [])
    db.commit()

    assert application.status == CanonicalStatus.pending_admin_review.value
    student_events = {
        row.event_type
        for row in db.scalars(
            select(Notification).where(
                Notification.recipient_user_id == application.student_id
            )
        )
    }
    assert "verification_progress" in student_events
    assert (
        db.scalar(
            select(Notification).where(
                Notification.event_type == NotificationEvent.pending_review.value
            )
        )
        is not None
    )

    second = _create_application(client, student_headers)
    _purge_notifications(db)
    application = db.get(Application, second["id"])
    run = ValidationRun(
        application_id=application.id,
        status=RunStatus.running.value,
        overall=None,
        summary={},
    )
    db.add(run)
    db.flush()
    change_status(
        application,
        CanonicalStatus.processing,
        None,
        "Verification checks are running.",
    )
    checks = [
        Check(
            category="mark",
            field="Mathematics",
            result="mismatch",
            severity="critical",
        )
    ]
    validation_service._sync_review(db, application, run, checks, ["Mismatch."])
    db.commit()

    assert application.status == CanonicalStatus.correction_required.value
    all_notifications = db.scalars(select(Notification)).all()
    by_recipient: dict[int, set[str]] = {}
    for row in all_notifications:
        by_recipient.setdefault(row.recipient_user_id, set()).add(row.event_type)
    assert "pending_review" not in by_recipient.get(
        db.scalar(select(User.id).where(User.role == Role.admin.value)), set()
    )
    assert "correction_requested" in by_recipient[application.student_id]
    assert "document_mismatch" not in by_recipient[application.student_id]
    assert application.review_item is None
    assert len(db.scalars(select(NotificationOutbox)).all()) == len(
        all_notifications
    )


def test_status_change_helper_maps_correction_and_ignores_appeal_and_internal_reason(
    client, student_headers, db
):
    created = _create_application(client, student_headers)
    _purge_notifications(db)
    application = db.get(Application, created["id"])
    entry = change_status(
        application,
        CanonicalStatus.processing,
        None,
        "Internal processing note 1234 5678 9012.",
    )
    entries = notify_status_change(db, application, history=entry)
    db.commit()
    assert len(entries) == 1
    assert entries[0].event_type == "verification_progress"
    assert "Internal processing note" not in entries[0].message_en

    processing = change_status(
        application,
        CanonicalStatus.correction_required,
        None,
        "Internal reason that should never reach the student.",
    )
    correction = notify_status_change(
        db,
        application,
        history=processing,
        public_reason="Please correct the highlighted detail. 1234 5678 9012",
    )
    db.commit()
    assert len(correction) == 1
    assert correction[0].event_type == "correction_requested"
    assert "Internal reason" not in correction[0].message_en
    assert "1234 5678 9012" not in correction[0].message_en

    application.status = CanonicalStatus.rejected.value
    rejected = change_status(
        application,
        CanonicalStatus.appeal_pending,
        None,
        "Appeal filed.",
        force=True,
    )
    assert notify_status_change(db, application, history=rejected) == []
    assert (
        db.scalar(
            select(Notification).where(
                Notification.event_type.in_(
                    [NotificationEvent.appeal_received.value, NotificationEvent.new_appeal.value]
                )
            )
        )
        is None
    )
