"""Advisory authenticity scoring, persistence and cross-application checks.

The authenticity analysis is deterministic and never auto-rejects. It combines
the Phase 3A indicators using weights from ``rules.yaml``, ignores indicators
marked ``reliable=false`` and persists one score row per document. Failures are
recorded as ``analysis unavailable`` so a broken analysis never crashes a
validation run.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings, rules
from app.core.security import reuse_value_hmac
from app.models.application import Application
from app.models.base import utcnow
from app.models.document import (
    Document,
    DocumentAuthenticity,
    DocumentReuseHash,
)
from app.models.enums import DocumentKind, Result, Severity
from app.services import storage
from app.services.comparison import Check
from app.validators.aadhaar import digits_only
from app.validators.authenticity import (
    analyze_copy_move,
    analyze_ela,
    analyze_metadata,
    analyze_noise_inconsistency,
    analyze_photo_manipulation,
    analyze_text_consistency,
)

logger = logging.getLogger("maatram.authenticity")

ANALYSIS_UNAVAILABLE = "analysis unavailable"

__all__ = [
    "ANALYSIS_UNAVAILABLE",
    "REVIEW_ROUTE_REASONS",
    "analyze_application",
    "analyze_document",
    "disabled_summary",
    "normalise_register_number",
    "review_route_reasons",
    "routes_to_review",
    "score_indicators",
    "unavailable_check",
    "unavailable_summary",
]

REVIEW_ROUTE_REASONS = ("high_band", "qr_mismatch", "duplicate", "reuse")


def review_route_reasons(
    *,
    high_band: bool = False,
    qr_mismatch: bool = False,
    duplicate: bool = False,
    reuse: bool = False,
) -> list[str]:
    """Return the deterministic review-route reasons in a shared order.

    Validation routing and the accuracy evaluation both call this helper so
    an evaluation sample is counted as routed exactly when production would
    send the application to ``PENDING ADMIN REVIEW``.
    """

    flags = {
        "high_band": bool(high_band),
        "qr_mismatch": bool(qr_mismatch),
        "duplicate": bool(duplicate),
        "reuse": bool(reuse),
    }
    return [reason for reason in REVIEW_ROUTE_REASONS if flags[reason]]


def routes_to_review(**flags: bool) -> bool:
    return bool(review_route_reasons(**flags))


def _json_safe(value: Any) -> Any:
    """Convert evidence into plain JSON values without dropping structure."""

    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return _json_safe(item())
        except (TypeError, ValueError):
            pass
    return str(value)


def _indicator_sections(config: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    return [
        (str(name), section)
        for name, section in config.items()
        if isinstance(section, Mapping) and "weight" in section
    ]


def score_indicators(
    indicators: Sequence[Mapping[str, Any]]
    | Mapping[str, Mapping[str, Any]]
    | None,
) -> dict[str, Any]:
    """Combine indicator results with configured weights.

    Indicators with ``reliable=false`` (or missing results) are ignored: they
    contribute nothing to the denominator or numerator. The returned band is
    advisory and never a rejection decision.
    """

    auth_config = rules()["authenticity"]
    scoring = auth_config["scoring"]
    max_score = float(scoring["max_score"])
    low_below = float(scoring["low_below"])
    high_at_least = float(scoring["high_at_least"])
    config_version = str(auth_config["config_version"])

    by_name: dict[str, Mapping[str, Any]] = {}
    if isinstance(indicators, Mapping):
        for key, value in indicators.items():
            if isinstance(value, Mapping):
                by_name[str(value.get("name") or key)] = value
    elif indicators:
        for value in indicators:
            if isinstance(value, Mapping):
                name = value.get("name")
                if name:
                    by_name[str(name)] = value

    entries: dict[str, dict[str, Any]] = {}
    weighted_total = 0.0
    reliable_weight = 0.0
    for name, section in _indicator_sections(auth_config):
        weight = float(section["weight"])
        result = by_name.get(name) or {}
        reliable = bool(result.get("reliable", False))
        triggered = bool(result.get("triggered", False)) and reliable
        try:
            raw_strength = float(result.get("strength", 0.0) or 0.0)
        except (TypeError, ValueError):
            raw_strength = 0.0
        strength = 0.0 if not triggered else max(0.0, min(1.0, raw_strength))
        contribution = weight * strength if reliable and triggered else 0.0
        if reliable:
            reliable_weight += weight
            weighted_total += contribution
        entries[name] = {
            "name": name,
            "triggered": triggered,
            "strength": round(strength, 4),
            "reliable": reliable,
            "explanation": str(
                result.get("explanation")
                or (
                    "Indicator did not run."
                    if not result
                    else "No explanation recorded."
                )
            ),
            "evidence": _json_safe(result.get("evidence") or {}),
            "weight": round(weight, 6),
            "ignored": not reliable,
            "contribution": round(contribution, 6),
        }

    signal = weighted_total / reliable_weight if reliable_weight > 0 else 0.0
    signal = max(0.0, min(1.0, signal))
    score = int(round(signal * max_score))
    score = max(0, min(int(round(max_score)), score))
    if score < low_below:
        band = "low"
    elif score >= high_at_least:
        band = "high"
    else:
        band = "medium"

    return {
        "score": score,
        "band": band,
        "indicators": entries,
        "config_version": config_version,
        "reliable_weight": round(reliable_weight, 6),
        "weighted_signal": round(signal, 6),
    }


def analyze_document(
    data: bytes,
    mime_type: str = "",
    extraction: Any = None,
) -> dict[str, Any]:
    """Run every Phase 3A indicator over one document and score the result."""

    del mime_type  # bytes carry their own magic/format for the indicators
    results = {
        "metadata": analyze_metadata(data),
        "ela": analyze_ela(data),
        "noise_inconsistency": analyze_noise_inconsistency(data),
        "copy_move": analyze_copy_move(data),
        "text_consistency": analyze_text_consistency(
            extraction if extraction is not None else []
        ),
        "photo_manipulation": analyze_photo_manipulation(data),
    }
    return score_indicators(results)


def _persist_document_authenticity(
    db: Session, document: Document, scored: Mapping[str, Any]
) -> DocumentAuthenticity:
    row = db.scalar(
        select(DocumentAuthenticity).where(
            DocumentAuthenticity.document_id == document.id
        )
    )
    if row is None:
        row = DocumentAuthenticity(document_id=document.id)
        db.add(row)
    row.score = int(scored["score"])
    row.band = str(scored["band"])
    row.indicators = _json_safe(scored.get("indicators") or {})
    row.computed_at = utcnow()
    row.config_version = str(scored["config_version"])
    document.authenticity = row
    return row


def unavailable_summary(config_version: str | None = None) -> dict[str, Any]:
    version = config_version or str(
        rules()["authenticity"]["config_version"]
    )
    return {
        "status": ANALYSIS_UNAVAILABLE,
        "config_version": version,
        "documents": [],
        "duplicates": [],
        "reuse": [],
    }


def disabled_summary(config_version: str | None = None) -> dict[str, Any]:
    version = config_version or str(
        rules()["authenticity"]["config_version"]
    )
    return {
        "status": "disabled",
        "config_version": version,
        "documents": [],
        "duplicates": [],
        "reuse": [],
    }


def unavailable_check(
    *,
    field: str,
    detail: str,
    document_id: int | None = None,
    kind: str | None = None,
    label: str | None = None,
) -> Check:
    meta: dict[str, Any] = {
        "admin_only": True,
        "status": ANALYSIS_UNAVAILABLE,
    }
    if document_id is not None:
        meta.update(
            {
                "document_id": document_id,
                "kind": kind,
                "label": label,
            }
        )
    return Check(
        category="authenticity",
        field=field,
        result=Result.pending.value,
        severity=Severity.info.value,
        detail=detail,
        meta=meta,
    )


def _skipped_check(skipped_count: int) -> Check:
    return Check(
        category="authenticity",
        field="Authenticity analysis",
        result=Result.pending.value,
        severity=Severity.info.value,
        detail=(
            f"Authenticity analysis skipped for {skipped_count} document(s) "
            "after the per-run time budget was reached."
        ),
        meta={
            "admin_only": True,
            "status": "skipped",
            "documents_skipped": skipped_count,
        },
    )


def _document_meta(document: Document) -> dict[str, Any]:
    return {
        "document_id": document.id,
        "kind": document.kind,
        "label": document.kind_label,
        "admin_only": True,
    }


def _cross_application_duplicates(
    db: Session,
    application: Application,
    documents: Sequence[Document],
) -> tuple[list[Check], list[dict[str, Any]]]:
    limit = int(rules()["validation"]["duplicate_phash_distance"])
    rows = db.execute(
        select(Document, Application.reference, Application.id)
        .join(Application, Application.id == Document.application_id)
        .where(Document.application_id != application.id)
        .order_by(Application.id, Document.id)
    ).all()

    checks: list[Check] = []
    records: list[dict[str, Any]] = []
    for document in documents:
        exact: list[tuple[Document, str, int, int]] = []
        near: list[tuple[Document, str, int, int]] = []
        for other, reference, other_application_id in rows:
            if other.id == document.id:
                continue
            if other.sha256 and other.sha256 == document.sha256:
                exact.append((other, reference, other_application_id, 0))
            elif document.phash and other.phash:
                distance = storage.hamming_hex(document.phash, other.phash)
                if distance <= limit:
                    near.append((other, reference, other_application_id, distance))
        matches = exact or near
        match_type = "exact" if exact else "near"
        seen_applications: set[int] = set()
        for other, reference, other_application_id, distance in matches:
            if other_application_id in seen_applications:
                continue
            seen_applications.add(other_application_id)
            if match_type == "exact":
                basis = "byte-for-byte SHA-256"
            else:
                basis = f"perceptual hash (distance {distance})"
            detail = (
                f"Document #{document.id} matches document #{other.id} in "
                f"application {reference} (#{other_application_id}) by {basis}."
            )
            checks.append(
                Check(
                    category="duplicate",
                    field="Duplicate across applications",
                    result=Result.pending.value,
                    severity=Severity.info.value,
                    uploaded_value=document.original_filename,
                    detail=detail,
                    meta={
                        **_document_meta(document),
                        "other_document_id": other.id,
                        "other_application_id": other_application_id,
                        "other_application_reference": reference,
                        "match_type": match_type,
                        "phash_distance": distance if match_type == "near" else None,
                    },
                )
            )
            records.append(
                {
                    "document_id": document.id,
                    "match_type": match_type,
                    "other_document_id": other.id,
                    "other_application_id": other_application_id,
                    "other_application_reference": reference,
                }
            )
    return checks, records


def normalise_register_number(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _reuse_values(document: Document, extraction: Any) -> list[tuple[str, str]]:
    if extraction is None:
        return []
    values: list[tuple[str, str]] = []
    sensitive = getattr(extraction, "sensitive", None)
    if document.kind == DocumentKind.aadhaar.value and isinstance(
        sensitive, Mapping
    ):
        raw = sensitive.get("aadhaar_number")
        digits = digits_only(str(raw)) if raw else ""
        if digits:
            values.append(("aadhaar", digits))
    register_field = getattr(extraction, "register_number", None)
    register_raw = getattr(register_field, "value", None)
    register_number = normalise_register_number(register_raw)
    if register_number:
        values.append(("register_number", register_number))
    return values


def _sync_reuse_hash(
    db: Session,
    document: Document,
    application: Application,
    kind: str,
    digest: str,
) -> DocumentReuseHash:
    row = db.scalar(
        select(DocumentReuseHash).where(
            DocumentReuseHash.document_id == document.id,
            DocumentReuseHash.kind == kind,
        )
    )
    if row is None:
        row = DocumentReuseHash(document_id=document.id, kind=kind)
        db.add(row)
    row.application_id = application.id
    row.value_hmac = digest
    row.computed_at = utcnow()
    return row


def _reuse_analysis(
    db: Session,
    application: Application,
    documents: Sequence[Document],
    extractions: Mapping[int, Any],
) -> tuple[list[Check], list[dict[str, Any]]]:
    current: list[tuple[Document, str, str]] = []
    for document in documents:
        extraction = extractions.get(document.id)
        for kind, value in _reuse_values(document, extraction):
            digest = reuse_value_hmac(value, domain=kind)
            _sync_reuse_hash(db, document, application, kind, digest)
            current.append((document, kind, digest))
    db.flush()

    checks: list[Check] = []
    records: list[dict[str, Any]] = []
    for document, kind, digest in current:
        rows = db.execute(
            select(DocumentReuseHash, Application.reference, Application.id)
            .join(Application, Application.id == DocumentReuseHash.application_id)
            .where(
                DocumentReuseHash.value_hmac == digest,
                DocumentReuseHash.application_id != application.id,
            )
            .order_by(Application.id, DocumentReuseHash.document_id)
        ).all()
        label = "Aadhaar number" if kind == "aadhaar" else "Register number"
        seen_applications: set[int] = set()
        for other_hash, reference, other_application_id in rows:
            if other_application_id in seen_applications:
                continue
            seen_applications.add(other_application_id)
            detail = (
                f"The {label.lower()} on document #{document.id} also matches "
                f"a document in application {reference} (#{other_application_id})."
            )
            checks.append(
                Check(
                    category="duplicate",
                    field=f"{label} reused across applications",
                    result=Result.pending.value,
                    severity=Severity.info.value,
                    uploaded_value=document.original_filename,
                    detail=detail,
                    meta={
                        **_document_meta(document),
                        "reuse_kind": kind,
                        "other_document_id": other_hash.document_id,
                        "other_application_id": other_application_id,
                        "other_application_reference": reference,
                    },
                )
            )
            records.append(
                {
                    "document_id": document.id,
                    "reuse_kind": kind,
                    "other_document_id": other_hash.document_id,
                    "other_application_id": other_application_id,
                    "other_application_reference": reference,
                }
            )
    return checks, records


def analyze_application(
    db: Session,
    application: Application,
    documents: Sequence[Document],
    extractions: Mapping[int, Any] | None = None,
) -> tuple[list[Check], dict[str, Any]]:
    """Score documents and report cross-application duplicates/reuse.

    Each analysis is isolated so an error is logged and recorded as
    ``analysis unavailable`` while the rest of the validation run continues.
    ``AUTHENTICITY_ENABLED=false`` skips the whole service, and the configured
    per-run time budget skips remaining documents after the budget is spent.
    """

    config_version = str(rules()["authenticity"]["config_version"])
    if not get_settings().authenticity_enabled:
        return [], disabled_summary(config_version)

    ordered_documents = sorted(documents, key=lambda item: item.id or 0)
    extraction_map = dict(extractions or {})
    budget_ms = int(rules()["authenticity"].get("time_budget_ms") or 0)
    budget_seconds = budget_ms / 1000.0 if budget_ms > 0 else 0.0
    started = time.monotonic()
    summary: dict[str, Any] = {
        "status": "completed",
        "config_version": config_version,
        "documents": [],
        "duplicates": [],
        "reuse": [],
    }
    checks: list[Check] = []
    completed = 0
    skipped = 0

    for document in ordered_documents:
        if budget_seconds > 0 and time.monotonic() - started >= budget_seconds:
            skipped += 1
            summary["documents"].append(
                {
                    "document_id": document.id,
                    "kind": document.kind,
                    "status": "skipped",
                }
            )
            continue
        try:
            with db.begin_nested():
                data = storage.read_document_bytes(document)
                scored = analyze_document(
                    data,
                    document.mime_type,
                    extraction_map.get(document.id),
                )
                _persist_document_authenticity(db, document, scored)
                db.flush()
            completed += 1
            summary["documents"].append(
                {
                    "document_id": document.id,
                    "kind": document.kind,
                    "status": "completed",
                    "score": int(scored["score"]),
                    "band": str(scored["band"]),
                    "config_version": str(scored["config_version"]),
                }
            )
        except Exception as exc:  # noqa: BLE001 - one document must not sink the run
            logger.warning(
                "Authenticity analysis unavailable for document %s (%s)",
                document.id,
                type(exc).__name__,
            )
            summary["documents"].append(
                {
                    "document_id": document.id,
                    "kind": document.kind,
                    "status": ANALYSIS_UNAVAILABLE,
                }
            )
            checks.append(
                unavailable_check(
                    field="Authenticity analysis",
                    detail=(
                        "Authenticity analysis unavailable for "
                        f"{document.original_filename}."
                    ),
                    document_id=document.id,
                    kind=document.kind,
                    label=document.kind_label,
                )
            )

    if skipped:
        checks.append(_skipped_check(skipped))

    if ordered_documents:
        if completed == 0:
            summary["status"] = ANALYSIS_UNAVAILABLE
        elif completed < len(ordered_documents):
            summary["status"] = "partial"

    try:
        duplicate_checks, duplicate_records = _cross_application_duplicates(
            db, application, ordered_documents
        )
        checks.extend(duplicate_checks)
        summary["duplicates"] = duplicate_records
    except Exception as exc:  # noqa: BLE001 - fail safe, never crash validation
        logger.warning(
            "Cross-application duplicate analysis unavailable for application %s (%s)",
            application.id,
            type(exc).__name__,
        )
        summary["duplicates_status"] = ANALYSIS_UNAVAILABLE
        if summary["status"] == "completed":
            summary["status"] = "partial"
        checks.append(
            unavailable_check(
                field="Duplicate analysis",
                detail="Duplicate analysis unavailable for this validation run.",
            )
        )

    try:
        with db.begin_nested():
            reuse_checks, reuse_records = _reuse_analysis(
                db, application, ordered_documents, extraction_map
            )
            db.flush()
        checks.extend(reuse_checks)
        summary["reuse"] = reuse_records
    except Exception as exc:  # noqa: BLE001 - fail safe, never crash validation
        logger.warning(
            "Reuse analysis unavailable for application %s (%s)",
            application.id,
            type(exc).__name__,
        )
        summary["reuse_status"] = ANALYSIS_UNAVAILABLE
        if summary["status"] == "completed":
            summary["status"] = "partial"
        checks.append(
            unavailable_check(
                field="Reuse analysis",
                detail="Reuse analysis unavailable for this validation run.",
            )
        )

    return checks, summary
