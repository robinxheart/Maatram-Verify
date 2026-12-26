"""Deterministic Phase 4C decision engine.

Every validation run ends in exactly one canonical outcome: APPROVED,
REJECTED, CORRECTION REQUIRED or PENDING ADMIN REVIEW. Rules read the
versioned DB settings, produce a full admin rule trace and store the decision
together with neutral English/Tamil student reasons.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import rules
from app.models.application import Application
from app.models.base import utcnow
from app.models.decision import ApplicationDecision
from app.models.document import (
    Document,
    DocumentAuthenticity,
    DocumentQrResult,
    ExtractedMark,
)
from app.models.enums import (
    CanonicalStatus,
    DocumentKind,
    NotificationEvent,
    Result,
    ReviewStatus,
    Severity,
)
from app.models.review import ReviewItem
from app.models.validation import ValidationRun
from app.services.audit import write_audit
from app.services.notifications import notify, notify_status_change
from app.services.redaction import redact_value
from app.services.settings import effective_settings
from app.services.status import DEFAULT_PUBLIC_REASONS, change_status
from app.validators.aadhaar import QR_STATUS_MISMATCH
from app.validators.eligibility._common import as_decimal, canonical_subject_key
from app.validators.eligibility.group import UNCLASSIFIED, detect_academic_group
from app.validators.eligibility.mandatory import check_mandatory_subjects
from app.validators.eligibility.marks import verify_marks
from app.validators.eligibility.percentage import (
    calculate_percentage,
    meets_minimum_percentage,
)

OUTCOME_APPROVED = CanonicalStatus.approved.value
OUTCOME_REJECTED = CanonicalStatus.rejected.value
OUTCOME_CORRECTION = CanonicalStatus.correction_required.value
OUTCOME_PENDING = CanonicalStatus.pending_admin_review.value
CANONICAL_OUTCOMES = frozenset(
    {OUTCOME_APPROVED, OUTCOME_REJECTED, OUTCOME_CORRECTION, OUTCOME_PENDING}
)

AUTO_APPROVAL_REVIEW_COMMENT = "Closed automatically after a passing validation run."
AUTO_REJECTION_REVIEW_COMMENT = "Closed automatically after an automatic rejection."
AUTO_CORRECTION_REVIEW_COMMENT = (
    "Closed automatically because a correction is required."
)
NON_TRIGGER_PENDING_INTERNAL_REASON = "Checks need a review by a Maatram reviewer."
PENDING_PUBLIC_REASON = DEFAULT_PUBLIC_REASONS[OUTCOME_PENDING]
# TAMIL REVIEW REQUIRED: Tamil strings are first-pass translations.
TAMIL_REVIEW_NOTE = True

_ENGLISH_REASONS: dict[str, list[str]] = {
    OUTCOME_APPROVED: ["All eligibility rules passed."],
    OUTCOME_REJECTED: ["Your application was rejected."],
    OUTCOME_CORRECTION: ["Your application needs a correction."],
    OUTCOME_PENDING: ["Your application needs a manual check."],
}
_TAMIL_REASONS: dict[str, list[str]] = {
    OUTCOME_APPROVED: ["அனைத்து தகுதி விதிகளும் நிறைவடைந்தன."],
    OUTCOME_REJECTED: ["உங்கள் விண்ணப்பம் நிராகரிக்கப்பட்டது."],
    OUTCOME_CORRECTION: ["உங்கள் விண்ணப்பத்திற்கு திருத்தம் தேவை."],
    OUTCOME_PENDING: ["உங்கள் விண்ணப்பத்திற்கு கைமுறை சரிபார்ப்பு தேவை."],
}
_PUBLIC_REASONS: dict[str, str] = {
    OUTCOME_APPROVED: DEFAULT_PUBLIC_REASONS[OUTCOME_APPROVED],
    OUTCOME_REJECTED: DEFAULT_PUBLIC_REASONS[OUTCOME_REJECTED],
    OUTCOME_CORRECTION: DEFAULT_PUBLIC_REASONS[OUTCOME_CORRECTION],
    OUTCOME_PENDING: PENDING_PUBLIC_REASON,
}

_MANUAL_CHECK_REASONS: dict[str, tuple[str, str]] = {
    "qualifying_class": (
        "Your qualifying class record needs a manual check.",
        "உங்கள் தகுதி வகுப்புப் பதிவுக்கு கைமுறை சரிபார்ப்பு தேவை.",
    ),
    "academic_group": (
        "Your subject combination needs a manual check.",
        "உங்கள் பாடக் கலவைக்கு கைமுறை சரிபார்ப்பு தேவை.",
    ),
    "marks_verification": (
        "Some of your marks need a manual check.",
        "உங்கள் சில மதிப்பெண்களுக்கு கைமுறை சரிபார்ப்பு தேவை.",
    ),
    "minimum_percentage": (
        "Your qualifying class marks need a manual check.",
        "உங்கள் தகுதி வகுப்பு மதிப்பெண்களுக்கு கைமுறை சரிபார்ப்பு தேவை.",
    ),
    "mandatory_subjects": (
        "A required subject needs a manual check.",
        "தேவையான ஒரு பாடத்திற்கு கைமுறை சரிபார்ப்பு தேவை.",
    ),
    "income_limit": (
        "Your income certificate needs a manual check.",
        "உங்கள் வருமானச் சான்றிதழுக்கு கைமுறை சரிபார்ப்பு தேவை.",
    ),
    "identity": (
        "Your identity details need a manual check.",
        "உங்கள் அடையாள விவரங்களுக்கு கைமுறை சரிபார்ப்பு தேவை.",
    ),
    "photo": (
        "Your photograph needs a manual check.",
        "உங்கள் புகைப்படத்திற்கு கைமுறை சரிபார்ப்பு தேவை.",
    ),
    "open_findings": (
        "Some application details need a manual check.",
        "சில விண்ணப்ப விவரங்களுக்கு கைமுறை சரிபார்ப்பு தேவை.",
    ),
}
_FALLBACK_MANUAL_REASON = (
    "Your application needs a manual check.",
    "உங்கள் விண்ணப்பத்திற்கு கைமுறை சரிபார்ப்பு தேவை.",
)


def canonical_outcome(value: Any) -> str:
    """Canonicalise an override outcome and restrict it to the four outcomes."""

    from app.services.status import canonical_status

    raw = str(value or "").strip()
    canonical: str | None = None
    try:
        canonical = canonical_status(raw)
    except ValueError:
        normalised = " ".join(raw.replace("_", " ").replace("-", " ").split())
        try:
            canonical = canonical_status(normalised.upper())
        except ValueError as exc:
            raise ValueError(
                "outcome must be APPROVED, REJECTED, CORRECTION REQUIRED or PENDING ADMIN REVIEW"
            ) from exc
    if canonical not in CANONICAL_OUTCOMES:
        raise ValueError(
            "outcome must be APPROVED, REJECTED, CORRECTION REQUIRED or PENDING ADMIN REVIEW"
        )
    return canonical


def outcome_reasons(outcome: str) -> tuple[list[str], list[str], str]:
    """Return neutral ``(reasons_en, reasons_ta, public_reason)`` for an outcome."""

    key = canonical_outcome(outcome)
    return (
        list(_ENGLISH_REASONS[key]),
        list(_TAMIL_REASONS[key]),
        _PUBLIC_REASONS[key],
    )


def appeal_deadline_for(
    settings: Mapping[str, Any] | None = None,
    *,
    now: date | datetime | None = None,
) -> date:
    """Compute the appeal deadline from the DB-backed appeal_window_days setting."""

    if settings is None or "appeal_window_days" not in settings:
        fallback = int(rules()["notifications"]["appeal_deadline_days"])
    else:
        fallback = int(settings["appeal_window_days"])
    if isinstance(now, datetime):
        base = now.date()
    elif isinstance(now, date):
        base = now
    else:
        base = utcnow().date()
    return base + timedelta(days=fallback)


def manual_trace_entry(
    outcome: str,
    *,
    rule_id: str = "admin_override",
    comment: str | None = None,
) -> dict[str, Any]:
    """Single rule-trace entry for an admin override or review decision."""

    key = canonical_outcome(outcome)
    status_by_outcome = {
        OUTCOME_APPROVED: "pass",
        OUTCOME_REJECTED: "fail",
        OUTCOME_CORRECTION: "mismatch",
        OUTCOME_PENDING: "pending",
    }
    effect_by_outcome = {
        OUTCOME_APPROVED: "none",
        OUTCOME_REJECTED: "reject",
        OUTCOME_CORRECTION: "correction_required",
        OUTCOME_PENDING: "pending_admin_review",
    }
    entry = {
        "rule_id": rule_id,
        "required": "Manual admin decision with a mandatory comment",
        "found": key,
        "status": status_by_outcome[key],
        "passed": key == OUTCOME_APPROVED,
        "effect": effect_by_outcome[key],
        "reason_en": f"Manual admin decision recorded with outcome {key}.",
        "reason_ta": f"கைமுறை நிர்வாக முடிவு {key} எனப் பதிவு செய்யப்பட்டது.",
    }
    return redact_value(entry)


def collect_review_triggers(
    db: Session,
    application: Application,
    run: ValidationRun,
    checks: list[Any],
) -> dict[str, Any]:
    """Collect deterministic Phase 3D triggers for an admin review.

    High authenticity bands, QR mismatches and cross-application duplicate or
    reuse findings route to ``PENDING ADMIN REVIEW``. None of these triggers
    may ever reject an application on their own.
    """

    summary = run.summary if isinstance(getattr(run, "summary", None), dict) else {}
    authenticity = summary.get("authenticity")
    authenticity = authenticity if isinstance(authenticity, dict) else {}
    authenticity_disabled = str(authenticity.get("status") or "") == "disabled"

    high_documents = [
        document
        for document in (authenticity.get("documents") or [])
        if isinstance(document, dict)
        and str(document.get("band") or "").lower() == "high"
    ]
    if (
        not authenticity_disabled
        and not high_documents
        and not authenticity.get("documents")
    ):
        try:
            persisted_high = db.execute(
                select(
                    DocumentAuthenticity.document_id,
                    DocumentAuthenticity.score,
                )
                .join(Document, Document.id == DocumentAuthenticity.document_id)
                .where(
                    Document.application_id == application.id,
                    DocumentAuthenticity.band == "high",
                )
                .order_by(DocumentAuthenticity.document_id)
            ).all()
        except Exception:  # noqa: BLE001 - trigger detection must stay fail safe
            persisted_high = []
        high_documents = [
            {
                "document_id": document_id,
                "kind": None,
                "status": "completed",
                "score": score,
                "band": "high",
            }
            for document_id, score in persisted_high
        ]

    duplicates = [
        record
        for record in (authenticity.get("duplicates") or [])
        if isinstance(record, dict)
    ]
    reuse = [
        record
        for record in (authenticity.get("reuse") or [])
        if isinstance(record, dict)
    ]

    qr_mismatch = False
    check_duplicates = False
    check_reuse = False
    for check in checks:
        meta = check.meta if isinstance(getattr(check, "meta", None), dict) else {}
        qr_result = meta.get("qr_result")
        if (
            isinstance(qr_result, dict) and qr_result.get("status") == "mismatch"
        ) or (check.field == "QR code" and check.detail == QR_STATUS_MISMATCH):
            qr_mismatch = True
        if check.category != "duplicate":
            continue
        field = str(check.field or "")
        if field == "Duplicate across applications":
            check_duplicates = True
        elif "reused across applications" in field.lower():
            check_reuse = True
        elif meta.get("other_application_id") is not None:
            if meta.get("reuse_kind"):
                check_reuse = True
            else:
                check_duplicates = True

    if not qr_mismatch:
        try:
            mismatch = db.scalar(
                select(DocumentQrResult.id)
                .join(Document, Document.id == DocumentQrResult.document_id)
                .where(
                    DocumentQrResult.application_id == application.id,
                    DocumentQrResult.status == "mismatch",
                )
            )
        except Exception:  # noqa: BLE001 - trigger detection must stay fail safe
            mismatch = None
        if mismatch is not None:
            qr_mismatch = True

    reasons: list[str] = []
    for document in high_documents:
        score = document.get("score")
        document_id = document.get("document_id")
        reasons.append(
            f"Authenticity band is High for document #{document_id}"
            + (f" (score {score})." if score is not None else ".")
        )
    if qr_mismatch:
        reasons.append(f"QR code: {QR_STATUS_MISMATCH}.")
    for record in duplicates:
        reference = record.get("other_application_reference") or "another application"
        reasons.append(
            f"Document #{record.get('document_id')} duplicates a file in "
            f"application {reference}."
        )
    if check_duplicates and not duplicates:
        reasons.append("A document duplicates a file uploaded in another application.")
    for record in reuse:
        kind = str(record.get("reuse_kind") or "value").replace("_", " ")
        reference = record.get("other_application_reference") or "another application"
        reasons.append(
            f"{kind.capitalize()} on document #{record.get('document_id')} is "
            f"reused in application {reference}."
        )
    if check_reuse and not reuse:
        reasons.append("A document value is reused across applications.")

    from app.services import authenticity as authenticity_service

    route_flags = {
        "high_band": bool(high_documents),
        "qr_mismatch": qr_mismatch,
        "duplicate": bool(duplicates or check_duplicates),
        "reuse": bool(reuse or check_reuse),
    }
    route_reasons = authenticity_service.review_route_reasons(**route_flags)
    return {
        **route_flags,
        "route_reasons": route_reasons,
        "routed": bool(route_reasons),
        "reasons": list(dict.fromkeys(reasons)),
    }


def _subject_list(subjects: list[str]) -> str:
    if not subjects:
        return ""
    if len(subjects) == 1:
        return subjects[0]
    if len(subjects) == 2:
        return f"{subjects[0]} and {subjects[1]}"
    return ", ".join(subjects[:-1]) + f" and {subjects[-1]}"


def _format_number(value: Any) -> str:
    decimal = as_decimal(value)
    if decimal is None:
        return str(value)
    if decimal == decimal.to_integral_value():
        return str(decimal.quantize(1))
    return format(decimal.normalize(), "f")


def _entry(
    rule_id: str,
    *,
    required: Any,
    found: Any,
    status: str,
    effect: str = "none",
    passed: bool | None = None,
    reason_en: str = "",
    reason_ta: str = "",
    **extra: Any,
) -> dict[str, Any]:
    if passed is None:
        passed = status in ("pass", "skipped")
    entry = {
        "rule_id": rule_id,
        "required": required,
        "found": found,
        "status": status,
        "passed": bool(passed),
        "effect": effect,
        "reason_en": reason_en,
        "reason_ta": reason_ta,
    }
    entry.update(extra)
    return entry


def _document_class_level(kind: str) -> int | None:
    if kind == DocumentKind.marksheet.value:
        return 12
    level = (
        rules()
        .get("documents", {})
        .get("kinds", {})
        .get(kind, {})
        .get("class_level")
    )
    try:
        return int(level) if level is not None else None
    except (TypeError, ValueError):
        return None


def _parse_qualifying_class(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        level = value
    else:
        match = re.search(r"\d+", str(value or ""))
        if not match:
            return None
        level = int(match.group())
    return level if 1 <= level <= 12 else None


def _load_qualifying_ocr_rows(
    db: Session, application: Application, level: int | None
) -> list[ExtractedMark]:
    if level is None:
        return []
    document_ids = [
        document.id
        for document in getattr(application, "documents", []) or []
        if getattr(document, "id", None) is not None
        and _document_class_level(document.kind) == level
    ]
    if not document_ids:
        return []
    try:
        db.flush()
        return list(
            db.scalars(
                select(ExtractedMark)
                .where(
                    ExtractedMark.application_id == application.id,
                    ExtractedMark.document_id.in_(document_ids),
                )
                .order_by(ExtractedMark.id)
            )
        )
    except Exception:  # noqa: BLE001 - decision evaluation must stay deterministic
        return []


def _ocr_row_subject(row: Any) -> str:
    corrected = getattr(row, "corrected_subject", None)
    if isinstance(corrected, str) and corrected.strip():
        return corrected.strip()
    norm = getattr(row, "subject_norm", None)
    if isinstance(norm, str) and norm.strip():
        return norm.strip()
    raw = getattr(row, "subject_raw", None)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return str(raw or "")


def _subject_key(label: Any) -> str:
    text = str(label or "").strip()
    if not text:
        return ""
    return canonical_subject_key(text) or text.lower()


def _ocr_row_key(row: Any) -> str:
    return _subject_key(_ocr_row_subject(row))


def _has_extra_ocr_rows(entered_subjects: list[str], ocr_rows: list[Any]) -> bool:
    entered_keys = {_subject_key(subject) for subject in entered_subjects}
    entered_keys.discard("")
    for row in ocr_rows:
        key = _ocr_row_key(row)
        if key and key not in entered_keys:
            return True
    return False


def _existing_review(db: Session, application: Application) -> ReviewItem | None:
    existing = getattr(application, "review_item", None)
    if existing is not None:
        return existing
    try:
        return db.scalar(
            select(ReviewItem).where(ReviewItem.application_id == application.id)
        )
    except Exception:  # noqa: BLE001
        return None


def _close_active_review(
    existing: ReviewItem | None,
    status: str,
    comment: str,
    now: datetime,
) -> None:
    if existing is None:
        return
    if existing.status not in (
        ReviewStatus.open.value,
        ReviewStatus.in_review.value,
    ):
        return
    existing.status = status
    existing.decision_comment = comment
    existing.decided_at = now


def _identity_status(checks: list[Any]) -> tuple[str, str]:
    included = [
        check
        for check in checks
        if check.category == "identity"
        and check.field != "QR code"
        and not (
            isinstance(getattr(check, "meta", None), dict)
            and check.meta.get("admin_only")
        )
    ]
    if not included:
        return "pending", "No identity checks were available."
    failing = [
        check
        for check in included
        if check.result not in (Result.match.value, Result.pass_.value)
        or check.severity in (Severity.critical.value, Severity.warning.value)
    ]
    if failing:
        fields = ", ".join(
            dict.fromkeys(str(check.field or "Identity") for check in failing)
        )
        return "fail", f"Identity checks need review: {fields}."
    return "pass", f"All {len(included)} identity checks passed."


def _photo_status(checks: list[Any]) -> tuple[str, str]:
    included = [
        check
        for check in checks
        if check.category == "photo"
        and not (
            isinstance(getattr(check, "meta", None), dict)
            and check.meta.get("admin_only")
        )
    ]
    if not included:
        return "pending", "No photograph checks were available."
    failing = [
        check
        for check in included
        if check.result != Result.pass_.value
        or check.severity in (Severity.critical.value, Severity.warning.value)
    ]
    if failing:
        fields = ", ".join(
            dict.fromkeys(str(check.field or "Photograph") for check in failing)
        )
        return "fail", f"Photograph checks did not pass: {fields}."
    return "pass", f"All {len(included)} photograph checks passed."


def _income_status(checks: list[Any], limit: Any) -> tuple[str, Any, str]:
    limit_text = _format_number(limit)
    income_checks = [
        check
        for check in checks
        if check.category == "document" and check.field == "Annual income"
    ]
    income_document_present = any(
        isinstance(getattr(check, "meta", None), Mapping)
        and check.meta.get("kind") == DocumentKind.income_certificate.value
        for check in checks
    )
    if not income_checks:
        if income_document_present:
            return (
                "pending",
                "Unreadable income certificate",
                "The annual income could not be verified from the certificate; a reviewer must check.",
            )
        return (
            "pass",
            "No income certificate provided",
            "No income certificate was provided; the income limit rule passed.",
        )
    failing = [check for check in income_checks if check.result == Result.fail.value]
    if failing:
        found = failing[0].uploaded_value or "Above limit"
        return (
            "fail",
            found,
            f"Income certificate records {found}, above the INR {limit_text} limit; a reviewer must check.",
        )
    passing = [check for check in income_checks if check.result == Result.pass_.value]
    if len(passing) == len(income_checks):
        found = passing[0].uploaded_value or f"Within INR {limit_text}"
        return (
            "pass",
            found,
            f"Income certificate records {found}, within the INR {limit_text} limit.",
        )
    return (
        "pending",
        "Unreadable income certificate",
        "The annual income could not be verified from the certificate; a reviewer must check.",
    )


def evaluate_decision(
    db: Session,
    application: Application,
    run: ValidationRun,
    checks: list[Any],
    reasons: list[str],
    *,
    settings_version: int | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate every deterministic rule and return the complete decision."""

    if settings is None or settings_version is None:
        loaded_version, loaded_settings = effective_settings(db)
        settings_version = settings_version if settings_version is not None else loaded_version
        settings = settings if settings is not None else loaded_settings
    settings = dict(settings)
    checks = list(checks or [])
    entered_labels = [str(reason) for reason in (reasons or [])]
    trace: list[dict[str, Any]] = []

    level = _parse_qualifying_class(settings.get("qualifying_class"))
    record = application.class_record(level) if level is not None else None
    entered_marks = list(record.marks) if record is not None else []
    entered_subjects = [str(mark.subject) for mark in entered_marks]
    ocr_rows = _load_qualifying_ocr_rows(db, application, level)

    # 1. qualifying_class
    if level is None:
        trace.append(
            _entry(
                "qualifying_class",
                required=str(settings.get("qualifying_class") or "configured qualifying class"),
                found="unreadable",
                status="pending",
                passed=False,
                effect="pending_admin_review",
                reason_en="The configured qualifying class could not be read.",
                reason_ta="கட்டமைக்கப்பட்ட தகுதி வகுப்பைப் படிக்க முடியவில்லை.",
            )
        )
        qualifying_ok = False
    elif record is None or not entered_marks:
        trace.append(
            _entry(
                "qualifying_class",
                required=f"Class {level} record with marks",
                found="missing",
                status="pending",
                passed=False,
                effect="pending_admin_review",
                reason_en=f"No Class {level} record with marks was found.",
                reason_ta=f"மதிப்பெண்களுடன் Class {level} பதிவு கிடைக்கவில்லை.",
            )
        )
        qualifying_ok = False
    else:
        trace.append(
            _entry(
                "qualifying_class",
                required=f"Class {level} record with marks",
                found=f"Class {level} with {len(entered_marks)} subjects",
                status="pass",
                reason_en="The qualifying class record is present.",
                reason_ta="தகுதி வகுப்புப் பதிவு உள்ளது.",
            )
        )
        qualifying_ok = True

    # 2. academic_group
    ocr_subjects = [_ocr_row_subject(row) for row in ocr_rows]
    all_subjects = list(dict.fromkeys([*entered_subjects, *ocr_subjects]))
    group = detect_academic_group(all_subjects)
    if group == UNCLASSIFIED:
        trace.append(
            _entry(
                "academic_group",
                required="A recognised academic group",
                found=group if all_subjects else "no subjects",
                status="pending",
                passed=False,
                effect="pending_admin_review",
                reason_en="The academic group could not be determined from the subjects.",
                reason_ta="பாடங்களின் அடிப்படையில் கல்விப் பிரிவைத் தீர்மானிக்க முடியவில்லை.",
            )
        )
        group_ok = False
    else:
        trace.append(
            _entry(
                "academic_group",
                required="A recognised academic group",
                found=group,
                status="pass",
                reason_en=f"Academic group detected: {group}.",
                reason_ta=f"கல்விப் பிரிவு கண்டறியப்பட்டது: {group}.",
            )
        )
        group_ok = True

    # 3. marks_verification
    try:
        verification = verify_marks(
            entered_marks,
            ocr_rows,
            confidence_threshold=float(settings.get("ocr_confidence_threshold", 0)),
        )
    except Exception:  # noqa: BLE001
        verification = verify_marks(entered_marks, [], confidence_threshold=100.0)
    mismatch_subjects: list[str] = []
    mismatch_keys: set[str] = set()

    def add_mismatch(name: str) -> None:
        key = _subject_key(name)
        if name and key not in mismatch_keys:
            mismatch_keys.add(key)
            mismatch_subjects.append(name)

    for subject in verification.mismatched_subjects:
        add_mismatch(subject)
    for check in checks:
        if (
            check.category == "mark"
            and check.result == Result.mismatch.value
            and check.severity == Severity.critical.value
        ):
            add_mismatch(str(check.subject_norm or check.field or "Subject"))
    extra_ocr = _has_extra_ocr_rows(entered_subjects, ocr_rows)

    mismatch_text = _subject_list(mismatch_subjects)
    if mismatch_subjects:
        trace.append(
            _entry(
                "marks_verification",
                required="Entered marks match the mark sheet at or above the configured threshold",
                found=f"mismatch: {mismatch_text}",
                status="mismatch",
                passed=False,
                effect="correction_required",
                reason_en=f"Entered marks differ from the mark sheet for {mismatch_text}.",
                reason_ta=f"உள்ளிடப்பட்ட மதிப்பெண்கள் {mismatch_text} பாடத்திற்கு மதிப்பெண் பட்டியலுடன் பொருந்தவில்லை.",
            )
        )
        marks_ok = False
    elif verification.low_confidence_subjects:
        names = _subject_list(list(verification.low_confidence_subjects))
        trace.append(
            _entry(
                "marks_verification",
                required="Entered marks match the mark sheet at or above the configured threshold",
                found=f"low_confidence: {names}",
                status="low_confidence",
                passed=False,
                effect="pending_admin_review",
                reason_en=f"Some marks could not be read confidently enough to verify: {names}.",
                reason_ta=f"சில மதிப்பெண்களை நம்பகமாகப் படிக்க முடியவில்லை: {names}.",
            )
        )
        marks_ok = False
    elif verification.missing_subjects or not verification.subjects:
        names = _subject_list(list(verification.missing_subjects))
        found = f"Missing mark sheet entries: {names}" if names else "No marks to verify"
        trace.append(
            _entry(
                "marks_verification",
                required="Entered marks match the mark sheet at or above the configured threshold",
                found=found,
                status="missing",
                passed=False,
                effect="pending_admin_review",
                reason_en=(
                    f"Some entered subjects were not found on the mark sheet: {names}."
                    if names
                    else "There were no entered marks to verify."
                ),
                reason_ta=(
                    f"சில பாடங்கள் மதிப்பெண் பட்டியலில் காணப்படவில்லை: {names}."
                    if names
                    else "சரிபார்க்க உள்ளிடப்பட்ட மதிப்பெண்கள் இல்லை."
                ),
            )
        )
        marks_ok = False
    elif extra_ocr:
        trace.append(
            _entry(
                "marks_verification",
                required="Entered marks match the mark sheet at or above the configured threshold",
                found="The mark sheet has subjects not entered on the application.",
                status="pending",
                passed=False,
                effect="pending_admin_review",
                reason_en="The mark sheet has subjects not entered on the application.",
                reason_ta="விண்ணப்பத்தில் உள்ளிடாத பாடங்கள் மதிப்பெண் பட்டியலில் உள்ளன.",
            )
        )
        marks_ok = False
    else:
        trace.append(
            _entry(
                "marks_verification",
                required="Entered marks match the mark sheet at or above the configured threshold",
                found=f"{len(verification.verified)} subjects verified",
                status="pass",
                reason_en="All entered marks match the mark sheet at the configured threshold.",
                reason_ta="உள்ளிடப்பட்ட அனைத்து மதிப்பெண்களும் மதிப்பெண் பட்டியலுடன் பொருந்துகின்றன.",
            )
        )
        marks_ok = True

    # 4. minimum_percentage
    percentage_result = calculate_percentage(entered_marks)
    minimum_value = settings.get("minimum_percentage")
    minimum_text = _format_number(minimum_value)
    percentage_fail_clear = False
    if not percentage_result.is_complete:
        trace.append(
            _entry(
                "minimum_percentage",
                required=f"At least {minimum_text}%",
                found="Incomplete",
                status="pending",
                passed=False,
                effect="pending_admin_review",
                reason_en="The qualifying class percentage could not be calculated from the entered marks.",
                reason_ta="உள்ளிடப்பட்ட மதிப்பெண்களிலிருந்து தகுதி வகுப்பு சதவீதத்தைக் கணக்கிட முடியவில்லை.",
            )
        )
        percentage_ok = False
    elif meets_minimum_percentage(percentage_result, minimum_value):
        display = percentage_result.display or ""
        trace.append(
            _entry(
                "minimum_percentage",
                required=f"At least {minimum_text}%",
                found=f"{display}%",
                status="pass",
                reason_en=f"Qualifying class percentage {display}% meets the minimum of {minimum_text}%.",
                reason_ta=f"தகுதி வகுப்பு சதவீதம் {display}% குறைந்தபட்சமான {minimum_text}% ஐ எட்டுகிறது.",
            )
        )
        percentage_ok = True
    else:
        display = percentage_result.display or ""
        percentage_fail_clear = bool(verification.all_verified and not extra_ocr)
        trace.append(
            _entry(
                "minimum_percentage",
                required=f"At least {minimum_text}%",
                found=f"{display}%",
                status="fail",
                passed=False,
                effect="reject" if percentage_fail_clear else "pending_admin_review",
                reason_en=f"Qualifying class percentage {display}% is below the minimum of {minimum_text}%.",
                reason_ta=f"தகுதி வகுப்பு சதவீதம் {display}% குறைந்தபட்சமான {minimum_text}% ஐ விட குறைவாக உள்ளது.",
            )
        )
        percentage_ok = False

    # 5. mandatory_subjects
    try:
        mandatory = check_mandatory_subjects(
            all_subjects,
            settings.get("mandatory_subjects") or [],
            academic_group=group,
            course=None,
        )
    except Exception:  # noqa: BLE001
        mandatory = None
    if mandatory is None:
        trace.append(
            _entry(
                "mandatory_subjects",
                required="All applicable mandatory subjects present",
                found="unable to check",
                status="pending",
                passed=False,
                effect="pending_admin_review",
                reason_en="The mandatory subject rules could not be checked.",
                reason_ta="கட்டாயப் பாட விதிகளைச் சரிபார்க்க முடியவில்லை.",
            )
        )
        mandatory_ok = False
        confirmed_missing: tuple[Any, ...] = ()
    elif not mandatory.checks:
        trace.append(
            _entry(
                "mandatory_subjects",
                required="All applicable mandatory subjects present",
                found="No applicable mandatory subjects",
                status="pass",
                reason_en="No mandatory subject rules apply to this application.",
                reason_ta="இந்த விண்ணப்பத்திற்கு கட்டாயப் பாட விதிகள் எதுவும் பொருந்தாது.",
            )
        )
        mandatory_ok = True
        confirmed_missing = ()
    elif mandatory.all_present:
        trace.append(
            _entry(
                "mandatory_subjects",
                required="All applicable mandatory subjects present",
                found="All present",
                status="pass",
                reason_en=f"All mandatory subjects for {group} are present.",
                reason_ta=f"{group} பிரிவிற்கான அனைத்து கட்டாயப் பாடங்களும் உள்ளன.",
            )
        )
        mandatory_ok = True
        confirmed_missing = ()
    else:
        confirmed_missing = tuple(mandatory.confirmed_missing)
        missing_names = _subject_list(list(mandatory.missing_subjects))
        if confirmed_missing:
            confirmed_names = _subject_list(
                [item.subject for item in confirmed_missing]
            )
            trace.append(
                _entry(
                    "mandatory_subjects",
                    required="All applicable mandatory subjects present",
                    found=f"Missing: {missing_names}",
                    status="missing",
                    passed=False,
                    effect="reject",
                    reason_en=f"Officially confirmed mandatory subject missing: {confirmed_names}.",
                    reason_ta=f"அதிகாரப்பூர்வமாக உறுதிப்படுத்தப்பட்ட கட்டாயப் பாடம் இல்லை: {confirmed_names}.",
                )
            )
        else:
            unconfirmed_names = _subject_list(
                [item.subject for item in mandatory.unconfirmed_missing]
            )
            trace.append(
                _entry(
                    "mandatory_subjects",
                    required="All applicable mandatory subjects present",
                    found=f"Missing: {unconfirmed_names}",
                    status="missing",
                    passed=False,
                    effect="pending_admin_review",
                    reason_en=f"Sample mandatory subject rule is missing a subject: {unconfirmed_names}. A reviewer must confirm.",
                    reason_ta=f"மாதிரி கட்டாயப் பாட விதியில் பாடம் இல்லை: {unconfirmed_names}. மதிப்பாய்வாளர் உறுதிப்படுத்த வேண்டும்.",
                )
            )
        mandatory_ok = False

    # 6. course_rules
    trace.append(
        _entry(
            "course_rules",
            required="Course-specific mandatory subjects",
            found="Not applicable",
            status="skipped",
            effect="none",
            reason_en="No course is recorded on the application; course-specific rules were skipped.",
            reason_ta="விண்ணப்பத்தில் பாடத்திட்டம் பதிவு செய்யப்படவில்லை; பாடத்திட்ட விதிகள் தவிர்க்கப்பட்டன.",
        )
    )

    # 7. income_limit
    income_limit = settings.get("income_limit")
    income_status, income_found, income_reason = _income_status(checks, income_limit)
    income_ok = income_status == "pass"
    income_effect = "none" if income_ok else "pending_admin_review"
    trace.append(
        _entry(
            "income_limit",
            required=f"Annual income at most INR {_format_number(income_limit)}",
            found=income_found,
            status=income_status,
            passed=income_ok,
            effect=income_effect,
            reason_en=income_reason,
            reason_ta=(
                "வருமானச் சான்றிதழ் வரம்பிற்குள் உள்ளது."
                if income_ok
                else "வருமானச் சான்றிதழை மதிப்பாய்வாளர் சரிபார்க்க வேண்டும்."
            ),
        )
    )

    # 8. identity
    identity_status, identity_reason = _identity_status(checks)
    identity_ok = identity_status == "pass"
    trace.append(
        _entry(
            "identity",
            required="Identity checks present and all matching",
            found=identity_reason,
            status=identity_status,
            passed=identity_ok,
            effect="none" if identity_ok else "pending_admin_review",
            reason_en=identity_reason,
            reason_ta=(
                "அனைத்து அடையாளச் சரிபார்ப்புகளும் பொருந்தின."
                if identity_ok
                else "அடையாளச் சரிபார்ப்புகள் மதிப்பாய்வாளரால் சரிபார்க்கப்பட வேண்டும்."
            ),
        )
    )

    # 9. photo
    photo_status, photo_reason = _photo_status(checks)
    photo_ok = photo_status == "pass"
    trace.append(
        _entry(
            "photo",
            required="Photo checks present and all passing",
            found=photo_reason,
            status=photo_status,
            passed=photo_ok,
            effect="none" if photo_ok else "pending_admin_review",
            reason_en=photo_reason,
            reason_ta=(
                "அனைத்து புகைப்படச் சரிபார்ப்புகளும் நிறைவடைந்தன."
                if photo_ok
                else "புகைப்படச் சரிபார்ப்புகள் மதிப்பாய்வாளரால் சரிபார்க்கப்பட வேண்டும்."
            ),
        )
    )

    # 10. open_findings
    critical_checks = [
        check for check in checks if check.severity == Severity.critical.value
    ]
    warning_checks = [
        check for check in checks if check.severity == Severity.warning.value
    ]
    if not critical_checks and not warning_checks:
        findings_status = "pass"
        findings_reason = "No open critical or warning findings."
        findings_ta = "திறந்த நெருக்கடி அல்லது எச்சரிக்கை கண்டறிதல்கள் இல்லை."
    elif critical_checks:
        findings_status = "fail"
        findings_reason = (
            f"Open findings need review: {len(critical_checks)} critical and "
            f"{len(warning_checks)} warnings."
        )
        findings_ta = "திறந்த கண்டறிதல்களை மதிப்பாய்வாளர் சரிபார்க்க வேண்டும்."
    else:
        findings_status = "pending"
        findings_reason = f"Open warnings need review: {len(warning_checks)} warnings."
        findings_ta = "திறந்த எச்சரிக்கைகளை மதிப்பாய்வாளர் சரிபார்க்க வேண்டும்."
    findings_ok = findings_status == "pass"
    trace.append(
        _entry(
            "open_findings",
            required="No critical or warning findings",
            found=f"{len(critical_checks)} critical, {len(warning_checks)} warnings",
            status=findings_status,
            passed=findings_ok,
            effect="none" if findings_ok else "pending_admin_review",
            reason_en=findings_reason,
            reason_ta=findings_ta,
        )
    )

    # 11. review_triggers
    triggers = collect_review_triggers(db, application, run, checks)
    triggered = bool(triggers.get("routed"))
    trigger_reasons = triggers.get("reasons") or [
        "Additional verification is required."
    ]
    if triggered:
        trace.append(
            _entry(
                "review_triggers",
                required="No review triggers",
                found=", ".join(triggers.get("route_reasons") or []),
                status="triggered",
                passed=False,
                effect="pending_admin_review",
                reason_en="Review triggers: " + "; ".join(trigger_reasons),
                reason_ta="மதிப்பாய்வு தூண்டுதல்கள் கண்டறியப்பட்டன.",
            )
        )
    else:
        trace.append(
            _entry(
                "review_triggers",
                required="No review triggers",
                found="None",
                status="pass",
                reason_en="No review triggers were detected.",
                reason_ta="மதிப்பாய்வு தூண்டுதல்கள் எதுவும் கண்டறியப்படவில்லை.",
            )
        )

    gated = False
    tentative_outcome: str | None = None
    has_mismatch_check = any(
        check.result == Result.mismatch.value for check in checks
    )

    if mismatch_subjects:
        outcome = OUTCOME_CORRECTION
    elif percentage_fail_clear or bool(confirmed_missing):
        tentative_outcome = OUTCOME_REJECTED
        rule_id = "AUTO_REJECT_ENABLED"
        enabled = bool(settings.get("auto_reject_enabled", True))
        if enabled:
            trace.append(
                _entry(
                    rule_id,
                    required="enabled",
                    found="enabled",
                    status="pass",
                    reason_en="Automatic rejection is enabled.",
                    reason_ta="தானியங்கி நிராகரிப்பு இயக்கப்பட்டுள்ளது.",
                )
            )
            outcome = OUTCOME_REJECTED
        else:
            gated = True
            trace.append(
                _entry(
                    rule_id,
                    required="enabled",
                    found="disabled",
                    status="gated",
                    passed=False,
                    effect="pending_admin_review",
                    reason_en=f"Automatic rejection is disabled; tentative outcome {OUTCOME_REJECTED} was sent for manual review.",
                    reason_ta=f"தானியங்கி நிராகரிப்பு முடக்கப்பட்டுள்ளது; {OUTCOME_REJECTED} கைமுறை மதிப்பாய்விற்கு அனுப்பப்பட்டது.",
                    would_be_outcome=OUTCOME_REJECTED,
                )
            )
            outcome = OUTCOME_PENDING
    elif (
        qualifying_ok
        and group_ok
        and marks_ok
        and percentage_ok
        and mandatory_ok
        and income_ok
        and identity_ok
        and photo_ok
        and findings_ok
        and not triggered
    ):
        tentative_outcome = OUTCOME_APPROVED
        rule_id = "AUTO_APPROVE_ENABLED"
        enabled = bool(settings.get("auto_approve_enabled", True))
        if enabled:
            trace.append(
                _entry(
                    rule_id,
                    required="enabled",
                    found="enabled",
                    status="pass",
                    reason_en="Automatic approval is enabled.",
                    reason_ta="தானியங்கி ஒப்புதல் இயக்கப்பட்டுள்ளது.",
                )
            )
            outcome = OUTCOME_APPROVED
        else:
            gated = True
            trace.append(
                _entry(
                    rule_id,
                    required="enabled",
                    found="disabled",
                    status="gated",
                    passed=False,
                    effect="pending_admin_review",
                    reason_en=f"Automatic approval is disabled; tentative outcome {OUTCOME_APPROVED} was sent for manual review.",
                    reason_ta=f"தானியங்கி ஒப்புதல் முடக்கப்பட்டுள்ளது; {OUTCOME_APPROVED} கைமுறை மதிப்பாய்விற்கு அனுப்பப்பட்டது.",
                    would_be_outcome=OUTCOME_APPROVED,
                )
            )
            outcome = OUTCOME_PENDING
    else:
        outcome = OUTCOME_PENDING

    failed_trace_reasons = [
        str(entry.get("reason_en") or "")
        for entry in trace
        if not entry.get("passed") and entry.get("reason_en")
    ]

    appeal_deadline: date | None = None
    if outcome == OUTCOME_CORRECTION:
        correction_en = (
            f"Your application needs a correction for {_subject_list(mismatch_subjects)}."
        )
        correction_ta = (
            f"உங்கள் விண்ணப்பத்திற்கு {_subject_list(mismatch_subjects)} திருத்தம் தேவை."
        )
        reasons_en = [correction_en]
        reasons_ta = [correction_ta]
        public_reason = correction_en
        internal_reason = (
            f"Entered marks differ from the mark sheet for {_subject_list(mismatch_subjects)}."
        )
    elif outcome == OUTCOME_APPROVED:
        reasons_en, reasons_ta, public_reason = outcome_reasons(OUTCOME_APPROVED)
        internal_reason = "Application approved automatically after passing all eligibility rules."
    elif outcome == OUTCOME_REJECTED:
        reasons_en = []
        reasons_ta = []
        admin_reasons: list[str] = []
        if percentage_fail_clear:
            display = percentage_result.display or ""
            reasons_en.append(
                f"Your application was rejected because your qualifying class percentage is {display}%, below the minimum of {minimum_text}%."
            )
            reasons_ta.append(
                f"உங்கள் விண்ணப்பம் நிராகரிக்கப்பட்டது, ஏனெனில் உங்கள் தகுதி வகுப்பு சதவீதம் {display}% ஆனது குறைந்தபட்சமான {minimum_text}% ஐ விட குறைவாக உள்ளது."
            )
            admin_reasons.append(
                f"Qualifying class percentage {display}% is below the minimum of {minimum_text}%."
            )
        if confirmed_missing:
            confirmed_names = _subject_list(
                [item.subject for item in confirmed_missing]
            )
            reasons_en.append(
                f"Your application was rejected because a required subject is missing: {confirmed_names}."
            )
            reasons_ta.append(
                f"உங்கள் விண்ணப்பம் நிராகரிக்கப்பட்டது, ஏனெனில் தேவையான பாடம் இல்லை: {confirmed_names}."
            )
            admin_reasons.append(
                f"Officially confirmed mandatory subject missing: {confirmed_names}."
            )
        public_reason = " ".join(reasons_en)
        internal_reason = "Application rejected automatically: " + " ".join(admin_reasons)
        appeal_deadline = appeal_deadline_for(settings)
    else:  # PENDING ADMIN REVIEW
        public_reason = PENDING_PUBLIC_REASON
        if gated:
            reasons_en = ["Your application needs a manual check."]
            reasons_ta = ["உங்கள் விண்ணப்பத்திற்கு கைமுறை சரிபார்ப்பு தேவை."]
            internal_reason = NON_TRIGGER_PENDING_INTERNAL_REASON
        elif triggered:
            reasons_en = ["Your application needs additional verification."]
            reasons_ta = ["உங்கள் விண்ணப்பத்திற்கு கூடுதல் சரிபார்ப்பு தேவை."]
            internal_reason = "Additional verification required: " + "; ".join(
                trigger_reasons
            )
        else:
            reasons_en = []
            reasons_ta = []
            for entry in trace:
                if entry.get("passed"):
                    continue
                if entry["rule_id"] in ("AUTO_APPROVE_ENABLED", "AUTO_REJECT_ENABLED"):
                    continue
                pair = _MANUAL_CHECK_REASONS.get(entry["rule_id"])
                if pair is None:
                    continue
                if pair[0] not in reasons_en:
                    reasons_en.append(pair[0])
                    reasons_ta.append(pair[1])
            if not reasons_en:
                reasons_en = [_FALLBACK_MANUAL_REASON[0]]
                reasons_ta = [_FALLBACK_MANUAL_REASON[1]]
            internal_reason = NON_TRIGGER_PENDING_INTERNAL_REASON

    review_reasons: list[str] = list(reasons) if reasons else []
    if not triggered or gated:
        review_reasons = list(
            dict.fromkeys([*review_reasons, *failed_trace_reasons])
        )
    elif triggered:
        review_reasons = list(
            dict.fromkeys([*trigger_reasons, *(reasons or [])])
        )
    review_reasons = review_reasons[:20]

    return {
        "outcome": outcome,
        "tentative_outcome": tentative_outcome,
        "rule_trace": redact_value(trace),
        "reasons_en": redact_value(reasons_en),
        "reasons_ta": redact_value(reasons_ta),
        "public_reason": redact_value(public_reason),
        "internal_reason": redact_value(internal_reason),
        "triggered": triggered,
        "triggers": triggers,
        "trigger_reasons": trigger_reasons,
        "mismatch_subjects": list(mismatch_subjects),
        "has_mismatch_check": has_mismatch_check,
        "gated": gated,
        "settings_version": int(settings_version),
        "appeal_deadline": appeal_deadline,
        "review_reasons": redact_value(review_reasons),
        "critical_findings": len(critical_checks),
        "entered_subjects": entered_labels,
    }


def store_decision(
    db: Session,
    application: Application,
    *,
    outcome: str,
    rule_trace: list[dict[str, Any]],
    reasons_en: list[str],
    reasons_ta: list[str],
    settings_version: int,
    run_id: int | None = None,
    decided_by: str = "system",
    comment: str | None = None,
) -> ApplicationDecision:
    """Persist one immutable decision row and attach it to the application."""

    safe_outcome = canonical_outcome(outcome)
    decision = ApplicationDecision(
        application_id=application.id,
        run_id=run_id,
        outcome=safe_outcome,
        rule_trace=redact_value(list(rule_trace or [])),
        reasons_en=redact_value(list(reasons_en or [])),
        reasons_ta=redact_value(list(reasons_ta or [])),
        settings_version=int(settings_version),
        decided_by=decided_by,
        comment=redact_value(comment) if comment is not None else None,
    )
    if hasattr(application, "decisions"):
        application.decisions.append(decision)
    else:  # pragma: no cover - compatibility with lightweight test doubles
        db.add(decision)
    db.flush()
    return decision


def sync_decision(
    db: Session,
    application: Application,
    run: ValidationRun,
    checks: list[Any],
    reasons: list[str],
    *,
    settings_version: int | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate, apply the status/ReviewItem/notification effects and persist."""

    result = evaluate_decision(
        db,
        application,
        run,
        checks,
        reasons,
        settings_version=settings_version,
        settings=settings,
    )
    outcome = result["outcome"]
    existing = _existing_review(db, application)
    now = utcnow()
    status_entry = None
    triggered = bool(result["triggered"])
    gated = bool(result["gated"])
    trigger_reasons = result["trigger_reasons"]

    if outcome == OUTCOME_CORRECTION:
        status_entry = change_status(
            application,
            CanonicalStatus.correction_required,
            None,
            result["internal_reason"][:500],
            public_reason=result["public_reason"],
        )
        _close_active_review(
            existing,
            ReviewStatus.approved.value,
            AUTO_CORRECTION_REVIEW_COMMENT,
            now,
        )
        if status_entry is not None:
            notify_status_change(db, application, history=status_entry)
    elif outcome == OUTCOME_APPROVED:
        status_entry = change_status(
            application,
            CanonicalStatus.approved,
            None,
            result["internal_reason"][:500],
            public_reason=result["public_reason"],
        )
        _close_active_review(
            existing,
            ReviewStatus.approved.value,
            AUTO_APPROVAL_REVIEW_COMMENT,
            now,
        )
        if status_entry is not None:
            notify_status_change(db, application, history=status_entry)
    elif outcome == OUTCOME_REJECTED:
        status_entry = change_status(
            application,
            CanonicalStatus.rejected,
            None,
            result["internal_reason"][:500],
            public_reason=result["public_reason"],
        )
        _close_active_review(
            existing,
            ReviewStatus.rejected.value,
            AUTO_REJECTION_REVIEW_COMMENT,
            now,
        )
        if status_entry is not None:
            notify_status_change(
                db,
                application,
                history=status_entry,
                public_reason=result["public_reason"],
                appeal_deadline=result.get("appeal_deadline"),
            )
    else:
        triggered_flow = triggered and not gated
        internal_reason = (
            "Additional verification required: " + "; ".join(trigger_reasons)
            if triggered_flow
            else NON_TRIGGER_PENDING_INTERNAL_REASON
        )
        status_entry = change_status(
            application,
            CanonicalStatus.pending_admin_review,
            None,
            internal_reason[:500],
            public_reason=PENDING_PUBLIC_REASON,
        )
        if existing is None:
            existing = ReviewItem(
                application_id=application.id,
                status=ReviewStatus.open.value,
            )
            db.add(existing)
            application.review_item = existing
        existing.run_id = run.id if run is not None else None
        existing.status = ReviewStatus.open.value
        existing.reasons = list(result["review_reasons"])[:20]
        existing.priority = (
            20
            if triggered_flow or result["critical_findings"]
            else 50
        )
        existing.decision_comment = None
        existing.decided_by = None
        existing.decided_at = None
        if status_entry is not None:
            notify_status_change(db, application, history=status_entry)
        if triggered_flow:
            events = [NotificationEvent.pending_review]
            if (
                result["triggers"].get("high_band")
                or result["triggers"].get("duplicate")
                or result["triggers"].get("reuse")
            ):
                events.append(NotificationEvent.suspicious_document)
            if (
                result["triggers"].get("qr_mismatch")
                or result["triggers"].get("duplicate")
                or result["triggers"].get("reuse")
            ):
                events.append(NotificationEvent.verification_failure)
            emitted: set[NotificationEvent] = set()
            for event in events:
                if event in emitted:
                    continue
                emitted.add(event)
                notify(event, application, db=db)
            if result["has_mismatch_check"]:
                notify(NotificationEvent.document_mismatch, application, db=db)
        else:
            notify(NotificationEvent.pending_review, application, db=db)
            if result["has_mismatch_check"]:
                notify(NotificationEvent.document_mismatch, application, db=db)

    decision = store_decision(
        db,
        application,
        outcome=outcome,
        rule_trace=result["rule_trace"],
        reasons_en=result["reasons_en"],
        reasons_ta=result["reasons_ta"],
        settings_version=result["settings_version"],
        run_id=getattr(run, "id", None),
        decided_by="system",
        comment=None,
    )
    result["decision"] = decision
    result["public_reason"] = redact_value(result["public_reason"])
    return result


def override_decision(
    db: Session,
    application: Application,
    *,
    outcome: str,
    comment: str,
    admin: Any,
    settings_version: int | None = None,
    settings: dict[str, Any] | None = None,
    request: Any = None,
) -> tuple[ApplicationDecision, dict[str, Any]]:
    """Apply an admin override with mandatory comment, decision row and audit."""

    from app.services.status import canonical_status

    safe_outcome = canonical_outcome(outcome)
    if settings is None or settings_version is None:
        loaded_version, loaded_settings = effective_settings(db)
        settings_version = settings_version if settings_version is not None else loaded_version
        settings = settings if settings is not None else loaded_settings
    safe_comment = str(redact_value(" ".join(str(comment or "").split())))
    reasons_en, reasons_ta, public_reason = outcome_reasons(safe_outcome)
    previous_status = canonical_status(application.status)
    admin_email = str(getattr(admin, "email", "admin"))
    admin_id = getattr(admin, "id", None)
    now = utcnow()

    status_entry = change_status(
        application,
        CanonicalStatus(safe_outcome),
        admin,
        f"Admin override to {safe_outcome}: {safe_comment}",
        public_reason=public_reason,
    )

    latest_run = getattr(application, "latest_run", None)
    decision = store_decision(
        db,
        application,
        outcome=safe_outcome,
        rule_trace=[manual_trace_entry(safe_outcome, comment=safe_comment)],
        reasons_en=reasons_en,
        reasons_ta=reasons_ta,
        settings_version=int(settings_version),
        run_id=getattr(latest_run, "id", None),
        decided_by=admin_email,
        comment=safe_comment,
    )

    existing = _existing_review(db, application)
    if safe_outcome == OUTCOME_APPROVED:
        if existing is not None and existing.status in (
            ReviewStatus.open.value,
            ReviewStatus.in_review.value,
        ):
            existing.status = ReviewStatus.approved.value
            existing.decision_comment = safe_comment
            existing.decided_by = admin_id
            existing.decided_at = now
            if existing.assigned_to is None:
                existing.assigned_to = admin_id
    elif safe_outcome == OUTCOME_REJECTED:
        if existing is not None and existing.status in (
            ReviewStatus.open.value,
            ReviewStatus.in_review.value,
        ):
            existing.status = ReviewStatus.rejected.value
            existing.decision_comment = safe_comment
            existing.decided_by = admin_id
            existing.decided_at = now
            if existing.assigned_to is None:
                existing.assigned_to = admin_id
    elif safe_outcome == OUTCOME_CORRECTION:
        if existing is not None and existing.status in (
            ReviewStatus.open.value,
            ReviewStatus.in_review.value,
        ):
            existing.status = ReviewStatus.approved.value
            existing.decision_comment = safe_comment
            existing.decided_by = admin_id
            existing.decided_at = now
            if existing.assigned_to is None:
                existing.assigned_to = admin_id
    else:  # PENDING ADMIN REVIEW
        run_id = getattr(latest_run, "id", None)
        if existing is None:
            existing = ReviewItem(
                application_id=application.id,
                run_id=run_id,
                status=ReviewStatus.open.value,
                priority=50,
                reasons=redact_value([f"Admin override: {safe_comment}"]),
            )
            db.add(existing)
            application.review_item = existing
        else:
            existing.run_id = run_id if run_id is not None else existing.run_id
            existing.status = ReviewStatus.open.value
            existing.reasons = redact_value([f"Admin override: {safe_comment}"])
            existing.decision_comment = None
            existing.decided_by = None
            existing.decided_at = None

    write_audit(
        db,
        action="decision.overridden",
        entity_type="application_decision",
        entity_id=decision.id,
        application_id=application.id,
        actor_id=admin_id,
        actor_email=admin_email,
        detail={
            "reference": application.reference,
            "previous_status": previous_status,
            "outcome": safe_outcome,
            "comment": safe_comment,
            "settings_version": int(settings_version),
        },
        request=request,
    )

    if status_entry is not None:
        deadline = (
            appeal_deadline_for(settings)
            if safe_outcome == OUTCOME_REJECTED
            else None
        )
        notify_status_change(
            db,
            application,
            history=status_entry,
            public_reason=public_reason,
            appeal_deadline=deadline,
        )
    return decision, {
        "previous_status": previous_status,
        "reasons_en": reasons_en,
        "reasons_ta": reasons_ta,
    }
