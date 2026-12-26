from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.redaction import redact_value, sanitize_student_value
from app.services.status import canonical_status
from app.validators.qr import safe_qr_fields


class _OutputModel(BaseModel):
    """Base for response schemas: never echo a full Aadhaar-shaped number."""

    @field_validator("*", mode="after")
    @classmethod
    def _redact_aadhaar_shaped_values(cls, value: Any) -> Any:
        if isinstance(value, (str, dict, list, tuple)):
            return redact_value(value)
        return value


class EnteredMarkIn(BaseModel):
    subject: str = Field(min_length=1, max_length=120)
    marks_obtained: float = Field(ge=0, le=1000)
    max_marks: float | None = Field(default=None, gt=0, le=1000)
    grade: str | None = Field(default=None, max_length=12)

    @field_validator("subject")
    @classmethod
    def tidy_subject(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("subject is required")
        return cleaned

    @field_validator("marks_obtained")
    @classmethod
    def finite_marks(cls, value: float) -> float:
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("marks must be a finite number")
        return value


class EducationRecordIn(BaseModel):
    register_number: str = Field(min_length=2, max_length=64)
    exam_year: int = Field(ge=1990, le=2100)
    board: str = Field(default="", max_length=160)
    marks: list[EnteredMarkIn] = Field(min_length=1, max_length=30)

    @field_validator("register_number")
    @classmethod
    def tidy_register(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("register number is required")
        return cleaned.upper()

    @field_validator("board")
    @classmethod
    def tidy_board(cls, value: str) -> str:
        return " ".join(value.split())

    @field_validator("marks")
    @classmethod
    def unique_subjects(cls, value: list[EnteredMarkIn]) -> list[EnteredMarkIn]:
        seen = {mark.subject.strip().lower() for mark in value}
        if len(seen) != len(value):
            raise ValueError("a subject is entered twice")
        return value


class ApplicationCreate(BaseModel):
    applicant_name: str = Field(min_length=2, max_length=160)
    date_of_birth: date
    father_name: str = Field(min_length=2, max_length=160)
    mother_name: str = Field(min_length=2, max_length=160)
    phone: str = Field(min_length=6, max_length=24)
    address: str = Field(min_length=5, max_length=500)
    is_orphan: bool = False
    is_first_graduate: bool = False
    class_10: EducationRecordIn
    class_11: EducationRecordIn | None = None
    class_12: EducationRecordIn

    @field_validator("applicant_name", "father_name", "mother_name")
    @classmethod
    def tidy_name(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 2:
            raise ValueError("this field is required")
        return cleaned

    @field_validator("phone")
    @classmethod
    def valid_phone(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        digits = re.sub(r"\D", "", cleaned)
        if not 7 <= len(digits) <= 15:
            raise ValueError("enter a phone number with 7 to 15 digits")
        return cleaned

    @field_validator("address")
    @classmethod
    def tidy_address(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 5:
            raise ValueError("enter the full postal address")
        return cleaned

    @field_validator("date_of_birth")
    @classmethod
    def sensible_birth_date(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("date of birth cannot be in the future")
        if value.year < 1900:
            raise ValueError("enter a valid date of birth")
        return value


class MarkOut(_OutputModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    subject: str
    marks_obtained: float
    max_marks: float | None
    grade: str | None


class EducationSummary(_OutputModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    class_level: int
    register_number: str
    exam_year: int
    board: str


class EducationRecordOut(EducationSummary):
    marks: list[MarkOut] = Field(default_factory=list)


class StudentDocumentOut(_OutputModel):
    """Student allow-list for an attached document."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    kind_label: str
    masked_aadhaar: str | None = None
    original_filename: str
    mime_type: str
    size_bytes: int
    page_count: int
    width: int | None
    height: int | None
    created_at: datetime


class AdminAuthenticityOut(_OutputModel):
    """Admin-only authenticity analysis persisted for one document."""

    model_config = ConfigDict(from_attributes=True)

    score: int
    band: str
    indicators: dict[str, Any] = Field(default_factory=dict)
    config_version: str
    computed_at: datetime | None = None


class AdminQrResultOut(_OutputModel):
    """Admin-only QR verification result persisted for one document."""

    model_config = ConfigDict(from_attributes=True)

    status: str
    status_text: str
    detected: bool
    fields: dict[str, Any] = Field(default_factory=dict)
    qr_last4: str | None = None
    signature_status: str
    signature_status_text: str
    signature_verified: bool
    official_status: str
    official_confirmed: bool
    config_version: str
    checked_at: datetime | None = None

    @field_validator("fields", mode="before")
    @classmethod
    def _safe_fields(cls, value: Any) -> dict[str, Any]:
        return safe_qr_fields(value) if isinstance(value, dict) else {}


class AdminDocumentOut(_OutputModel):
    """Admin view with classifier evidence and duplicate pointers."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    kind_label: str
    classification: dict[str, Any] | None = None
    masked_aadhaar: str | None = None
    original_filename: str
    mime_type: str
    size_bytes: int
    page_count: int
    width: int | None
    height: int | None
    duplicate_of_id: int | None
    created_at: datetime
    authenticity: AdminAuthenticityOut | None = None
    qr_result: AdminQrResultOut | None = None
    duplicates: list[dict[str, Any]] = Field(default_factory=list)
    reuse: list[dict[str, Any]] = Field(default_factory=list)


class StudentUploadResult(_OutputModel):
    document: StudentDocumentOut
    warnings: list[str] = Field(default_factory=list)


class AdminUploadResult(_OutputModel):
    document: AdminDocumentOut
    warnings: list[str] = Field(default_factory=list)


class StudentExtractOut(_OutputModel):
    """Student extracted mark row without OCR confidence."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    document_id: int
    subject_raw: str
    subject_norm: str | None
    marks_obtained: float | None
    max_marks: float | None
    grade: str | None
    page: int
    corrected_subject: str | None
    corrected_marks: float | None


class AdminExtractOut(StudentExtractOut):
    confidence: float


class StudentFindingOut(_OutputModel):
    """Student finding without confidence or internal rule metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    category: str
    field: str
    subject_norm: str | None
    result: str
    entered_value: str | None
    uploaded_value: str | None
    measured_value: str | None
    required_value: str | None
    difference: float | None
    detail: str | None
    severity: str


class AdminFindingOut(StudentFindingOut):
    confidence: float | None
    meta: dict[str, Any] | None = None


class StudentRunOut(_OutputModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    overall: str | None
    summary: dict[str, Any] = Field(default_factory=dict)
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    findings: list[StudentFindingOut] = Field(default_factory=list)

    @field_validator("summary", mode="before")
    @classmethod
    def _safe_summary(cls, value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {}
        cleaned = sanitize_student_value(value)
        return cleaned if isinstance(cleaned, dict) else {}

    @field_validator("findings", mode="before")
    @classmethod
    def _drop_admin_only(cls, value: Any) -> list[Any]:
        if not value:
            return []
        kept: list[Any] = []
        for item in value:
            meta = (
                item.get("meta")
                if isinstance(item, dict)
                else getattr(item, "meta", None)
            )
            if isinstance(meta, dict) and meta.get("admin_only"):
                continue
            kept.append(item)
        return kept


class AdminRunOut(_OutputModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    overall: str | None
    summary: dict[str, Any] = Field(default_factory=dict)
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    findings: list[AdminFindingOut] = Field(default_factory=list)

    @field_validator("summary", mode="before")
    @classmethod
    def _redacted_summary(cls, value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {}
        cleaned = redact_value(value)
        return cleaned if isinstance(cleaned, dict) else {}


class ApplicationOut(_OutputModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reference: str
    applicant_name: str
    date_of_birth: date
    father_name: str
    mother_name: str
    phone: str
    address: str
    is_orphan: bool
    is_first_graduate: bool
    status: str
    created_at: datetime
    submitted_at: datetime | None
    classes: list[EducationSummary] = Field(default_factory=list)

    @field_validator("status", mode="before")
    @classmethod
    def _canonical_status(cls, value: Any) -> str:
        return canonical_status(value)


class StatusHistoryOut(_OutputModel):
    """Student status history row: status, time and a public-safe reason only."""

    status: str
    public_reason: str = ""
    created_at: datetime

    @field_validator("status", mode="before")
    @classmethod
    def _canonical_status(cls, value: Any) -> str:
        return canonical_status(value)


class AdminStatusHistoryOut(_OutputModel):
    """Admin status history row keeps the internal reason and actor details."""

    status: str
    from_status: str | None = None
    changed_by: str = "system"
    role_label: str = "system"
    reason: str = ""
    created_at: datetime

    @field_validator("status", mode="before")
    @classmethod
    def _canonical_status(cls, value: Any) -> str:
        return canonical_status(value)

    @field_validator("from_status", mode="before")
    @classmethod
    def _canonical_from_status(cls, value: Any) -> str | None:
        if value in (None, ""):
            return None
        return canonical_status(value)


class ReviewOut(_OutputModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    priority: int
    reasons: list[str] = Field(default_factory=list)
    run_id: int | None = None
    assigned_to_email: str | None = None
    decision_comment: str | None = None
    decided_by_email: str | None = None
    decided_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class StudentDecisionOut(_OutputModel):
    """Student-safe decision: outcome, neutral reasons and timestamp only."""

    id: int
    outcome: str
    reasons_en: list[str] = Field(default_factory=list)
    reasons_ta: list[str] = Field(default_factory=list)
    created_at: datetime


class AdminDecisionOut(StudentDecisionOut):
    """Admin decision with the full rule trace, actor and settings version."""

    run_id: int | None = None
    rule_trace: list[dict[str, Any]] = Field(default_factory=list)
    settings_version: int
    decided_by: str
    comment: str | None = None


class StudentAppealOut(_OutputModel):
    """Student allow-list view of an appeal, including its deadline."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    application_id: int
    status: str
    reason: str
    deadline: datetime
    document_ids: list[int] = Field(default_factory=list)
    decision_reason: str | None = None
    decided_at: datetime | None = None
    created_at: datetime


class AdminAppealOut(StudentAppealOut):
    """Admin view with application context and decision actor details."""

    application_reference: str | None = None
    applicant_name: str | None = None
    application_status: str | None = None
    rejection_decision_id: int | None = None
    decided_by_id: int | None = None
    decided_by_email: str | None = None
    updated_at: datetime | None = None
    student_id: int | None = None


class StudentApplicationDetail(ApplicationOut):
    """Student detail: no review key, classification, confidence or metadata."""

    education: list[EducationRecordOut] = Field(default_factory=list)
    documents: list[StudentDocumentOut] = Field(default_factory=list)
    latest_run: StudentRunOut | None = None
    extracted_marks: list[StudentExtractOut] = Field(default_factory=list)
    status_history: list[StatusHistoryOut] = Field(default_factory=list)
    decision: StudentDecisionOut | None = None
    decisions: list[StudentDecisionOut] = Field(default_factory=list)
    appeal_deadline: datetime | None = None
    appeal_window_open: bool = False
    appeals: list[StudentAppealOut] = Field(default_factory=list)


class AdminApplicationDetail(ApplicationOut):
    """Admin detail keeps internal review, classifier and verification fields."""

    education: list[EducationRecordOut] = Field(default_factory=list)
    documents: list[AdminDocumentOut] = Field(default_factory=list)
    latest_run: AdminRunOut | None = None
    extracted_marks: list[AdminExtractOut] = Field(default_factory=list)
    review: ReviewOut | None = None
    status_history: list[AdminStatusHistoryOut] = Field(default_factory=list)
    decision: AdminDecisionOut | None = None
    decisions: list[AdminDecisionOut] = Field(default_factory=list)
    appeal_deadline: datetime | None = None
    appeal_window_open: bool = False
    appeals: list[AdminAppealOut] = Field(default_factory=list)


# Backwards-compatible aliases for internal/admin imports.
DocumentOut = AdminDocumentOut
UploadResult = AdminUploadResult
ExtractOut = AdminExtractOut
FindingOut = AdminFindingOut
RunOut = AdminRunOut
ApplicationDetail = AdminApplicationDetail


class StudentAccessEventOut(_OutputModel):
    """Student access history row: action, date/time and a neutral role label."""

    action: str
    created_at: datetime
    role_label: str


class AdminAccessEventOut(_OutputModel):
    """Admin access history row with full actor, document and request fields."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    action: str
    created_at: datetime
    user_id: int | None = None
    user_name: str | None = None
    user_email: str | None = None
    user_role: str | None = None
    document_id: int | None = None
    application_id: int | None = None
    filename: str | None = None
    ip: str | None = None
    user_agent: str | None = None


class StudentAccessHistory(_OutputModel):
    items: list[StudentAccessEventOut] = Field(default_factory=list)
    total: int


class AdminAccessHistory(_OutputModel):
    items: list[AdminAccessEventOut] = Field(default_factory=list)
    total: int


class AdminAccessPage(AdminAccessHistory):
    page: int
    page_size: int


class ApplicationList(_OutputModel):
    items: list[ApplicationOut]
    total: int


class ReviewDecision(BaseModel):
    comment: str = Field(min_length=3, max_length=2000)

    @field_validator("comment")
    @classmethod
    def tidy_comment(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 3:
            raise ValueError("a comment is required for every decision")
        return cleaned


class DecisionOverrideRequest(BaseModel):
    outcome: str = Field(min_length=1, max_length=60)
    comment: str = Field(min_length=3, max_length=2000)

    @field_validator("outcome")
    @classmethod
    def tidy_outcome(cls, value: str) -> str:
        from app.services.decisions import canonical_outcome

        return canonical_outcome(value)

    @field_validator("comment")
    @classmethod
    def tidy_comment(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 3:
            raise ValueError("a comment is required for every decision")
        return cleaned


class MarkCorrection(BaseModel):
    marks_obtained: float = Field(ge=0, le=1000)
    subject: str | None = Field(default=None, max_length=160)


class ApplicationUpdate(BaseModel):
    """Student edits to entered values before a final decision/appeal window."""

    applicant_name: str | None = Field(default=None, min_length=2, max_length=160)
    date_of_birth: date | None = None
    father_name: str | None = Field(default=None, min_length=2, max_length=160)
    mother_name: str | None = Field(default=None, min_length=2, max_length=160)
    phone: str | None = Field(default=None, min_length=6, max_length=24)
    address: str | None = Field(default=None, min_length=5, max_length=500)
    is_orphan: bool | None = None
    is_first_graduate: bool | None = None
    class_10: EducationRecordIn | None = None
    class_11: EducationRecordIn | None = None
    class_12: EducationRecordIn | None = None

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("Supply at least one field to update.")
        return self

    @field_validator("applicant_name", "father_name", "mother_name")
    @classmethod
    def tidy_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        if len(cleaned) < 2:
            raise ValueError("this field is required")
        return cleaned

    @field_validator("phone")
    @classmethod
    def valid_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        digits = re.sub(r"\D", "", cleaned)
        if not 7 <= len(digits) <= 15:
            raise ValueError("enter a phone number with 7 to 15 digits")
        return cleaned

    @field_validator("address")
    @classmethod
    def tidy_address(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        if len(cleaned) < 5:
            raise ValueError("enter the full postal address")
        return cleaned

    @field_validator("date_of_birth")
    @classmethod
    def sensible_birth_date(cls, value: date | None) -> date | None:
        if value is None:
            return None
        if value > date.today():
            raise ValueError("date of birth cannot be in the future")
        if value.year < 1900:
            raise ValueError("enter a valid date of birth")
        return value


class AppealCreate(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)
    document_ids: list[int] = Field(default_factory=list, max_length=20)

    @field_validator("reason")
    @classmethod
    def tidy_reason(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 3:
            raise ValueError("explain why you are appealing")
        return cleaned


class AppealReasonRequest(BaseModel):
    """Mandatory admin reason; accepts either ``reason`` or ``comment``."""

    reason: str | None = Field(default=None, max_length=2000)
    comment: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def tidy_reason(self):
        raw = self.reason if self.reason not in (None, "") else self.comment
        cleaned = " ".join(str(raw or "").split())
        if len(cleaned) < 3:
            raise ValueError("a reason is required for every appeal decision")
        self.reason = cleaned
        return self


class AppealDecideRequest(AppealReasonRequest):
    outcome: str = Field(min_length=1, max_length=30)

    @field_validator("outcome")
    @classmethod
    def tidy_outcome(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned not in {"approved", "rejected"}:
            raise ValueError("outcome must be approved or rejected")
        return cleaned


class ReopenRequest(BaseModel):
    """Mandatory admin comment for reopening a rejected application."""

    comment: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def tidy_comment(self):
        raw = self.comment if self.comment not in (None, "") else self.reason
        cleaned = " ".join(str(raw or "").split())
        if len(cleaned) < 3:
            raise ValueError("a comment is required to reopen an application")
        self.comment = cleaned
        return self
