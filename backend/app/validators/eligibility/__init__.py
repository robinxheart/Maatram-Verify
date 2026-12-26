"""Pure deterministic eligibility validators (Phase 4B)."""

from app.validators.eligibility.group import UNCLASSIFIED, detect_academic_group
from app.validators.eligibility.mandatory import (
    MandatorySubjectCheck,
    MandatorySubjectsResult,
    check_mandatory_subjects,
)
from app.validators.eligibility.marks import (
    LOW_CONFIDENCE,
    MISMATCHED,
    MISSING,
    VERIFIED,
    MarksVerificationResult,
    SubjectVerification,
    verify_marks,
)
from app.validators.eligibility.percentage import (
    PercentageResult,
    calculate_percentage,
    meets_minimum_percentage,
)

__all__ = [
    "LOW_CONFIDENCE",
    "MISMATCHED",
    "MISSING",
    "MandatorySubjectCheck",
    "MandatorySubjectsResult",
    "MarksVerificationResult",
    "PercentageResult",
    "SubjectVerification",
    "UNCLASSIFIED",
    "VERIFIED",
    "calculate_percentage",
    "check_mandatory_subjects",
    "detect_academic_group",
    "meets_minimum_percentage",
    "verify_marks",
]
