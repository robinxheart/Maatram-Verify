"""Import every model so SQLAlchemy's registry resolves relationships."""

from app.models.access_log import DocumentAccessLog
from app.models.accuracy import AccuracyRun
from app.models.appeal import Appeal
from app.models.application import Application, EducationRecord, EnteredMark
from app.models.base import Base
from app.models.decision import ApplicationDecision
from app.models.document import (
    AadhaarRecord,
    Document,
    DocumentAuthenticity,
    DocumentQrResult,
    DocumentReuseHash,
    ExtractedMark,
    OcrResult,
)
from app.models.notification import (
    Notification,
    NotificationOutbox,
    UserNotificationPreferences,
)
from app.models.review import AuditLog, ReviewItem
from app.models.settings import AppSettings, SettingsVersion
from app.models.status_history import ApplicationStatusHistory
from app.models.user import User
from app.models.validation import Finding, ValidationRun

__all__ = [
    "AccuracyRun",
    "AppSettings",
    "Appeal",
    "Application",
    "ApplicationDecision",
    "ApplicationStatusHistory",
    "AuditLog",
    "Base",
    "Document",
    "DocumentAccessLog",
    "DocumentAuthenticity",
    "DocumentQrResult",
    "DocumentReuseHash",
    "EducationRecord",
    "EnteredMark",
    "ExtractedMark",
    "Finding",
    "Notification",
    "NotificationOutbox",
    "OcrResult",
    "ReviewItem",
    "SettingsVersion",
    "User",
    "UserNotificationPreferences",
    "ValidationRun",
]
