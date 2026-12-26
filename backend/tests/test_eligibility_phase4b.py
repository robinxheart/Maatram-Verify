from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core.config import rules
from app.schemas.settings import MandatorySubjectRule
from app.services.settings import default_settings
from app.validators.eligibility import (
    LOW_CONFIDENCE,
    MISMATCHED,
    MISSING,
    UNCLASSIFIED,
    VERIFIED,
    calculate_percentage,
    check_mandatory_subjects,
    detect_academic_group,
    meets_minimum_percentage,
    verify_marks,
)


def subject_rows(*rows):
    return [
        {"subject": subject, "marks_obtained": marks, "max_marks": maximum}
        for subject, marks, maximum in rows
    ]


def test_academic_group_config_table_defines_the_five_groups():
    groups = rules()["subjects"]["academic_groups"]
    assert set(groups) == {
        "Bio-Maths",
        "Computer Science",
        "Pure Science",
        "Commerce",
        "Arts",
    }
    assert all(
        isinstance(definition.get("any_of"), list)
        and isinstance(definition.get("all_of"), list)
        and isinstance(definition.get("none_of"), list)
        for definition in groups.values()
    )


@pytest.mark.parametrize(
    ("subjects", "expected"),
    [
        (
            ["Mathematics", "Physics", "Chemistry", "Biology", "English", "Tamil"],
            "Bio-Maths",
        ),
        (["Maths", "Physics", "Chemistry", "Bio", "English"], "Bio-Maths"),
        (
            ["Mathematics", "Physics", "Chemistry", "Computer Science", "English"],
            "Computer Science",
        ),
        (["Maths", "Computer Applications", "Physics"], "Computer Science"),
        (
            ["Physics", "Chemistry", "Biology", "Botany", "English", "Tamil"],
            "Pure Science",
        ),
        (["Accountancy", "Business Studies", "Economics", "English"], "Commerce"),
        (["Accounts", "Commerce", "Economics", "Tamil"], "Commerce"),
        (["History", "Geography", "Economics", "English", "Tamil"], "Arts"),
        (["Political Science", "History", "English"], "Arts"),
        (["English", "Tamil"], UNCLASSIFIED),
        ([], UNCLASSIFIED),
        (["Mathematics", "Physics", "Chemistry"], UNCLASSIFIED),
        (["Biology", "Mathematics", "Accountancy"], UNCLASSIFIED),
        (["Biology", "Mathematics", "Computer Science"], UNCLASSIFIED),
        (["Biology", "Mathematics", "History"], UNCLASSIFIED),
        (["Biology", "Accountancy"], UNCLASSIFIED),
        (["Accountancy", "History"], UNCLASSIFIED),
        (["Mathematics", "Physics", "Chemistry", "Engineering Drawing"], UNCLASSIFIED),
    ],
)
def test_academic_group_detection_and_unclassified_cases(subjects, expected):
    assert detect_academic_group(subjects) == expected


def test_academic_group_accepts_subject_objects_and_mappings():
    rows = [
        {"subject": "Maths"},
        SimpleNamespace(subject_raw="Biology"),
        SimpleNamespace(subject="English"),
    ]
    assert detect_academic_group(rows) == "Bio-Maths"


def test_percentage_79_99_is_below_80_without_rounding_across_threshold():
    result = calculate_percentage(
        subject_rows(("Mathematics", Decimal("79.99"), 100))
    )
    assert result.percentage == Decimal("79.99")
    assert result.is_complete is True
    assert meets_minimum_percentage(result, 80) is False
    assert result.display == "79.99"


def test_percentage_exact_80_passes_and_displays_two_decimals():
    result = calculate_percentage(subject_rows(("Mathematics", 80, 100)))
    assert result.percentage == Decimal("80")
    assert meets_minimum_percentage(result, 80) is True
    assert result.display == "80.00"


def test_percentage_just_below_80_displays_80_but_never_passes():
    # 239.99 / 300 = 79.996666...; display rounds to 80.00 but exact value
    # remains below the 80 threshold.
    result = calculate_percentage(
        [
            {"subject": "Subject A", "marks_obtained": 79.99, "max_marks": 100},
            {"subject": "Subject B", "marks_obtained": 80, "max_marks": 100},
            {"subject": "Subject C", "marks_obtained": 80, "max_marks": 100},
        ]
    )
    assert result.percentage is not None
    assert result.percentage < Decimal("80")
    assert result.display == "80.00"
    assert meets_minimum_percentage(result, 80) is False


def test_percentage_uses_each_subjects_own_maximum():
    result = calculate_percentage(
        [
            {"subject": "Subject A", "marks_obtained": 70, "max_marks": 100},
            {"subject": "Subject B", "marks_obtained": 180, "max_marks": 300},
        ]
    )
    assert result.total_obtained == Decimal("250")
    assert result.total_maximum == Decimal("400")
    assert result.percentage == Decimal("62.5")
    # Not an unweighted mean of percentages (70 and 60 -> 65).
    assert result.percentage != Decimal("65")


def test_percentage_includes_language_subjects_and_all_rows():
    result = calculate_percentage(
        subject_rows(
            ("Mathematics", 95, 100),
            ("Physics", 80, 100),
            ("Chemistry", 70, 100),
            ("English", 90, 100),
            ("Tamil", 85, 100),
        )
    )
    assert result.subject_count == 5
    assert result.percentage == Decimal("84")
    assert result.included_subjects == (
        "Mathematics",
        "Physics",
        "Chemistry",
        "English",
        "Tamil",
    )
    assert {"English", "Tamil"} <= set(result.included_subjects)


def test_percentage_keeps_decimal_marks_and_repeating_decimals():
    result = calculate_percentage(
        [
            {"subject": "Mathematics", "marks_obtained": "89.75", "max_marks": "150.0"},
            {"subject": "English", "marks_obtained": Decimal("78.25"), "max_marks": 100},
        ]
    )
    assert result.percentage == Decimal("67.2")

    repeating = calculate_percentage(
        subject_rows(("Mathematics", Decimal("2"), Decimal("3")))
    )
    assert repeating.percentage is not None
    assert repeating.percentage > Decimal("66.666")
    assert repeating.percentage < Decimal("66.667")
    assert repeating.display == "66.67"


def test_percentage_accepts_object_rows():
    rows = [SimpleNamespace(subject="Maths", marks_obtained=80, max_marks=100)]
    result = calculate_percentage(rows)
    assert result.percentage == Decimal("80")


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"subject": "Maths", "marks_obtained": 80, "max_marks": None}],
        [{"subject": "Maths", "marks_obtained": 80, "max_marks": 0}],
        [{"subject": "Maths", "marks_obtained": 80, "max_marks": -100}],
        [
            {"subject": "Maths", "marks_obtained": 80, "max_marks": 100},
            {"subject": "Physics", "marks_obtained": 80, "max_marks": None},
        ],
        [{"subject": "Maths", "marks_obtained": None, "max_marks": 100}],
        [{"subject": "Maths", "max_marks": 100}],
        [{"subject": "Maths", "marks_obtained": "abc", "max_marks": 100}],
        [{"subject": "Maths", "marks_obtained": float("nan"), "max_marks": 100}],
    ],
)
def test_percentage_is_unavailable_when_any_row_is_missing_or_invalid(rows):
    result = calculate_percentage(rows)
    assert result.percentage is None
    assert result.is_complete is False
    assert result.display is None
    assert meets_minimum_percentage(result, 0) is False


def test_percentage_reports_missing_marks_and_zero_maximum_rows():
    result = calculate_percentage(
        [
            {"subject": "Mathematics", "marks_obtained": 80, "max_marks": 100},
            {"subject": "Physics", "max_marks": 100},
            {"subject": "Chemistry", "marks_obtained": 70, "max_marks": 0},
        ]
    )
    assert result.percentage is None
    assert result.subject_count == 3
    assert result.missing_marks == ("Physics",)
    assert result.invalid_maximum == ("Chemistry",)


def test_percentage_threshold_helper_accepts_plain_values():
    assert meets_minimum_percentage(Decimal("80.00"), 80) is True
    assert meets_minimum_percentage(Decimal("79.99"), 80) is False
    assert meets_minimum_percentage("79.996", 80) is False
    assert meets_minimum_percentage(None, 80) is False


def test_marks_verified_at_exact_confidence_threshold_but_not_below():
    entered = [{"subject": "Mathematics", "marks_obtained": 80}]
    at_threshold = verify_marks(
        entered,
        [{"subject_raw": "Mathematics", "marks_obtained": 80, "confidence": 62}],
        confidence_threshold=62,
    )
    assert at_threshold.subjects[0].status == VERIFIED
    assert at_threshold.all_verified is True
    assert at_threshold.verified_subjects == ("Mathematics",)
    assert at_threshold.mismatched_subjects == ()
    assert at_threshold.low_confidence_subjects == ()

    below = verify_marks(
        entered,
        [{"subject_raw": "Mathematics", "marks_obtained": 80, "confidence": 61.99}],
        confidence_threshold=62,
    )
    assert below.subjects[0].status == LOW_CONFIDENCE
    assert below.all_verified is False
    assert below.low_confidence_subjects == ("Mathematics",)
    assert below.requires_review is True


def test_marks_default_confidence_threshold_comes_from_rules_yaml():
    threshold = float(rules()["ocr"]["low_confidence"])
    entered = [{"subject": "Mathematics", "marks_obtained": 80}]
    at = verify_marks(
        entered,
        [{"subject_raw": "Mathematics", "marks_obtained": 80, "confidence": threshold}],
    )
    assert at.confidence_threshold == threshold
    assert at.all_verified is True

    below = verify_marks(
        entered,
        [
            {
                "subject_raw": "Mathematics",
                "marks_obtained": 80,
                "confidence": threshold - 0.01,
            }
        ],
    )
    assert below.low_confidence_subjects == ("Mathematics",)


def test_marks_mismatch_and_admin_correction_verification():
    entered = [
        {"subject": "Mathematics", "marks_obtained": 80},
        {"subject": "Physics", "marks_obtained": 75},
        {"subject": "Chemistry", "marks_obtained": 70},
    ]
    ocr = [
        {"subject_raw": "Maths", "marks_obtained": 80, "confidence": 90},
        {"subject_raw": "Physics", "marks_obtained": 74, "confidence": 90},
        {
            "subject_raw": "Chemistry",
            "marks_obtained": 68,
            "confidence": 95,
            "corrected_marks": 70,
            "corrected_by": 1,
        },
    ]
    result = verify_marks(entered, ocr, confidence_threshold=62)
    statuses = {item.subject: item.status for item in result.subjects}
    assert statuses == {
        "Mathematics": VERIFIED,
        "Physics": MISMATCHED,
        "Chemistry": VERIFIED,
    }
    assert result.mismatched_subjects == ("Physics",)
    assert result.verified_subjects == ("Mathematics", "Chemistry")
    assert result.low_confidence_subjects == ()
    assert result.requires_correction is True
    assert result.requires_review is False
    assert result.all_verified is False

    chemistry = next(item for item in result.subjects if item.subject == "Chemistry")
    assert chemistry.corrected is True
    assert chemistry.raw_ocr_marks == Decimal("68")
    assert chemistry.ocr_marks == Decimal("70")
    assert chemistry.entered_marks == Decimal("70")
    physics = next(item for item in result.subjects if item.subject == "Physics")
    assert physics.entered_marks == Decimal("75")
    assert physics.ocr_marks == Decimal("74")


def test_marks_low_confidence_is_reported_before_mismatch():
    result = verify_marks(
        [{"subject": "Physics", "marks_obtained": 75}],
        [{"subject_raw": "Physics", "marks_obtained": 70, "confidence": 30}],
        confidence_threshold=62,
    )
    item = result.subjects[0]
    assert item.status == LOW_CONFIDENCE
    assert item.entered_marks == Decimal("75")
    assert item.ocr_marks == Decimal("70")
    assert result.low_confidence_subjects == ("Physics",)
    assert result.mismatched_subjects == ()
    assert result.requires_review is True


def test_marks_missing_ocr_row_is_reported_missing():
    result = verify_marks(
        [{"subject": "Biology", "marks_obtained": 85}],
        [{"subject_raw": "Chemistry", "marks_obtained": 70, "confidence": 99}],
        confidence_threshold=62,
    )
    assert result.subjects[0].status == MISSING
    assert result.missing_subjects == ("Biology",)
    assert result.requires_review is True
    assert result.all_verified is False


def test_marks_admin_corrected_subject_and_decimal_equality():
    decimal_result = verify_marks(
        [{"subject": "Mathematics", "marks_obtained": Decimal("79.99")}],
        [
            {
                "subject_raw": "Maths",
                "marks_obtained": Decimal("79.99"),
                "confidence": 80,
            }
        ],
        confidence_threshold=62,
    )
    assert decimal_result.all_verified is True

    corrected_subject = verify_marks(
        [{"subject": "Chemistry", "marks_obtained": 70}],
        [
            {
                "subject_raw": "Physics",
                "marks_obtained": 70,
                "confidence": 90,
                "corrected_subject": "Chemistry",
            }
        ],
        confidence_threshold=62,
    )
    assert corrected_subject.subjects[0].status == VERIFIED
    assert corrected_subject.subjects[0].corrected is True

    tiny_difference = verify_marks(
        [{"subject": "Mathematics", "marks_obtained": 79.99}],
        [{"subject_raw": "Mathematics", "marks_obtained": 79.98, "confidence": 90}],
        confidence_threshold=62,
    )
    assert tiny_difference.mismatched_subjects == ("Mathematics",)


def test_marks_uses_highest_confidence_row_for_duplicate_subjects():
    entered = [{"subject": "Mathematics", "marks_obtained": 80}]
    result = verify_marks(
        entered,
        [
            {"subject_raw": "Mathematics", "marks_obtained": 70, "confidence": 45},
            {"subject_raw": "Mathematics", "marks_obtained": 80, "confidence": 92},
        ],
        confidence_threshold=62,
    )
    assert result.subjects[0].status == VERIFIED
    assert result.subjects[0].confidence == 92

    reversed_rows = verify_marks(
        entered,
        [
            {"subject_raw": "Mathematics", "marks_obtained": 80, "confidence": 45},
            {"subject_raw": "Mathematics", "marks_obtained": 70, "confidence": 92},
        ],
        confidence_threshold=62,
    )
    assert reversed_rows.mismatched_subjects == ("Mathematics",)


def test_marks_empty_entries_are_not_all_verified():
    assert verify_marks([], [], confidence_threshold=62).all_verified is False
    empty_entered = verify_marks(
        [], [{"subject_raw": "Maths", "marks_obtained": 80, "confidence": 90}]
    )
    assert empty_entered.all_verified is False


def test_mandatory_check_honours_official_confirmed_and_sample_rules():
    rule_set = [
        {
            "group": "Bio-Maths",
            "course": None,
            "subject": "Biology",
            "official_confirmed": True,
            "label": "OFFICIAL",
        },
        {
            "group": "Bio-Maths",
            "course": None,
            "subject": "Chemistry",
            "official_confirmed": False,
            "label": "SAMPLE",
        },
    ]
    present = [{"subject": "Botany"}, {"subject": "Physics"}, {"subject": "Maths"}]
    result = check_mandatory_subjects(
        present, rule_set, academic_group="Bio-Maths"
    )
    by_subject = {check.subject: check for check in result.checks}
    assert len(result.checks) == 2
    assert by_subject["Biology"].present is True
    assert by_subject["Biology"].official_confirmed is True
    assert by_subject["Biology"].label == "OFFICIAL"
    assert by_subject["Chemistry"].present is False
    assert by_subject["Chemistry"].official_confirmed is False
    assert result.missing_subjects == ("Chemistry",)
    assert result.confirmed_missing == ()
    assert [check.subject for check in result.unconfirmed_missing] == ["Chemistry"]
    assert result.has_confirmed_missing is False
    assert result.needs_review is True
    assert result.all_present is False


def test_mandatory_check_separates_confirmed_and_sample_missing_subjects():
    rule_set = [
        {
            "group": "Bio-Maths",
            "subject": "Biology",
            "official_confirmed": True,
        },
        {
            "group": "Bio-Maths",
            "subject": "Accountancy",
            "official_confirmed": False,
            "label": "SAMPLE",
        },
    ]
    result = check_mandatory_subjects(
        ["Mathematics"], rule_set, academic_group="Bio-Maths"
    )
    assert [check.subject for check in result.confirmed_missing] == ["Biology"]
    assert [check.subject for check in result.unconfirmed_missing] == ["Accountancy"]
    assert result.has_confirmed_missing is True
    assert result.needs_review is True
    assert result.missing_subjects == ("Biology", "Accountancy")


def test_mandatory_check_applies_only_matching_group_and_course_scopes():
    rule_set = [
        {
            "group": None,
            "course": "B.Sc. Nursing",
            "subject": "Biology",
            "official_confirmed": True,
        },
        {
            "group": None,
            "course": "B.E. Computer Science",
            "subject": "Mathematics",
            "official_confirmed": False,
            "label": "SAMPLE",
        },
        {
            "group": "Bio-Maths",
            "subject": "Biology",
            "official_confirmed": False,
            "label": "SAMPLE",
        },
    ]

    nursing = check_mandatory_subjects(
        [], rule_set, academic_group=UNCLASSIFIED, course="b.sc. nursing"
    )
    assert len(nursing.checks) == 1
    assert nursing.checks[0].course == "B.Sc. Nursing"
    assert nursing.checks[0].group is None
    assert nursing.has_confirmed_missing is True
    assert nursing.missing_subjects == ("Biology",)

    engineering = check_mandatory_subjects(
        ["Maths"],
        rule_set,
        academic_group="Commerce",
        course="B.E. Computer Science",
    )
    assert len(engineering.checks) == 1
    assert engineering.checks[0].course == "B.E. Computer Science"
    assert engineering.checks[0].present is True
    assert engineering.all_present is True

    no_scope = check_mandatory_subjects(
        ["English"], rule_set, academic_group=UNCLASSIFIED, course=None
    )
    assert no_scope.checks == ()
    assert no_scope.missing == ()
    assert no_scope.all_present is True


def test_mandatory_check_against_default_settings_rules():
    settings = default_settings()
    rule_set = settings["mandatory_subjects"]

    bio = check_mandatory_subjects(
        ["Mathematics", "Physics", "Chemistry", "English", "Tamil"],
        rule_set,
        academic_group="Bio-Maths",
    )
    assert len(bio.checks) == 1
    assert bio.checks[0].subject == "Biology"
    assert bio.checks[0].official_confirmed is False
    assert bio.checks[0].label == "SAMPLE"
    assert bio.missing_subjects == ("Biology",)
    assert bio.confirmed_missing == ()
    assert bio.has_confirmed_missing is False
    assert bio.needs_review is True

    course_rule = check_mandatory_subjects(
        ["Maths"], rule_set, course="B.E. Computer Science"
    )
    assert len(course_rule.checks) == 1
    assert course_rule.checks[0].subject == "Mathematics"
    assert course_rule.checks[0].present is True
    assert course_rule.all_present is True


def test_mandatory_check_accepts_validated_rule_objects():
    rule = MandatorySubjectRule(
        group="Bio-Maths",
        subject="Biology",
        official_confirmed=True,
        label="SAMPLE",
    )
    result = check_mandatory_subjects([], [rule], academic_group="Bio-Maths")
    assert result.checks[0].official_confirmed is True
    assert result.checks[0].label == "SAMPLE"
    assert result.missing_subjects == ("Biology",)
    assert result.has_confirmed_missing is True


@pytest.mark.parametrize(
    "bad_rule",
    [
        {"subject": "Biology", "official_confirmed": True},
        {
            "group": "Bio-Maths",
            "course": "B.Sc. Nursing",
            "subject": "Biology",
            "official_confirmed": True,
        },
    ],
)
def test_mandatory_check_rejects_rules_without_exactly_one_scope(bad_rule):
    with pytest.raises(ValueError):
        check_mandatory_subjects(
            ["Biology"], [bad_rule], academic_group="Bio-Maths"
        )
