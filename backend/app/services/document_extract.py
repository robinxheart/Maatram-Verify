"""Role-aware views of stored OCR results.

Students can see their own extracted values and marks without confidence
scores, warnings or internal metadata. Admins get the internal fields. Both
views recursively redact Aadhaar-shaped numbers and strip internal value keys.
"""

from __future__ import annotations

from typing import Any

from app.models.document import (
    Document,
    DocumentAuthenticity,
    DocumentQrResult,
    ExtractedMark,
)
from app.validators.aadhaar import redact_text
from app.validators.qr import safe_qr_fields

# Attribute/value keys that are internal or reveal verification machinery.
SENSITIVE_VALUE_TOKENS: tuple[str, ...] = (
    "confidence",
    "checksum",
    "qr",
    "classification",
    "authenticity",
    "fraud",
    "engine",
    "meta",
    "score",
    "band",
    "indicators",
    "duplicate",
)


def _is_sensitive_key(key: Any) -> bool:
    lowered = str(key).lower()
    return any(token in lowered for token in SENSITIVE_VALUE_TOKENS)


def _clean_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _clean_value(item)
            for key, item in value.items()
            if not _is_sensitive_key(key)
        }
    if isinstance(value, list):
        return [_clean_value(item) for item in value]
    if isinstance(value, tuple):
        return [_clean_value(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def _extraction_values(document: Document) -> dict[str, Any]:
    fields = document.ocr_result.fields if document.ocr_result is not None else {}
    if not isinstance(fields, dict):
        fields = {}

    raw: dict[str, Any] = {}
    for key in ("name", "register_number", "exam_year"):
        value = fields.get(key)
        if value is not None:
            raw[key] = value

    attributes = fields.get("attributes")
    if isinstance(attributes, dict):
        raw.update(attributes)

    if document.aadhaar_record is not None and document.masked_aadhaar:
        raw["aadhaar_number"] = document.masked_aadhaar

    cleaned = _clean_value(raw)
    return cleaned if isinstance(cleaned, dict) else {}


def qr_result_payload(row: DocumentQrResult) -> dict[str, Any]:
    fields = row.fields if isinstance(row.fields, dict) else {}
    return {
        "status": row.status,
        "status_text": row.status_text,
        "detected": bool(row.detected),
        "fields": safe_qr_fields(fields),
        "qr_last4": row.qr_last4,
        "signature_status": row.signature_status,
        "signature_status_text": row.signature_status_text,
        "signature_verified": bool(row.signature_verified),
        "official_status": row.official_status,
        "official_confirmed": bool(row.official_confirmed),
        "config_version": row.config_version,
        "checked_at": row.checked_at.isoformat() if row.checked_at else None,
    }


def authenticity_payload(row: DocumentAuthenticity) -> dict[str, Any]:
    indicators = row.indicators if isinstance(row.indicators, dict) else {}
    return {
        "score": int(row.score),
        "band": row.band,
        "indicators": indicators,
        "config_version": row.config_version,
        "computed_at": row.computed_at.isoformat() if row.computed_at else None,
    }


def _mark_payload(mark: ExtractedMark, *, include_internal: bool) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": mark.id,
        "subject": mark.effective_subject,
        "subject_raw": mark.subject_raw,
        "subject_norm": mark.subject_norm,
        "marks": mark.effective_marks,
        "marks_obtained": mark.marks_obtained,
        "max_marks": mark.max_marks,
        "grade": mark.grade,
        "page": mark.page,
        "corrected_subject": mark.corrected_subject,
        "corrected_marks": mark.corrected_marks,
        "corrected": mark.corrected_subject is not None
        or mark.corrected_marks is not None,
    }
    if include_internal:
        payload["confidence"] = mark.confidence
        payload["bbox"] = mark.bbox
    return payload


def build_extracted_payload(
    document: Document, *, include_internal: bool
) -> dict[str, Any]:
    """Return the allow-listed extracted view for a student or admin."""

    result = document.ocr_result
    fields = result.fields if result is not None and isinstance(result.fields, dict) else {}

    payload: dict[str, Any] = {
        "document_id": document.id,
        "kind": document.kind,
        "kind_label": document.kind_label,
        "masked_aadhaar": document.masked_aadhaar,
        "values": _extraction_values(document),
        "marks": [
            _mark_payload(mark, include_internal=include_internal)
            for mark in sorted(document.extracted_marks, key=lambda item: item.id)
        ],
    }

    if include_internal:
        confidence = result.confidence if result is not None else {}
        warnings = fields.get("warnings")
        payload.update(
            {
                "engine": result.engine if result is not None else None,
                "ocr_status": result.status if result is not None else "not_processed",
                "confidence": _clean_value(confidence)
                if isinstance(confidence, dict)
                else {},
                "warnings": _clean_value(warnings)
                if isinstance(warnings, list)
                else [],
                "qr_result": qr_result_payload(document.qr_result)
                if document.qr_result is not None
                else None,
                "authenticity": authenticity_payload(document.authenticity)
                if document.authenticity is not None
                else None,
            }
        )
    return payload
