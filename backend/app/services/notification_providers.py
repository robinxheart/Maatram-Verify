"""Notification provider interface and adapters.

In-app delivery is always on. External channels (email, SMS and WhatsApp) are
deliberately conservative: the default and non-production provider is
:class:`ConsoleProvider`, which performs no network I/O and reports ``skipped``
so the dispatcher records an outbox row without sending anything. Live
adapters require ``APP_ENV=production``, ``NOTIFICATION_PROVIDER=smtp_twilio``
and credentials supplied through environment variables only.
"""

from __future__ import annotations

import smtplib
from abc import ABC, abstractmethod
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any, Mapping

import httpx

from app.core.config import Settings, get_settings
from app.models.enums import NotificationChannel, NotificationOutboxStatus
from app.validators.aadhaar import redact_text

EXTERNAL_CHANNELS: tuple[str, ...] = (
    NotificationChannel.email.value,
    NotificationChannel.sms.value,
    NotificationChannel.whatsapp.value,
)


@dataclass(frozen=True)
class OutboundMessage:
    channel: str
    recipient: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class DeliveryResult:
    status: str
    error: str | None = None


class NotificationProvider(ABC):
    """Small swappable interface implemented by every delivery adapter."""

    channel: str

    @abstractmethod
    def send(self, message: OutboundMessage) -> DeliveryResult:
        """Attempt delivery and return sent, failed or skipped."""


class InAppProvider(NotificationProvider):
    channel = NotificationChannel.in_app.value

    def send(self, message: OutboundMessage) -> DeliveryResult:
        return DeliveryResult(status=NotificationOutboxStatus.sent.value)


class ConsoleProvider(NotificationProvider):
    """Safe stand-in adapter: never sends, only records a skipped outbox row."""

    def __init__(self, channel: str) -> None:
        self.channel = channel

    def send(self, message: OutboundMessage) -> DeliveryResult:
        return DeliveryResult(
            status=NotificationOutboxStatus.skipped.value,
            error="Console provider: external delivery disabled.",
        )


class SMTPEmailProvider(NotificationProvider):
    channel = NotificationChannel.email.value

    def __init__(
        self,
        *,
        host: str,
        port: int,
        from_email: str,
        username: str | None = None,
        password: str | None = None,
        use_tls: bool = True,
        use_ssl: bool = False,
        timeout: int = 15,
        smtp_factory: Any = smtplib.SMTP,
        smtp_ssl_factory: Any = smtplib.SMTP_SSL,
    ) -> None:
        self.host = host
        self.port = port
        self.from_email = from_email
        self.username = username
        self._password = password or ""
        self.use_tls = use_tls
        self.use_ssl = use_ssl
        self.timeout = timeout
        self._smtp_factory = smtp_factory
        self._smtp_ssl_factory = smtp_ssl_factory

    def send(self, message: OutboundMessage) -> DeliveryResult:
        email = EmailMessage()
        email["From"] = self.from_email
        email["To"] = message.recipient
        email["Subject"] = str(message.payload.get("subject") or "")
        email.set_content(str(message.payload.get("body") or ""))
        try:
            factory = self._smtp_ssl_factory if self.use_ssl else self._smtp_factory
            with factory(self.host, self.port, timeout=self.timeout) as server:
                if self.use_tls and not self.use_ssl:
                    server.starttls()
                if self.username:
                    server.login(self.username, self._password)
                server.send_message(email)
        except Exception as exc:  # noqa: BLE001 - delivery failure goes to outbox
            return DeliveryResult(
                status=NotificationOutboxStatus.failed.value,
                error=redact_text(f"SMTP delivery failed: {exc}")[:500],
            )
        return DeliveryResult(status=NotificationOutboxStatus.sent.value)


class TwilioProvider(NotificationProvider):
    """Twilio Messages REST adapter shared by SMS and WhatsApp."""

    def __init__(
        self,
        *,
        channel: str,
        account_sid: str,
        auth_token: str,
        from_number: str,
        timeout: int = 15,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if channel not in (
            NotificationChannel.sms.value,
            NotificationChannel.whatsapp.value,
        ):
            raise ValueError("TwilioProvider supports only sms and whatsapp.")
        self.channel = channel
        self.account_sid = account_sid
        self._auth_token = auth_token
        self.from_number = from_number
        self.timeout = timeout
        self._transport = transport

    def _prefixed(self, value: str) -> str:
        if self.channel == NotificationChannel.whatsapp.value and not value.startswith(
            "whatsapp:"
        ):
            return f"whatsapp:{value}"
        return value

    def send(self, message: OutboundMessage) -> DeliveryResult:
        url = (
            f"https://api.twilio.com/2010-04-01/Accounts/"
            f"{self.account_sid}/Messages.json"
        )
        data = {
            "From": self._prefixed(self.from_number),
            "To": self._prefixed(message.recipient),
            "Body": str(message.payload.get("body") or ""),
        }
        try:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                response = client.post(
                    url,
                    auth=(self.account_sid, self._auth_token),
                    data=data,
                )
        except Exception as exc:  # noqa: BLE001 - delivery failure goes to outbox
            return DeliveryResult(
                status=NotificationOutboxStatus.failed.value,
                error=f"Twilio {self.channel} delivery failed: {exc.__class__.__name__}",
            )
        if response.status_code >= 400:
            return DeliveryResult(
                status=NotificationOutboxStatus.failed.value,
                error=(
                    f"Twilio {self.channel} delivery failed with "
                    f"HTTP {response.status_code}."
                ),
            )
        return DeliveryResult(status=NotificationOutboxStatus.sent.value)


def _smtp_configured(settings: Settings) -> bool:
    return bool(settings.smtp_host and settings.smtp_from_email)


def _twilio_configured(settings: Settings, channel: str) -> bool:
    if not (settings.twilio_account_sid and settings.twilio_auth_token):
        return False
    if channel == NotificationChannel.sms.value:
        return bool(settings.twilio_sms_from)
    return bool(settings.twilio_whatsapp_from)


def get_provider(
    channel: str,
    settings: Settings | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> NotificationProvider:
    """Resolve a provider for ``channel``; unsafe/unconfigured falls back to console."""

    normalized = str(channel).strip().lower()
    if normalized == NotificationChannel.in_app.value:
        return InAppProvider()
    if normalized not in EXTERNAL_CHANNELS:
        raise ValueError(f"Unknown notification channel: {channel!r}")

    settings = settings or get_settings()
    live_allowed = (
        settings.app_env.strip().lower() == "production"
        and (settings.notification_provider or "").strip().lower() == "smtp_twilio"
    )
    if not live_allowed:
        return ConsoleProvider(normalized)

    if normalized == NotificationChannel.email.value and _smtp_configured(settings):
        return SMTPEmailProvider(
            host=settings.smtp_host or "",
            port=settings.smtp_port,
            from_email=settings.smtp_from_email or "",
            username=settings.smtp_username,
            password=settings.smtp_password,
            use_tls=settings.smtp_use_tls,
            use_ssl=settings.smtp_use_ssl,
            timeout=settings.smtp_timeout_seconds,
        )
    if normalized == NotificationChannel.sms.value and _twilio_configured(
        settings, normalized
    ):
        return TwilioProvider(
            channel=normalized,
            account_sid=settings.twilio_account_sid or "",
            auth_token=settings.twilio_auth_token or "",
            from_number=settings.twilio_sms_from or "",
            timeout=settings.twilio_timeout_seconds,
            transport=transport,
        )
    if normalized == NotificationChannel.whatsapp.value and _twilio_configured(
        settings, normalized
    ):
        return TwilioProvider(
            channel=normalized,
            account_sid=settings.twilio_account_sid or "",
            auth_token=settings.twilio_auth_token or "",
            from_number=settings.twilio_whatsapp_from or "",
            timeout=settings.twilio_timeout_seconds,
            transport=transport,
        )
    return ConsoleProvider(normalized)


def provider_overrides(
    providers: Mapping[str, NotificationProvider] | None,
) -> dict[str, NotificationProvider]:
    return {str(key).lower(): value for key, value in (providers or {}).items()}
