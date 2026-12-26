from __future__ import annotations

from enum import Enum


class Role(str, Enum):
    student = "student"
    admin = "admin"


class ApplicationStatus(str, Enum):
    """Legacy stored values kept readable; new writes use ``CanonicalStatus``."""

    draft = "draft"
    submitted = "submitted"
    processing = "processing"
    needs_review = "needs_review"
    verified = "verified"
    approved = "approved"
    rejected = "rejected"


class CanonicalStatus(str, Enum):
    submitted = "SUBMITTED"
    processing = "PROCESSING"
    verified = "VERIFIED"
    approved = "APPROVED"
    rejected = "REJECTED"
    correction_required = "CORRECTION REQUIRED"
    reverification_pending = "REVERIFICATION PENDING"
    pending_admin_review = "PENDING ADMIN REVIEW"
    appeal_pending = "APPEAL PENDING"


class AppealStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class DocumentKind(str, Enum):
    # Specific kinds introduced with multi-document verification.
    marksheet_10 = "marksheet_10"
    marksheet_11 = "marksheet_11"
    marksheet_12 = "marksheet_12"
    aadhaar = "aadhaar"
    income_certificate = "income_certificate"
    community_certificate = "community_certificate"
    first_graduate_certificate = "first_graduate_certificate"
    photo = "photo"
    # Legacy aliases kept so pre-Phase-2 records and clients still resolve.
    marksheet = "marksheet"
    other = "other"

    @classmethod
    def supported(cls) -> set[str]:
        return {
            "marksheet_10",
            "marksheet_11",
            "marksheet_12",
            "aadhaar",
            "income_certificate",
            "community_certificate",
            "first_graduate_certificate",
            "photo",
        }

    @classmethod
    def normalise(cls, value: str) -> str | None:
        """Map a client-supplied kind to a supported kind.

        The old generic ``marksheet`` always meant the Class 12 statement,
        because that was the only academic sheet the first release accepted.
        """

        cleaned = (value or "").strip().lower()
        if cleaned == cls.marksheet.value:
            return cls.marksheet_12.value
        return cleaned if cleaned in cls.supported() else None


class RunStatus(str, Enum):
    pending = "pending"
    running = "running"
    completed = "completed"
    failed = "failed"


class Result(str, Enum):
    match = "match"
    mismatch = "mismatch"
    pass_ = "pass"
    fail = "fail"
    pending = "pending"
    missing_upload = "missing_upload"
    missing_entry = "missing_entry"
    skipped = "skipped"


class FindingCategory(str, Enum):
    mark = "mark"
    completeness = "completeness"
    document = "document"
    photo = "photo"
    identity = "identity"
    duplicate = "duplicate"
    format = "format"
    ocr = "ocr"


class ReviewStatus(str, Enum):
    open = "open"
    in_review = "in_review"
    approved = "approved"
    rejected = "rejected"


class Severity(str, Enum):
    info = "info"
    warning = "warning"
    critical = "critical"


class NotificationEvent(str, Enum):
    # Student events.
    submitted = "submitted"
    verification_progress = "verification_progress"
    approved = "approved"
    rejected = "rejected"
    document_mismatch = "document_mismatch"
    correction_requested = "correction_requested"
    appeal_received = "appeal_received"
    appeal_decision = "appeal_decision"
    # Admin events.
    new_application = "new_application"
    suspicious_document = "suspicious_document"
    verification_failure = "verification_failure"
    pending_review = "pending_review"
    new_appeal = "new_appeal"


STUDENT_NOTIFICATION_EVENTS: frozenset[NotificationEvent] = frozenset(
    {
        NotificationEvent.submitted,
        NotificationEvent.verification_progress,
        NotificationEvent.approved,
        NotificationEvent.rejected,
        NotificationEvent.document_mismatch,
        NotificationEvent.correction_requested,
        NotificationEvent.appeal_received,
        NotificationEvent.appeal_decision,
    }
)

ADMIN_NOTIFICATION_EVENTS: frozenset[NotificationEvent] = frozenset(
    {
        NotificationEvent.new_application,
        NotificationEvent.suspicious_document,
        NotificationEvent.verification_failure,
        NotificationEvent.pending_review,
        NotificationEvent.new_appeal,
    }
)


class NotificationChannel(str, Enum):
    in_app = "in_app"
    email = "email"
    sms = "sms"
    whatsapp = "whatsapp"


class NotificationOutboxStatus(str, Enum):
    queued = "queued"
    sent = "sent"
    failed = "failed"
    skipped = "skipped"
