"""Official verification adapter interface with no live integration.

No live provider is bundled or enabled by default. ``OFFICIAL_VERIFICATION_PROVIDER``
defaults to ``none`` and every lookup falls back to a disabled adapter that
never confirms anything. An authorised adapter can be registered in a future
deployment by implementing ``OfficialVerificationAdapter`` and selecting it by
name; see ``DEPLOY.md`` for prerequisites.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from app.core.config import get_settings

OFFICIAL_PROVIDER_NONE = "none"
OFFICIAL_STATUS_NOT_CONFIGURED = "not_configured"
OFFICIAL_STATUS_UNAVAILABLE = "unavailable"
OFFICIAL_STATUS_CONFIRMED = "confirmed"
OFFICIAL_STATUS_NOT_CONFIRMED = "not_confirmed"


class OfficialVerificationAdapter(ABC):
    """Interface for a future authorised official verification provider.

    Implementations must never return ``confirmed=True`` without a real,
    successful response from the selected provider. They receive only the
    masked/sanitised fields collected for comparison, never OCR raw text or
    full QR payloads.
    """

    name: str = "base"

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True only when provider credentials and endpoint are present."""

    @abstractmethod
    def verify(
        self,
        *,
        document_fields: dict[str, Any],
        qr_fields: dict[str, Any],
    ) -> dict[str, Any]:
        """Return a mapping with at least ``confirmed: bool``."""


class DisabledOfficialVerificationAdapter(OfficialVerificationAdapter):
    """Safe default: no provider is contacted and nothing is confirmed."""

    name = OFFICIAL_PROVIDER_NONE

    def is_configured(self) -> bool:
        return False

    def verify(
        self,
        *,
        document_fields: dict[str, Any],
        qr_fields: dict[str, Any],
    ) -> dict[str, Any]:
        return {"confirmed": False, "status": OFFICIAL_STATUS_NOT_CONFIGURED}


_ADAPTER_FACTORIES: dict[
    str, Callable[[], OfficialVerificationAdapter]
] = {}


def register_official_adapter(
    name: str,
    factory: Callable[[], OfficialVerificationAdapter],
) -> None:
    """Register a named adapter factory for a future authorised integration."""

    key = str(name or "").strip().lower()
    if not key or key == OFFICIAL_PROVIDER_NONE:
        raise ValueError("Official verification provider name is required.")
    _ADAPTER_FACTORIES[key] = factory


def configured_provider() -> str:
    value = getattr(get_settings(), "official_verification_provider", None)
    cleaned = str(value or "").strip().lower()
    return cleaned or OFFICIAL_PROVIDER_NONE


def get_official_adapter(
    provider: str | None = None,
) -> OfficialVerificationAdapter:
    """Return the configured adapter, or the disabled default."""

    key = (provider or configured_provider()).strip().lower()
    factory = _ADAPTER_FACTORIES.get(key)
    if factory is None:
        return DisabledOfficialVerificationAdapter()
    try:
        adapter = factory()
    except Exception:  # noqa: BLE001 - a broken adapter never becomes active
        return DisabledOfficialVerificationAdapter()
    if adapter is None:
        return DisabledOfficialVerificationAdapter()
    return adapter


def official_verification_status(
    *,
    document_fields: dict[str, Any],
    qr_fields: dict[str, Any],
    provider: str | None = None,
) -> dict[str, Any]:
    """Run the configured official adapter and report a safe status."""

    key = (provider or configured_provider()).strip().lower()
    adapter = get_official_adapter(key)
    base: dict[str, Any] = {
        "provider": key or OFFICIAL_PROVIDER_NONE,
        "status": OFFICIAL_STATUS_NOT_CONFIGURED,
        "confirmed": False,
    }
    try:
        if key == OFFICIAL_PROVIDER_NONE or not adapter.is_configured():
            return base
        response = adapter.verify(
            document_fields=document_fields,
            qr_fields=qr_fields,
        )
    except Exception:  # noqa: BLE001 - adapter failure is never a confirmation
        base["status"] = OFFICIAL_STATUS_UNAVAILABLE
        return base
    confirmed = isinstance(response, dict) and response.get("confirmed") is True
    base["confirmed"] = bool(confirmed)
    base["status"] = (
        OFFICIAL_STATUS_CONFIRMED if confirmed else OFFICIAL_STATUS_NOT_CONFIRMED
    )
    return base


__all__ = [
    "DisabledOfficialVerificationAdapter",
    "OFFICIAL_PROVIDER_NONE",
    "OFFICIAL_STATUS_CONFIRMED",
    "OFFICIAL_STATUS_NOT_CONFIGURED",
    "OFFICIAL_STATUS_NOT_CONFIRMED",
    "OFFICIAL_STATUS_UNAVAILABLE",
    "OfficialVerificationAdapter",
    "configured_provider",
    "get_official_adapter",
    "official_verification_status",
    "register_official_adapter",
]
