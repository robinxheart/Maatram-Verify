"""Mandatory-subject checks against group/course scoped rules."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.services.subjects import clean
from app.validators.eligibility._common import (
    canonical_subject_key,
    field_value,
    iter_items,
    subject_label,
)


@dataclass(frozen=True, slots=True)
class MandatorySubjectCheck:
    subject: str
    group: str | None
    course: str | None
    official_confirmed: bool
    label: str
    present: bool


@dataclass(frozen=True, slots=True)
class MandatorySubjectsResult:
    checks: tuple[MandatorySubjectCheck, ...]

    @property
    def missing(self) -> tuple[MandatorySubjectCheck, ...]:
        return tuple(check for check in self.checks if not check.present)

    @property
    def confirmed_missing(self) -> tuple[MandatorySubjectCheck, ...]:
        return tuple(check for check in self.missing if check.official_confirmed)

    @property
    def unconfirmed_missing(self) -> tuple[MandatorySubjectCheck, ...]:
        return tuple(check for check in self.missing if not check.official_confirmed)

    @property
    def missing_subjects(self) -> tuple[str, ...]:
        return tuple(check.subject for check in self.missing)

    @property
    def all_present(self) -> bool:
        return not self.missing

    @property
    def has_confirmed_missing(self) -> bool:
        return bool(self.confirmed_missing)

    @property
    def needs_review(self) -> bool:
        return bool(self.unconfirmed_missing)


def _scope_key(value: Any) -> str:
    if value is None:
        return ""
    return clean(str(value))


def _text_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def check_mandatory_subjects(
    subjects: Any,
    mandatory_rules: Any,
    *,
    academic_group: str | None = None,
    course: str | None = None,
) -> MandatorySubjectsResult:
    """Check applicable mandatory-subject rules against the present subjects.

    Only rules whose group/course scope matches the supplied context apply.
    Missing rules stay distinguishable by ``official_confirmed`` so an
    unconfirmed SAMPLE rule never behaves like a confirmed failure.
    """

    present = {
        canonical_subject_key(subject_label(item))
        for item in iter_items(subjects)
    }
    present.discard("")

    checks: list[MandatorySubjectCheck] = []
    for raw_rule in iter_items(mandatory_rules):
        group = _text_or_none(field_value(raw_rule, "group"))
        rule_course = _text_or_none(field_value(raw_rule, "course"))
        if (group is None) == (rule_course is None):
            raise ValueError(
                "mandatory rule must define exactly one of group or course"
            )
        if group is not None:
            if _scope_key(academic_group) != _scope_key(group):
                continue
        elif _scope_key(course) != _scope_key(rule_course):
            continue

        subject = _text_or_none(field_value(raw_rule, "subject"))
        if subject is None:
            raise ValueError("mandatory rule subject is required")
        official_confirmed = bool(
            field_value(raw_rule, "official_confirmed", default=False)
        )
        label_value = field_value(raw_rule, "label", default="SAMPLE")
        label = str(label_value) if label_value is not None else "SAMPLE"
        checks.append(
            MandatorySubjectCheck(
                subject=subject,
                group=group,
                course=rule_course,
                official_confirmed=official_confirmed,
                label=label,
                present=canonical_subject_key(subject) in present,
            )
        )

    return MandatorySubjectsResult(checks=tuple(checks))
