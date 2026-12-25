"""QR verification orchestration for Aadhaar documents.

Combines deterministic payload parsing and per-field comparison with the offline
signature adapter and the disabled-by-default official verification adapter.
No full Aadhaar number, raw payload, signature or certificate content leaves
this module; only masked field values and status codes are returned.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.services.official_verification import official_verification_status
from app.services.qr_signature import verify_qr_signature
from app.validators.aadhaar import (
    QR_SIGNATURE_STATUS_TEXTS,
    SIGNATURE_STATUS_NOT_VERIFIABLE,
    QR_STATUS_NO_QR,
    status_text_for,
)
from app.validators.qr import (
    assess_qr,
    safe_qr_fields,
)

_SAFE_DOCUMENT_KEYS = (
    "aadhaar_last4",
    "name",
    "date_of_birth",
    "year_of_birth",
    "gender",
    "address",
)


def _safe_document_fields(document_fields: Mapping[str, Any] | None) -> dict[str, Any]:
    """Keep only sanitised comparison fields for adapters and results."""

    if not isinstance(document_fields, Mapping):
        return {}
    return {
        key: document_fields.get(key)
        for key in _SAFE_DOCUMENT_KEYS
        if document_fields.get(key) is not None
    }


def _allowed_status_text(status: str, candidate: Any) -> str:
    if isinstance(candidate, str) and candidate in QR_SIGNATURE_STATUS_TEXTS:
        if candidate == status_text_for(status):
            return candidate
    return status_text_for(status)


def analyze_qr(
    payloads: Sequence[str],
    document_fields: Mapping[str, Any] | None = None,
    *,
    detected: bool = False,
) -> dict[str, Any]:
    """Analyse QR payloads against printed OCR fields and signature status."""

    safe_fields = _safe_document_fields(document_fields)
    assessment = assess_qr(payloads or [], safe_fields, detected=detected)
    status = str(assessment.get("status") or "not_detected")
    status_text = _allowed_status_text(status, assessment.get("status_text"))
    if status_text == QR_STATUS_NO_QR and status not in (
        "not_detected",
        "unreadable",
    ):
        status_text = status_text_for(status)

    signature = verify_qr_signature(
        assessment.get("_signed_data"),
        assessment.get("_signature"),
    )
    signature_text = signature.get("status_text")
    if signature_text not in QR_SIGNATURE_STATUS_TEXTS:
        signature_text = SIGNATURE_STATUS_NOT_VERIFIABLE

    official = official_verification_status(
        document_fields=safe_fields,
        qr_fields=safe_qr_fields(assessment.get("fields")),
    )

    return {
        "status": status,
        "status_text": status_text,
        "detected": bool(assessment.get("detected")),
        "fields": safe_qr_fields(assessment.get("fields")),
        "last4": assessment.get("last4"),
        "signature_status": str(signature.get("status") or "not_verifiable"),
        "signature_status_text": signature_text,
        "signature_verified": bool(signature.get("verified")),
        "official_status": str(official.get("status") or "not_configured"),
        "official_confirmed": bool(official.get("confirmed")),
        "official_provider": str(official.get("provider") or "none"),
    }


__all__ = ["analyze_qr"]
