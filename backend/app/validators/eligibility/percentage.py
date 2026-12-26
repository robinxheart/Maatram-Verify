"""Exact percentage over every subject using each subject's own maximum."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Any

from app.validators.eligibility._common import (
    as_decimal,
    field_value,
    iter_items,
    subject_label,
)


@dataclass(frozen=True, slots=True)
class PercentageResult:
    percentage: Decimal | None
    total_obtained: Decimal
    total_maximum: Decimal
    subject_count: int
    included_subjects: tuple[str, ...] = ()
    missing_marks: tuple[str, ...] = ()
    invalid_maximum: tuple[str, ...] = ()

    @property
    def is_complete(self) -> bool:
        return self.percentage is not None

    @property
    def display(self) -> str | None:
        """Two-decimal display value; never use this for threshold checks."""

        if self.percentage is None:
            return None
        return str(
            self.percentage.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        )


def calculate_percentage(marks: Any) -> PercentageResult:
    """Calculate total obtained / total maximum x 100 over all subject rows.

    Every supplied subject row is included, regardless of whether it is a
    language or an elective. Missing marks and missing/zero maximum marks make
    the percentage unavailable (``None``) instead of dropping rows or dividing
    by zero. No rounding is performed before threshold comparison.
    """

    rows = iter_items(marks)
    included: list[str] = []
    missing_marks: list[str] = []
    invalid_maximum: list[str] = []
    total_obtained = Decimal("0")
    total_maximum = Decimal("0")

    for index, row in enumerate(rows):
        label = subject_label(row) or f"row {index + 1}"
        included.append(label)
        obtained = as_decimal(
            field_value(row, "marks_obtained", "marks", "value")
        )
        maximum = as_decimal(field_value(row, "max_marks", "maximum"))
        if obtained is None or obtained < 0:
            missing_marks.append(label)
        else:
            total_obtained += obtained
        if maximum is None or maximum <= 0:
            invalid_maximum.append(label)
        else:
            total_maximum += maximum

    percentage: Decimal | None
    if not rows or missing_marks or invalid_maximum:
        percentage = None
    else:
        with localcontext() as context:
            context.prec = 50
            percentage = (total_obtained * Decimal("100")) / total_maximum

    return PercentageResult(
        percentage=percentage,
        total_obtained=total_obtained,
        total_maximum=total_maximum,
        subject_count=len(rows),
        included_subjects=tuple(included),
        missing_marks=tuple(missing_marks),
        invalid_maximum=tuple(invalid_maximum),
    )


def meets_minimum_percentage(
    percentage_or_result: PercentageResult | Any, minimum_percentage: Any
) -> bool:
    """Compare an exact percentage (or result) with a minimum threshold."""

    if isinstance(percentage_or_result, PercentageResult):
        percentage = percentage_or_result.percentage
    else:
        percentage = as_decimal(percentage_or_result)
    minimum = as_decimal(minimum_percentage)
    if percentage is None or minimum is None:
        return False
    return percentage >= minimum
