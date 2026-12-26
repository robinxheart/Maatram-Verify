"""Deterministic verification of entered marks against OCR marks."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.core.config import rules
from app.validators.eligibility._common import (
    as_decimal,
    canonical_subject_key,
    field_value,
    iter_items,
    subject_label,
)

VERIFIED = "verified"
MISMATCHED = "mismatched"
LOW_CONFIDENCE = "low_confidence"
MISSING = "missing"


@dataclass(frozen=True, slots=True)
class SubjectVerification:
    subject: str
    status: str
    entered_marks: Decimal | None = None
    ocr_marks: Decimal | None = None
    raw_ocr_marks: Decimal | None = None
    confidence: float | None = None
    corrected: bool = False

    @property
    def is_verified(self) -> bool:
        return self.status == VERIFIED


@dataclass(frozen=True, slots=True)
class MarksVerificationResult:
    subjects: tuple[SubjectVerification, ...]
    confidence_threshold: float

    def _by_status(self, status: str) -> tuple[SubjectVerification, ...]:
        return tuple(item for item in self.subjects if item.status == status)

    @property
    def verified(self) -> tuple[SubjectVerification, ...]:
        return self._by_status(VERIFIED)

    @property
    def mismatched(self) -> tuple[SubjectVerification, ...]:
        return self._by_status(MISMATCHED)

    @property
    def low_confidence(self) -> tuple[SubjectVerification, ...]:
        return self._by_status(LOW_CONFIDENCE)

    @property
    def missing(self) -> tuple[SubjectVerification, ...]:
        return self._by_status(MISSING)

    @property
    def verified_subjects(self) -> tuple[str, ...]:
        return tuple(item.subject for item in self.verified)

    @property
    def mismatched_subjects(self) -> tuple[str, ...]:
        return tuple(item.subject for item in self.mismatched)

    @property
    def low_confidence_subjects(self) -> tuple[str, ...]:
        return tuple(item.subject for item in self.low_confidence)

    @property
    def missing_subjects(self) -> tuple[str, ...]:
        return tuple(item.subject for item in self.missing)

    @property
    def all_verified(self) -> bool:
        return bool(self.subjects) and all(
            item.status == VERIFIED for item in self.subjects
        )

    @property
    def requires_correction(self) -> bool:
        return bool(self.mismatched)

    @property
    def requires_review(self) -> bool:
        return bool(self.low_confidence or self.missing)


@dataclass(frozen=True, slots=True)
class _OcrRow:
    key: str
    marks: Decimal | None
    raw_marks: Decimal | None
    confidence: float | None
    corrected: bool


def _confidence(value: Any) -> float | None:
    decimal = as_decimal(value)
    return float(decimal) if decimal is not None else None


def _parse_ocr_rows(rows: Any) -> list[_OcrRow]:
    parsed: list[_OcrRow] = []
    for row in iter_items(rows):
        corrected_subject = field_value(row, "corrected_subject")
        has_corrected_subject = (
            isinstance(corrected_subject, str) and bool(corrected_subject.strip())
        )
        subject_norm = field_value(row, "subject_norm")
        if has_corrected_subject:
            subject_for_key = str(corrected_subject).strip()
        elif isinstance(subject_norm, str) and subject_norm.strip():
            subject_for_key = subject_norm.strip()
        else:
            subject_for_key = subject_label(row)

        raw_marks = as_decimal(
            field_value(row, "marks_obtained", "marks", "value")
        )
        corrected_marks_value = field_value(row, "corrected_marks")
        if corrected_marks_value is not None:
            marks = as_decimal(corrected_marks_value)
            corrected = True
        else:
            marks = raw_marks
            corrected = has_corrected_subject
        parsed.append(
            _OcrRow(
                key=canonical_subject_key(subject_for_key),
                marks=marks,
                raw_marks=raw_marks,
                confidence=_confidence(field_value(row, "confidence")),
                corrected=corrected,
            )
        )
    return parsed


def verify_marks(
    entered_marks: Any,
    ocr_marks: Any,
    *,
    confidence_threshold: float | None = None,
) -> MarksVerificationResult:
    """Verify each entered subject against its OCR row.

    A subject is ``verified`` only when OCR confidence is at or above the
    configured threshold and the effective OCR value (an admin correction when
    present, otherwise the OCR value) equals the entered mark. Otherwise the
    subject is reported as ``low_confidence``, ``mismatched`` or ``missing``.
    """

    if confidence_threshold is None:
        threshold = float(rules()["ocr"]["low_confidence"])
    else:
        threshold = float(confidence_threshold)

    buckets: dict[str, list[_OcrRow]] = {}
    for row in _parse_ocr_rows(ocr_marks):
        if row.key:
            buckets.setdefault(row.key, []).append(row)

    results: list[SubjectVerification] = []
    for index, entered in enumerate(iter_items(entered_marks)):
        subject = subject_label(entered) or f"row {index + 1}"
        entered_value = as_decimal(
            field_value(entered, "marks_obtained", "marks", "value")
        )
        key = canonical_subject_key(subject)
        matches = buckets.get(key, []) if key else []
        if not matches:
            results.append(
                SubjectVerification(
                    subject=subject,
                    status=MISSING,
                    entered_marks=entered_value,
                )
            )
            continue

        candidate = max(
            matches,
            key=lambda row: row.confidence if row.confidence is not None else -1.0,
        )
        confidence = candidate.confidence
        effective_confidence = confidence if confidence is not None else 0.0
        if effective_confidence < threshold:
            status = LOW_CONFIDENCE
        elif entered_value is None or candidate.marks is None:
            status = MISSING
        elif candidate.marks == entered_value:
            status = VERIFIED
        else:
            status = MISMATCHED

        results.append(
            SubjectVerification(
                subject=subject,
                status=status,
                entered_marks=entered_value,
                ocr_marks=candidate.marks,
                raw_ocr_marks=candidate.raw_marks,
                confidence=confidence,
                corrected=candidate.corrected,
            )
        )

    return MarksVerificationResult(
        subjects=tuple(results), confidence_threshold=threshold
    )
