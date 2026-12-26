"""Accuracy evaluation over the synthetic corpus.

The evaluator is deliberately separate from the request path: it runs the real
OCR pipeline, the real comparison engine and the real photo rules, then scores
each against ground truth. Nothing here feeds production validation results.
"""

from __future__ import annotations

import re
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import REPORTS_DIR, SYNTHETIC_DIR, rules
from app.db.session import get_session_factory
from app.models.accuracy import AccuracyRun
from app.ocr.classify import classify_text
from app.ocr.extract import extract_document
from app.ocr.types import SubjectRow
from app.services.comparison import EnteredMarkValue, compare_marks
from app.services.subjects import clean, normalize_subject
from app.services.synthetic import ensure_dataset
from app.validators.photo import analyze_photo

KIND_ORDER = (
    "marksheet_10",
    "marksheet_11",
    "marksheet_12",
    "aadhaar",
    "income_certificate",
    "community_certificate",
    "first_graduate_certificate",
    "photo",
)

AUTH_INDICATOR_LABELS = {
    "metadata": "Metadata",
    "ela": "Error level analysis",
    "noise_inconsistency": "Noise consistency",
    "copy_move": "Copy-move region",
    "text_consistency": "Text consistency",
    "photo_manipulation": "Photo manipulation",
}
AUTH_TAMPER_LABELS = {
    "edited_mark": "Edited mark digit",
    "changed_name": "Changed name",
    "spliced_photo": "Spliced photo",
    "copy_moved_region": "Copy-moved region",
    "resaved_screenshot": "Re-saved screenshot",
    "wrong_qr": "Wrong-QR certificate",
}
AUTH_CLEAN_LABELS = {
    "clean_scan": "Clean scan",
    "clean_phone": "Clean phone photo",
    "clean_recompressed": "Clean recompressed",
    "clean_rotated": "Clean rotated",
}
AUTH_TAMPER_ORDER = tuple(AUTH_TAMPER_LABELS)
AUTH_CLEAN_ORDER = tuple(AUTH_CLEAN_LABELS)


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _identifier(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _subject_key(value: Any) -> str:
    return clean(normalize_subject(str(value or "")).canonical)


def _ratio(numerator: int | float, denominator: int | float) -> float:
    return round(float(numerator) / float(denominator), 4) if denominator else 1.0


def _share(numerator: int | float, denominator: int | float) -> float:
    """Rate where an empty denominator means zero events, never 100%."""

    return round(float(numerator) / float(denominator), 4) if denominator else 0.0


def _prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    precision = _ratio(tp, tp + fp)
    recall = _ratio(tp, tp + fn)
    f1 = round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0
    return {"precision": precision, "recall": recall, "f1": f1}


def _truth_rows(case: dict[str, Any]) -> list[SubjectRow]:
    return [
        SubjectRow(
            subject_raw=row["subject"],
            marks_obtained=float(row["marks"]),
            max_marks=float(row["max_marks"]) if row["max_marks"] is not None else None,
            grade=row.get("grade"),
            confidence=100.0,
            page=1,
        )
        for row in case["subjects"]
    ]


def _entered(case: dict[str, Any]) -> list[EnteredMarkValue]:
    return [
        EnteredMarkValue(
            subject=row["subject"],
            marks=float(row["marks"]),
            max_marks=float(row["max_marks"]) if row["max_marks"] is not None else None,
        )
        for row in case["entered"]
    ]


def _detected_results(result) -> tuple[set[str], set[str]]:
    mismatched = {
        _subject_key(check.subject_norm or check.field)
        for check in result.checks
        if check.result == "mismatch"
    }
    missing = {
        _subject_key(check.subject_norm or check.field)
        for check in result.checks
        if check.result == "missing_upload"
    }
    return mismatched, missing


def _kind_label(kind: str) -> str:
    kinds = rules()["documents"]["kinds"]
    return str((kinds.get(kind) or {}).get("label") or kind.replace("_", " ").title())


def _kind_short(kind: str) -> str:
    kinds = rules()["documents"]["kinds"]
    return str((kinds.get(kind) or {}).get("short") or kind.replace("_", " ").title())


def _document_actual(extraction) -> dict[str, Any]:
    attributes = extraction.attributes or {}
    masked = str(attributes.get("aadhaar_number") or "")
    return {
        "name": extraction.name.value,
        "aadhaar_last4": masked[-4:] if masked else None,
        "birth_detail": attributes.get("birth_detail"),
        "checksum_valid": attributes.get("checksum_valid"),
        "gender": attributes.get("gender"),
        "certificate_number": attributes.get("certificate_number"),
        "issue_date": attributes.get("issue_date"),
        "annual_income": attributes.get("annual_income"),
        "community": attributes.get("community"),
        "first_graduate": attributes.get("first_graduate"),
    }


def _field_matches(field: str, expected: Any, actual: Any) -> bool:
    if isinstance(expected, bool):
        return actual is expected
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        if actual is None:
            return False
        try:
            return abs(float(actual) - float(expected)) < 1e-9
        except (TypeError, ValueError):
            return False
    if field == "certificate_number":
        return _identifier(actual) == _identifier(expected)
    return _text(actual) == _text(expected)


def _confusion(entries: list[tuple[str, str]]) -> dict[str, Any]:
    """Build a document-type confusion matrix from (expected, predicted) pairs."""

    present: list[str] = []
    for kind in KIND_ORDER:
        if any(kind in pair for pair in entries):
            present.append(kind)
    for expected, predicted in entries:
        for kind in (expected, predicted):
            if kind not in present:
                present.append(kind)
    index = {kind: position for position, kind in enumerate(present)}
    matrix = [[0 for _ in present] for _ in present]
    for expected, predicted in entries:
        matrix[index[expected]][index[predicted]] += 1
    correct = sum(matrix[position][position] for position in range(len(present)))
    by_expected = []
    for position, kind in enumerate(present):
        total = sum(matrix[position])
        hits = matrix[position][position]
        by_expected.append(
            {
                "kind": kind,
                "label": _kind_label(kind),
                "short": _kind_short(kind),
                "correct": hits,
                "total": total,
                "accuracy": _ratio(hits, total),
            }
        )
    return {
        "labels": [
            {"kind": kind, "label": _kind_label(kind), "short": _kind_short(kind)}
            for kind in present
        ],
        "matrix": matrix,
        "correct": correct,
        "total": len(entries),
        "accuracy": _ratio(correct, len(entries)),
        "by_expected": by_expected,
    }


def _score_documents(dataset: dict[str, Any]) -> dict[str, Any]:
    fixtures = dataset.get("documents") or []
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    stats: dict[str, dict[str, int]] = {}
    classification_entries: list[tuple[str, str]] = []
    checksum_tested = checksum_correct = 0
    fields_total = fields_correct = 0

    for fixture in fixtures:
        kind = fixture["kind"]
        bucket = stats.setdefault(
            kind,
            {
                "fixtures": 0,
                "fields_total": 0,
                "fields_correct": 0,
            },
        )
        bucket["fixtures"] += 1
        row = {
            "id": fixture["id"],
            "kind": kind,
            "label": _kind_label(kind),
            "variant": fixture.get("variant"),
            "note": fixture.get("note"),
            "classification_expected": kind,
            "classification": None,
            "classified": False,
            "fields": {},
            "field_total": 0,
            "field_correct": 0,
            "checksum_expected": None,
            "checksum_actual": None,
            "error": None,
        }
        try:
            raw = (SYNTHETIC_DIR / fixture["file"]).read_bytes()
            extraction = extract_document(raw, fixture["mime"], kind=kind)
        except Exception as exc:  # noqa: BLE001 - report, do not abort the run
            message = f"{type(exc).__name__}: {exc}"
            row["error"] = message
            errors.append(
                {
                    "case": fixture["id"],
                    "variant": fixture.get("variant") or "document",
                    "error": message,
                }
            )
            rows.append(row)
            continue

        classification = classify_text(extraction.raw_text)
        predicted = (classification or {}).get("kind") or "other"
        row["classification"] = predicted
        row["classified"] = predicted == kind
        classification_entries.append((kind, predicted))

        actual = _document_actual(extraction)
        for field, expected in fixture["expected"].items():
            read = actual.get(field)
            correct = _field_matches(field, expected, read)
            if field == "checksum_valid":
                checksum_tested += 1
                checksum_correct += int(correct)
                row["checksum_expected"] = bool(expected)
                row["checksum_actual"] = read
            fields_total += 1
            bucket["fields_total"] += 1
            row["field_total"] += 1
            fields_correct += int(correct)
            bucket["fields_correct"] += int(correct)
            row["field_correct"] += int(correct)
            row["fields"][field] = {
                "expected": expected,
                "actual": read,
                "correct": correct,
            }

        if row["field_correct"] < row["field_total"] or not row["classified"]:
            wrong = [
                f"{field}: expected {value['expected']}, read {value['actual']}"
                for field, value in row["fields"].items()
                if not value["correct"]
            ]
            if not row["classified"]:
                wrong.append(f"type: expected {kind}, read {predicted}")
            errors.append(
                {
                    "case": fixture["id"],
                    "variant": fixture.get("variant") or "document",
                    "error": "document mismatch",
                    "wrong": wrong,
                }
            )
        rows.append(row)

    by_kind = []
    for kind in KIND_ORDER + tuple(sorted(set(stats) - set(KIND_ORDER))):
        bucket = stats.get(kind)
        if not bucket:
            continue
        by_kind.append(
            {
                "kind": kind,
                "label": _kind_label(kind),
                "short": _kind_short(kind),
                "fixtures": bucket["fixtures"],
                "fields_total": bucket["fields_total"],
                "fields_correct": bucket["fields_correct"],
                "field_accuracy": _ratio(
                    bucket["fields_correct"], bucket["fields_total"]
                ),
                "classification_accuracy": _ratio(
                    sum(
                        1
                        for expected, predicted in classification_entries
                        if expected == kind and predicted == kind
                    ),
                    bucket["fixtures"],
                ),
            }
        )

    return {
        "fixtures": len(rows),
        "fields_total": fields_total,
        "fields_correct": fields_correct,
        "field_accuracy": _ratio(fields_correct, fields_total),
        "classification_accuracy": _ratio(
            sum(1 for expected, predicted in classification_entries if expected == predicted),
            len(classification_entries),
        ),
        "checksum": {
            "tested": checksum_tested,
            "correct": checksum_correct,
            "accuracy": _ratio(checksum_correct, checksum_tested),
        },
        "by_kind": by_kind,
        "cases": rows,
        "errors": errors,
    }


def _score_photos(dataset: dict[str, Any]) -> dict[str, Any]:
    fixture_rows = []
    rule_correct: dict[str, int] = {}
    rule_total: dict[str, int] = {}
    critical_correct = 0
    labels_correct = 0
    labels_total = 0

    for fixture in dataset["photos"]:
        path = SYNTHETIC_DIR / fixture["file"]
        actual: dict[str, str] = {}
        critical: list[str] = []
        error = None
        faces = None
        try:
            analysis = analyze_photo(path.read_bytes(), fixture["mime"])
            actual = {
                check.field: ("pass" if check.passed else "fail") for check in analysis.checks
            }
            critical = sorted(
                check.field
                for check in analysis.checks
                if not check.passed and check.severity == "critical"
            )
            faces = analysis.metrics.get("faces")
        except Exception as exc:  # noqa: BLE001 - a failed fixture must be reported
            error = f"{type(exc).__name__}: {exc}"

        wrong = []
        for field_name, expected in fixture["expected"].items():
            rule_total[field_name] = rule_total.get(field_name, 0) + 1
            labels_total += 1
            if actual.get(field_name) == expected:
                rule_correct[field_name] = rule_correct.get(field_name, 0) + 1
                labels_correct += 1
            else:
                wrong.append(f"{field_name}: expected {expected}, read {actual.get(field_name)}")

        expected_critical = sorted(fixture.get("expected_critical", []))
        critical_ok = critical == expected_critical
        if critical_ok:
            critical_correct += 1

        fixture_rows.append(
            {
                "id": fixture["id"],
                "note": fixture["note"],
                "expected": fixture["expected"],
                "actual": actual,
                "faces": faces,
                "expected_critical": expected_critical,
                "actual_critical": critical,
                "critical_match": critical_ok,
                "wrong": wrong,
                "error": error,
            }
        )

    rule_rows = [
        {
            "rule": field_name,
            "tested": rule_total[field_name],
            "correct": rule_correct.get(field_name, 0),
            "accuracy": _ratio(rule_correct.get(field_name, 0), rule_total[field_name]),
        }
        for field_name in sorted(rule_total)
    ]
    return {
        "rule_accuracy": _ratio(labels_correct, labels_total),
        "labels_correct": labels_correct,
        "labels_total": labels_total,
        "critical_accuracy": _ratio(critical_correct, len(fixture_rows)),
        "critical_correct": critical_correct,
        "fixtures": len(fixture_rows),
        "rules": rule_rows,
        "cases": fixture_rows,
    }


def _score_authenticity(dataset: dict[str, Any]) -> dict[str, Any] | None:
    """Score tampered and clean authenticity samples with the real validators.

    Headline metrics follow production routing: a sample is flagged when it
    would be routed to ``PENDING ADMIN REVIEW`` by a High authenticity band or
    an Aadhaar QR mismatch (duplicate/reuse are false for standalone samples).
    Indicator trigger rates stay as secondary diagnostics. No threshold is
    tuned here.
    """

    samples = dataset.get("authenticity") or []
    if not samples:
        return None

    from app.services.authenticity import analyze_document, review_route_reasons

    config = rules()["authenticity"]
    indicator_names = [
        name
        for name, section in config.items()
        if isinstance(section, dict) and "weight" in section
    ]
    if not indicator_names:
        indicator_names = list(AUTH_INDICATOR_LABELS)
    calibration_notes = {
        name: str(config[name].get("calibration_note") or "")
        for name in indicator_names
        if isinstance(config.get(name), dict)
    }
    indicator_stats = {
        name: {
            "tampered_total": 0,
            "tampered_reliable": 0,
            "tampered_triggered": 0,
            "clean_total": 0,
            "clean_reliable": 0,
            "clean_triggered": 0,
        }
        for name in indicator_names
    }

    tampered_total = tampered_detected = tampered_routed = 0
    tampered_indicator = tampered_qr_mismatch = tampered_high_band = 0
    clean_total = clean_fp = clean_routed = 0
    recompressed_total = recompressed_fp = 0
    tamper_rows: dict[str, dict[str, Any]] = {}
    clean_rows: dict[str, dict[str, Any]] = {}
    case_rows: list[dict[str, Any]] = []
    auth_errors: list[dict[str, Any]] = []
    clean_target = float(
        rules()["evaluation"].get("authenticity_max_clean_routed_rate", 0.10)
    )

    for sample in samples:
        sample_id = str(sample.get("id") or sample.get("file") or "sample")
        label = str(sample.get("label") or "clean")
        raw = b""
        extraction = None
        extraction_error = None
        qr_status = None
        try:
            raw = (SYNTHETIC_DIR / sample["file"]).read_bytes()
        except Exception as exc:  # noqa: BLE001 - report, do not abort the run
            extraction_error = f"{type(exc).__name__}: {exc}"
            auth_errors.append(
                {
                    "case": sample_id,
                    "variant": sample.get("tamper_type")
                    or sample.get("clean_type")
                    or "authenticity",
                    "error": extraction_error,
                }
            )
        if raw:
            try:
                extraction = extract_document(
                    raw, sample["mime"], kind=sample.get("kind")
                )
                qr_result = getattr(extraction, "qr_result", None)
                if isinstance(qr_result, dict):
                    qr_status = qr_result.get("status")
            except Exception as exc:  # noqa: BLE001 - report, do not abort the run
                extraction = None
                extraction_error = f"{type(exc).__name__}: {exc}"
                auth_errors.append(
                    {
                        "case": sample_id,
                        "variant": sample.get("tamper_type")
                        or sample.get("clean_type")
                        or "authenticity",
                        "error": extraction_error,
                    }
                )

        analysis: dict[str, Any] = {}
        analysis_error = None
        if raw:
            try:
                analysis = analyze_document(raw, sample["mime"], extraction)
            except Exception as exc:  # noqa: BLE001 - report, do not abort the run
                analysis_error = f"{type(exc).__name__}: {exc}"
                auth_errors.append(
                    {
                        "case": sample_id,
                        "variant": sample.get("tamper_type")
                        or sample.get("clean_type")
                        or "authenticity",
                        "error": analysis_error,
                    }
                )
        indicators = analysis.get("indicators") if isinstance(analysis, dict) else None
        indicators = indicators if isinstance(indicators, dict) else {}

        triggered: list[str] = []
        unreliable: list[str] = []
        for name in indicator_names:
            item = indicators.get(name)
            item = item if isinstance(item, dict) else {}
            reliable = bool(item.get("reliable", False))
            hit = bool(item.get("triggered", False)) and reliable
            if hit:
                triggered.append(name)
            if not reliable:
                unreliable.append(name)
            bucket = indicator_stats[name]
            if label == "tampered":
                bucket["tampered_total"] += 1
                bucket["tampered_reliable"] += int(reliable)
                bucket["tampered_triggered"] += int(hit)
            else:
                bucket["clean_total"] += 1
                bucket["clean_reliable"] += int(reliable)
                bucket["clean_triggered"] += int(hit)

        score = int(analysis.get("score", 0)) if analysis else None
        band = (
            str(analysis.get("band"))
            if analysis and analysis.get("band") is not None
            else None
        )
        qr_mismatch = qr_status == "mismatch"
        high_band = band is not None and band.lower() == "high"
        route_reasons = review_route_reasons(
            high_band=high_band,
            qr_mismatch=qr_mismatch,
            duplicate=False,
            reuse=False,
        )
        routed = bool(route_reasons)
        indicator_flagged = bool(triggered)
        detected = routed
        false_positive = bool(label != "tampered" and routed)

        if label == "tampered":
            tampered_total += 1
            tampered_detected += int(detected)
            tampered_routed += int(routed)
            tampered_indicator += int(indicator_flagged)
            tampered_qr_mismatch += int(qr_mismatch)
            tampered_high_band += int(high_band)
            kind = str(sample.get("tamper_type") or "unknown")
            row = tamper_rows.setdefault(
                kind,
                {
                    "tamper_type": kind,
                    "label": AUTH_TAMPER_LABELS.get(
                        kind, kind.replace("_", " ").title()
                    ),
                    "samples": 0,
                    "detected": 0,
                    "routed": 0,
                    "high_band_detected": 0,
                    "indicator_detected": 0,
                    "qr_mismatch_detected": 0,
                },
            )
            row["samples"] += 1
            row["detected"] += int(detected)
            row["routed"] += int(routed)
            row["high_band_detected"] += int(high_band)
            row["indicator_detected"] += int(indicator_flagged)
            row["qr_mismatch_detected"] += int(qr_mismatch)
        else:
            clean_total += 1
            clean_routed += int(routed)
            clean_fp += int(false_positive)
            kind = str(sample.get("clean_type") or "clean")
            row = clean_rows.setdefault(
                kind,
                {
                    "clean_type": kind,
                    "label": AUTH_CLEAN_LABELS.get(
                        kind, kind.replace("_", " ").title()
                    ),
                    "samples": 0,
                    "false_positives": 0,
                    "routed": 0,
                    "indicator_flagged": 0,
                },
            )
            row["samples"] += 1
            row["false_positives"] += int(false_positive)
            row["routed"] += int(routed)
            row["indicator_flagged"] += int(indicator_flagged)
            if sample.get("recompressed"):
                recompressed_total += 1
                recompressed_fp += int(false_positive)

        case_rows.append(
            {
                "id": sample_id,
                "label": label,
                "kind": sample.get("kind"),
                "tamper_type": sample.get("tamper_type"),
                "clean_type": sample.get("clean_type"),
                "recompressed": bool(sample.get("recompressed")),
                "score": score,
                "band": band,
                "duplicate": False,
                "routed": routed,
                "route_reasons": route_reasons,
                "triggered": triggered,
                "unreliable": unreliable,
                "qr_status": qr_status,
                "detected": detected,
                "false_positive": false_positive,
                "indicator_flagged": indicator_flagged,
                "error": analysis_error or extraction_error,
            }
        )

    by_tamper: list[dict[str, Any]] = []
    ordered_tamper = [key for key in AUTH_TAMPER_ORDER if key in tamper_rows] + sorted(
        key for key in tamper_rows if key not in AUTH_TAMPER_ORDER
    )
    for key in ordered_tamper:
        row = tamper_rows[key]
        row["detection_rate"] = _share(row["routed"], row["samples"])
        by_tamper.append(row)

    by_clean: list[dict[str, Any]] = []
    ordered_clean = [key for key in AUTH_CLEAN_ORDER if key in clean_rows] + sorted(
        key for key in clean_rows if key not in AUTH_CLEAN_ORDER
    )
    for key in ordered_clean:
        row = clean_rows[key]
        row["false_positive_rate"] = _share(row["routed"], row["samples"])
        by_clean.append(row)

    indicator_rows: list[dict[str, Any]] = []
    unreliable_total = 0
    evaluations_total = 0
    inactive_reasons = {
        "metadata": (
            "Synthetic renders carry no EXIF/PDF metadata, so this gate is "
            "always unreliable on the benchmark; it still runs on metadata-bearing images."
        ),
        "noise_inconsistency": (
            "Synthetic renders have uniform tile noise, so no tile forms an outlier cluster."
        ),
        "photo_manipulation": (
            "The synthetic document renders contain no usable face for the face-region check."
        ),
    }
    for name in indicator_names:
        bucket = indicator_stats[name]
        total = bucket["tampered_total"] + bucket["clean_total"]
        unreliable_count = (
            bucket["tampered_total"]
            - bucket["tampered_reliable"]
            + bucket["clean_total"]
            - bucket["clean_reliable"]
        )
        unreliable_total += unreliable_count
        evaluations_total += total
        note = calibration_notes.get(name, "")
        inactive = (
            bucket["tampered_triggered"] == 0 and bucket["clean_triggered"] == 0
        )
        inactive_reason = None
        if inactive:
            inactive_reason = (
                note
                or inactive_reasons.get(
                    name,
                    "No reliable trigger on any tampered or clean benchmark sample.",
                )
            )
        indicator_rows.append(
            {
                "name": name,
                "label": AUTH_INDICATOR_LABELS.get(
                    name, name.replace("_", " ").title()
                ),
                "tampered_total": bucket["tampered_total"],
                "tampered_reliable": bucket["tampered_reliable"],
                "tampered_triggered": bucket["tampered_triggered"],
                "tampered_hit_rate": _share(
                    bucket["tampered_triggered"], bucket["tampered_total"]
                ),
                "clean_total": bucket["clean_total"],
                "clean_reliable": bucket["clean_reliable"],
                "clean_triggered": bucket["clean_triggered"],
                "clean_false_positive_rate": _share(
                    bucket["clean_triggered"], bucket["clean_total"]
                ),
                "unreliable_count": unreliable_count,
                "unreliable_share": _share(unreliable_count, total),
                "note": note,
                "inactive": inactive,
                "inactive_reason": inactive_reason,
                "status": (
                    "inactive in the synthetic benchmark" if inactive else "active"
                ),
            }
        )

    weak_spots: list[dict[str, str]] = []
    for row in by_tamper:
        if row["routed"] < row["samples"]:
            missed = [
                case["id"]
                for case in case_rows
                if case["tamper_type"] == row["tamper_type"] and not case["routed"]
            ]
            weak_spots.append(
                {
                    "kind": "missed_tamper",
                    "label": row["label"],
                    "detail": (
                        f"Routed {row['routed']}/{row['samples']} samples; "
                        f"missed {', '.join(missed)}."
                    ),
                }
            )
    for row in by_clean:
        if row["false_positives"]:
            flagged = [
                case["id"]
                for case in case_rows
                if case["clean_type"] == row["clean_type"] and case["false_positive"]
            ]
            weak_spots.append(
                {
                    "kind": "clean_false_positive",
                    "label": row["label"],
                    "detail": (
                        f"Routed {row['false_positives']}/{row['samples']} clean "
                        f"samples: {', '.join(flagged)}."
                    ),
                }
            )
        if row["indicator_flagged"]:
            flagged = [
                case["id"]
                for case in case_rows
                if case["clean_type"] == row["clean_type"] and case["triggered"]
            ]
            weak_spots.append(
                {
                    "kind": "clean_indicator_flagged",
                    "label": row["label"],
                    "detail": (
                        f"Indicator flagged {row['indicator_flagged']}/"
                        f"{row['samples']} clean samples (not routed): "
                        f"{', '.join(flagged)}."
                    ),
                }
            )
    for row in indicator_rows:
        if row["inactive"]:
            weak_spots.append(
                {
                    "kind": "indicator_inactive",
                    "label": row["label"],
                    "detail": (
                        f"{row['status']}: {row['inactive_reason']}"
                    ),
                }
            )
        elif row["tampered_total"] and row["tampered_triggered"] == 0:
            weak_spots.append(
                {
                    "kind": "indicator_no_tamper_hits",
                    "label": row["label"],
                    "detail": (
                        f"Triggered on {row['tampered_triggered']}/{row['tampered_total']} "
                        f"tampered samples; reliable on "
                        f"{row['tampered_reliable']}/{row['tampered_total']}."
                    ),
                }
            )
        if row["unreliable_count"]:
            weak_spots.append(
                {
                    "kind": "unreliable_indicator",
                    "label": row["label"],
                    "detail": (
                        f"Marked unreliable on {row['unreliable_count']}/"
                        f"{row['tampered_total'] + row['clean_total']} samples "
                        f"({_percent(row['unreliable_share'])})."
                    ),
                }
            )

    clean_routed_rate = _share(clean_routed, clean_total)
    return {
        "samples": len(samples),
        "tampered": {
            "total": tampered_total,
            "detected": tampered_detected,
            "routed": tampered_routed,
            "detection_rate": _share(tampered_routed, tampered_total),
            "high_band_detected": tampered_high_band,
            "indicator_detected": tampered_indicator,
            "qr_mismatch_detected": tampered_qr_mismatch,
        },
        "clean": {
            "total": clean_total,
            "false_positives": clean_fp,
            "routed": clean_routed,
            "false_positive_rate": _share(clean_fp, clean_total),
            "recompressed": {
                "total": recompressed_total,
                "false_positives": recompressed_fp,
                "routed": recompressed_fp,
                "false_positive_rate": _share(recompressed_fp, recompressed_total),
            },
        },
        "clean_routed_target": clean_target,
        "clean_routed_target_met": clean_routed_rate <= clean_target,
        "by_tamper": by_tamper,
        "by_clean": by_clean,
        "indicators": indicator_rows,
        "unreliable_share": _share(unreliable_total, evaluations_total),
        "weak_spots": weak_spots,
        "cases": case_rows,
        "errors": auth_errors,
        "definition": (
            "Routed = would be sent to PENDING ADMIN REVIEW by the production "
            "route rule: High authenticity band and/or a decoded Aadhaar QR that "
            "mismatches the printed number (cross-application duplicate/reuse "
            "signals are false because each benchmark sample is scored alone). "
            "Tampered detection rate is the share of tampered samples routed; clean "
            "false-positive rate is the share of clean samples routed. Per-indicator "
            "trigger rates are secondary diagnostics."
        ),
    }


def evaluate_dataset(dataset: dict[str, Any]) -> tuple[dict[str, Any], str]:
    config = rules()["evaluation"]
    cases = dataset["cases"]
    case_rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    classification_entries: list[tuple[str, str]] = []
    class_counts = {"10": 0, "11": 0, "12": 0}

    name_ok = register_ok = year_ok = 0
    subjects_found = marks_exact = rows_exact = max_exact = 0
    subjects_total = 0
    confidence_values: list[float] = []
    duration_values: list[int] = []

    mismatch_tp = mismatch_fp = mismatch_fn = 0
    case_tp = case_fp = case_fn = case_tn = 0
    engine_tp = engine_fp = engine_fn = 0
    missing_tp = missing_fp = missing_fn = 0
    extra_expected = extra_detected = 0

    variant_stats: dict[str, dict[str, float]] = {}

    for case in cases:
        variant = case["variant"]
        kind = case.get("kind") or (
            "marksheet_11" if int(case.get("class_level") or 12) == 11 else "marksheet_12"
        )
        class_level = int(case.get("class_level") or (11 if kind == "marksheet_11" else 12))
        class_counts[str(class_level)] = class_counts.get(str(class_level), 0) + 1
        stats = variant_stats.setdefault(
            variant,
            {
                "cases": 0,
                "identity_hits": 0,
                "identity_total": 0,
                "subjects_found": 0,
                "subjects_total": 0,
                "marks_exact": 0,
                "confidence_sum": 0.0,
                "confidence_n": 0,
            },
        )
        stats["cases"] += 1

        truth_by_key = {
            _subject_key(row["subject"]): row for row in case["subjects"]
        }
        truth_marks = {
            key: float(row["marks"]) for key, row in truth_by_key.items()
        }
        subjects_total += len(truth_marks)
        stats["subjects_total"] += len(truth_marks)
        stats["identity_total"] += 3
        expected_mismatches = {_subject_key(item["subject"]) for item in case["expected"]["mismatches"]}
        expected_missing = {_subject_key(item) for item in case["expected"]["missing_upload"]}
        expected_extra = {_subject_key(item) for item in case["expected"]["extra_on_sheet"]}

        row = {
            "id": case["id"],
            "kind": kind,
            "class_level": class_level,
            "variant": variant,
            "expected_mismatches": sorted(expected_mismatches),
            "detected_mismatches": [],
            "expected_missing": sorted(expected_missing),
            "detected_missing": [],
            "classification": None,
            "classified": False,
            "name_ok": False,
            "register_ok": False,
            "year_ok": False,
            "subjects_found": 0,
            "subjects_total": len(truth_marks),
            "marks_exact": 0,
            "rows_exact": 0,
            "confidence": 0.0,
            "duration_ms": 0,
            "error": None,
        }

        try:
            raw = (SYNTHETIC_DIR / case["sheet"]).read_bytes()
            extraction = extract_document(raw, case["mime"], kind=kind)
        except Exception as exc:  # noqa: BLE001 - report, do not abort the run
            message = f"{type(exc).__name__}: {exc}"
            row["error"] = message
            classification_entries.append((kind, "other"))
            errors.append({"case": case["id"], "variant": variant, "error": message})
            case_rows.append(row)
            continue

        classification = classify_text(extraction.raw_text)
        predicted = (classification or {}).get("kind") or "other"
        row["classification"] = predicted
        row["classified"] = predicted == kind
        classification_entries.append((kind, predicted))

        duration_values.append(extraction.duration_ms)
        name_match = _text(extraction.name.value) == _text(case["applicant_name"])
        register_match = _identifier(extraction.register_number.value) == _identifier(
            case["register_number"]
        )
        year_match = str(extraction.exam_year.value) == str(case["exam_year"])
        name_ok += int(name_match)
        register_ok += int(register_match)
        year_ok += int(year_match)
        stats["identity_hits"] += int(name_match) + int(register_match) + int(year_match)
        row["name_ok"] = name_match
        row["register_ok"] = register_match
        row["year_ok"] = year_match

        extracted: dict[str, SubjectRow] = {}
        for subject_row in extraction.subjects:
            key = _subject_key(subject_row.subject_raw)
            if key not in extracted or subject_row.confidence > extracted[key].confidence:
                extracted[key] = subject_row
        if extraction.subjects:
            row_confidence = statistics.mean(item.confidence for item in extraction.subjects)
            confidence_values.append(row_confidence)
            stats["confidence_sum"] += row_confidence
            stats["confidence_n"] += 1
            row["confidence"] = round(row_confidence, 1)

        wrong_marks = []
        missing_subjects = []
        for key, truth_mark in truth_marks.items():
            subject_row = extracted.get(key)
            if subject_row is None:
                missing_subjects.append(key)
                continue
            subjects_found += 1
            stats["subjects_found"] += 1
            row["subjects_found"] += 1
            truth_max = truth_by_key[key]["max_marks"]
            max_ok = (
                subject_row.max_marks is not None
                and truth_max is not None
                and abs(subject_row.max_marks - float(truth_max)) < 1e-9
            )
            if max_ok:
                max_exact += 1
            if subject_row.marks_obtained is not None and abs(subject_row.marks_obtained - truth_mark) < 1e-9:
                marks_exact += 1
                stats["marks_exact"] += 1
                row["marks_exact"] += 1
                if max_ok:
                    rows_exact += 1
            else:
                wrong_marks.append(
                    {"subject": key, "expected": truth_mark, "read": subject_row.marks_obtained}
                )

        result = compare_marks(_entered(case), extraction.subjects)
        detected_mismatches, detected_missing = _detected_results(result)
        row["detected_mismatches"] = sorted(detected_mismatches)
        row["detected_missing"] = sorted(detected_missing)

        mismatch_tp += len(expected_mismatches & detected_mismatches)
        mismatch_fp += len(detected_mismatches - expected_mismatches)
        mismatch_fn += len(expected_mismatches - detected_mismatches)
        expected_any = bool(expected_mismatches)
        detected_any = bool(detected_mismatches)
        case_tp += int(expected_any and detected_any)
        case_fp += int(not expected_any and detected_any)
        case_fn += int(expected_any and not detected_any)
        case_tn += int(not expected_any and not detected_any)

        missing_tp += len(expected_missing & detected_missing)
        missing_fp += len(detected_missing - expected_missing)
        missing_fn += len(expected_missing - detected_missing)
        extra_expected += len(expected_extra)
        extra_detected += int(result.extra)

        # A second pass on ground-truth rows isolates the comparison rules from
        # OCR error, so a low end-to-end score points at the right layer.
        engine_result = compare_marks(_entered(case), _truth_rows(case))
        engine_mismatches, _ = _detected_results(engine_result)
        engine_tp += len(expected_mismatches & engine_mismatches)
        engine_fp += len(engine_mismatches - expected_mismatches)
        engine_fn += len(expected_mismatches - engine_mismatches)

        row["wrong_marks"] = wrong_marks[:4]
        row["missing_subjects"] = missing_subjects[:4]
        if wrong_marks or missing_subjects:
            errors.append(
                {
                    "case": case["id"],
                    "variant": variant,
                    "error": "extraction mismatch",
                    "missing_subjects": missing_subjects,
                    "wrong_marks": wrong_marks,
                }
            )
        case_rows.append(row)

    total = len(cases)
    identity_total = total * 3
    field_accuracy = _ratio(name_ok + register_ok + year_ok, identity_total)
    mismatch_metrics = _prf(mismatch_tp, mismatch_fp, mismatch_fn)
    engine_metrics = _prf(engine_tp, engine_fp, engine_fn)
    missing_metrics = _prf(missing_tp, missing_fp, missing_fn)
    photo = _score_photos(dataset)
    documents = _score_documents(dataset)
    authenticity = _score_authenticity(dataset)
    authenticity_errors: list[dict[str, Any]] = []
    if authenticity is not None:
        authenticity_errors = authenticity.pop("errors", [])
    classification_entries.extend(
        (row["classification_expected"], row["classification"] or "other")
        for row in documents["cases"]
    )
    classification = _confusion(classification_entries)
    errors.extend(documents["errors"])
    errors.extend(authenticity_errors)

    variant_rows = []
    for variant, stats in variant_stats.items():
        mean_confidence = (
            round(stats["confidence_sum"] / stats["confidence_n"], 1)
            if stats["confidence_n"]
            else 0.0
        )
        variant_rows.append(
            {
                "variant": variant,
                "cases": int(stats["cases"]),
                "identity_accuracy": _ratio(stats["identity_hits"], stats["identity_total"]),
                "subject_recall": _ratio(stats["subjects_found"], stats["subjects_total"]),
                "mark_accuracy": _ratio(stats["marks_exact"], stats["subjects_total"]),
                "mean_confidence": mean_confidence,
            }
        )
    variant_rows.sort(key=lambda item: item["variant"])

    targets = {
        "field_accuracy": float(config["min_field_accuracy"]),
        "mismatch_recall": float(config["min_mismatch_recall"]),
        "photo_rule_accuracy": float(config["min_photo_accuracy"]),
        "document_field_accuracy": float(config["min_document_field_accuracy"]),
    }
    target_checks = {
        "field_accuracy": {
            "value": field_accuracy,
            "target": targets["field_accuracy"],
            "met": field_accuracy >= targets["field_accuracy"],
        },
        "mismatch_recall": {
            "value": mismatch_metrics["recall"],
            "target": targets["mismatch_recall"],
            "met": mismatch_metrics["recall"] >= targets["mismatch_recall"],
        },
        "photo_rule_accuracy": {
            "value": photo["rule_accuracy"],
            "target": targets["photo_rule_accuracy"],
            "met": photo["rule_accuracy"] >= targets["photo_rule_accuracy"],
        },
        "document_field_accuracy": {
            "value": documents["field_accuracy"],
            "target": targets["document_field_accuracy"],
            "met": documents["field_accuracy"] >= targets["document_field_accuracy"],
        },
    }

    summary = {
        "status": "completed",
        "dataset": dataset["dataset"],
        "cases": total,
        "mark_sheets": {
            "total": total,
            "class_10": class_counts.get("10", 0),
            "class_11": class_counts.get("11", 0),
            "class_12": class_counts.get("12", 0),
        },
        "field_accuracy": field_accuracy,
        "fields": {
            "name": _ratio(name_ok, total),
            "register_number": _ratio(register_ok, total),
            "exam_year": _ratio(year_ok, total),
        },
        "subjects": {
            "total": subjects_total,
            "found": subjects_found,
            "found_rate": _ratio(subjects_found, subjects_total),
            "marks_exact": marks_exact,
            "mark_accuracy": _ratio(marks_exact, subjects_total),
            "rows_exact": rows_exact,
            "max_marks_exact": max_exact,
        },
        "mismatch": {
            **mismatch_metrics,
            "tp": mismatch_tp,
            "fp": mismatch_fp,
            "fn": mismatch_fn,
            "matrix": {
                "tp": case_tp,
                "fp": case_fp,
                "fn": case_fn,
                "tn": case_tn,
                "accuracy": _ratio(case_tp + case_tn, total),
            },
        },
        "comparison_engine": {
            **engine_metrics,
            "tp": engine_tp,
            "fp": engine_fp,
            "fn": engine_fn,
        },
        "missing": {
            **missing_metrics,
            "tp": missing_tp,
            "fp": missing_fp,
            "fn": missing_fn,
        },
        "extras": {"expected": extra_expected, "detected": extra_detected},
        "ocr_confidence": round(statistics.mean(confidence_values), 1) if confidence_values else 0.0,
        "mean_duration_ms": int(statistics.mean(duration_values)) if duration_values else 0,
        "photos": photo,
        "documents": documents,
        "classification": classification,
        "counts": dataset.get("counts"),
        "variants": variant_rows,
        "targets": target_checks,
        "cases_detail": case_rows,
        "errors": errors[:12],
        "finished_at": datetime.now(timezone.utc).isoformat(),
    }
    if authenticity is not None:
        summary["authenticity"] = authenticity
    return summary, _markdown(summary)


def _percent(value: float) -> str:
    return f"{value * 100:.1f}%"


def _authenticity_markdown(authenticity: dict[str, Any]) -> list[str]:
    tampered = authenticity["tampered"]
    clean = authenticity["clean"]
    recompressed = clean["recompressed"]
    target = float(authenticity.get("clean_routed_target", 0.10))
    target_met = bool(authenticity.get("clean_routed_target_met", False))
    lines = [
        "",
        "## Authenticity and QR signals",
        "",
        f"Routed to review on tampered samples (detection rate): "
        f"**{_percent(tampered['detection_rate'])}** "
        f"({tampered['routed']}/{tampered['total']}); "
        f"indicator-flagged {tampered['indicator_detected']}, "
        f"High band {tampered.get('high_band_detected', 0)}, "
        f"QR mismatch {tampered['qr_mismatch_detected']}.",
        "",
        f"Routed to review on clean samples (false-positive rate): "
        f"**{_percent(clean['false_positive_rate'])}** "
        f"({clean['routed']}/{clean['total']}), target <= {_percent(target)} "
        f"({'met' if target_met else 'above target'}); clean recompressed: "
        f"**{_percent(recompressed['false_positive_rate'])}** "
        f"({recompressed['routed']}/{recompressed['total']}). "
        f"Indicators marked unreliable: **{_percent(authenticity['unreliable_share'])}** of "
        f"indicator evaluations.",
        "",
        authenticity["definition"],
        "",
        "### By tamper type",
        "",
        "| Tamper type | Samples | Routed | Routed rate | High band | QR mismatch | Indicator flagged |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in authenticity["by_tamper"]:
        lines.append(
            f"| {row['label']} | {row['samples']} | {row['routed']} | "
            f"{_percent(row['detection_rate'])} | {row.get('high_band_detected', 0)} | "
            f"{row['qr_mismatch_detected']} | {row['indicator_detected']} |"
        )
    lines += [
        "",
        "### By clean sample type",
        "",
        "| Clean sample | Samples | Routed | Routed rate | Indicator flagged |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in authenticity["by_clean"]:
        lines.append(
            f"| {row['label']} | {row['samples']} | {row['routed']} | "
            f"{_percent(row['false_positive_rate'])} | {row.get('indicator_flagged', 0)} |"
        )
    lines += [
        "",
        "### Indicator diagnostics",
        "",
        "| Indicator | Tampered triggered | Clean triggered | Reliable (tampered) | Unreliable | Status |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in authenticity["indicators"]:
        total = row["tampered_total"] + row["clean_total"]
        lines.append(
            f"| {row['label']} | {row['tampered_triggered']}/{row['tampered_total']} | "
            f"{row['clean_triggered']}/{row['clean_total']} | "
            f"{row['tampered_reliable']}/{row['tampered_total']} | "
            f"{row['unreliable_count']}/{total} "
            f"({_percent(row['unreliable_share'])}) | {row['status']} |"
        )
    lines += ["", "### Indicator notes", ""]
    for row in authenticity["indicators"]:
        note = row.get("note") or row.get("inactive_reason") or "No calibration note recorded."
        lines.append(f"- **{row['label']}** ({row['status']}): {note}")
    lines += [
        "",
        "### Per-sample results",
        "",
        "| Sample | Group | Kind | Score | Band | Routed | Route reasons | Indicators triggered | QR |",
        "| --- | --- | --- | ---: | --- | --- | --- | --- | --- |",
    ]
    for case in authenticity["cases"]:
        score = "n/a" if case["score"] is None else str(case["score"])
        group = case.get("tamper_type") or case.get("clean_type") or case["label"]
        routes = ", ".join(case.get("route_reasons") or []) or "-"
        triggered = ", ".join(case.get("triggered") or []) or "-"
        lines.append(
            f"| {case['id']} | {group} | {case.get('kind') or '-'} | {score} | "
            f"{case.get('band') or '-'} | {'yes' if case['routed'] else 'no'} | "
            f"{routes} | {triggered} | {case.get('qr_status') or '-'} |"
        )
    if authenticity["weak_spots"]:
        lines += ["", "### Weak spots (reported, not tuned away)", ""]
        for spot in authenticity["weak_spots"]:
            lines.append(f"- **{spot['label']}** ({spot['kind']}): {spot['detail']}")
    lines += [
        "",
        "> Honest limitation: forensic authenticity indicators are deterministic risk signals, "
        "not proof of forgery. Scores combine only reliable indicators, so a clean scan can "
        "still reach the High band after noise, rotation or recompression, while a real edit "
        "that leaves no reliable forensic trace can stay below it. Benchmark samples are scored "
        "alone, so cross-application duplicate/reuse routing is not exercised here, and no "
        "official Aadhaar QR verification service is connected. Authenticity scores never "
        "auto-reject an application.",
    ]
    return lines


def _markdown(summary: dict[str, Any]) -> str:
    lines = [
        "# Accuracy evaluation",
        "",
        f"Dataset **{summary['dataset']}** · {summary['cases']} synthetic mark sheets "
        f"(Class 12 {summary['mark_sheets']['class_12']}, Class 11 {summary['mark_sheets']['class_11']}) · "
        f"{summary['documents']['fixtures']} supporting documents · "
        f"{summary['photos']['fixtures']} labelled photo fixtures.",
        "",
        "Deterministic pipeline: Tesseract OCR, rule-based comparison and measured photo rules. "
        "No generative model is involved at any stage.",
        "",
        "## Headline",
        "",
        "| Measure | Result | Target | Status |",
        "| --- | ---: | ---: | --- |",
    ]
    labels = {
        "field_accuracy": "Field extraction (name, register, year)",
        "document_field_accuracy": "Supporting document fields",
        "mismatch_recall": "Mismatch detection recall",
        "photo_rule_accuracy": "Photo rule accuracy",
    }
    for key, label in labels.items():
        check = summary["targets"][key]
        lines.append(
            f"| {label} | {_percent(check['value'])} | {_percent(check['target'])} | "
            f"{'met' if check['met'] else 'below target'} |"
        )
    lines += [
        "",
        f"Subject rows found: **{_percent(summary['subjects']['found_rate'])}** · "
        f"Obtained marks exact: **{_percent(summary['subjects']['mark_accuracy'])}** · "
        f"Mean row confidence: **{summary['ocr_confidence']}%**.",
        "",
        "## Mark verification",
        "",
        "| Layer | Precision | Recall | F1 | TP / FP / FN |",
        "| --- | ---: | ---: | ---: | --- |",
        f"| End to end (OCR + rules) | {_percent(summary['mismatch']['precision'])} | "
        f"{_percent(summary['mismatch']['recall'])} | {_percent(summary['mismatch']['f1'])} | "
        f"{summary['mismatch']['tp']} / {summary['mismatch']['fp']} / {summary['mismatch']['fn']} |",
        f"| Rules on ground-truth rows | {_percent(summary['comparison_engine']['precision'])} | "
        f"{_percent(summary['comparison_engine']['recall'])} | "
        f"{_percent(summary['comparison_engine']['f1'])} | "
        f"{summary['comparison_engine']['tp']} / {summary['comparison_engine']['fp']} / "
        f"{summary['comparison_engine']['fn']} |",
        "",
        "## Extraction by degradation",
        "",
        "| Variant | Cases | Identity | Subject rows | Marks exact | Mean confidence |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in summary["variants"]:
        lines.append(
            f"| {row['variant']} | {row['cases']} | {_percent(row['identity_accuracy'])} | "
            f"{_percent(row['subject_recall'])} | {_percent(row['mark_accuracy'])} | "
            f"{row['mean_confidence']}% |"
        )
    lines += [
        "",
        "## Supporting documents",
        "",
        f"Fields read exactly: **{summary['documents']['fields_correct']}/"
        f"{summary['documents']['fields_total']}** · Aadhaar checksum: "
        f"**{summary['documents']['checksum']['correct']}/"
        f"{summary['documents']['checksum']['tested']}** correct.",
        "",
        "| Document | Fixtures | Fields correct | Accuracy | Classified |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in summary["documents"]["by_kind"]:
        lines.append(
            f"| {row['label']} | {row['fixtures']} | {row['fields_correct']}/"
            f"{row['fields_total']} | {_percent(row['field_accuracy'])} | "
            f"{_percent(row['classification_accuracy'])} |"
        )
    classification = summary["classification"]
    lines += [
        "",
        "## Document type confusion",
        "",
        "Rows are the printed document type; columns are the deterministic keyword classifier.",
        "",
        "| Printed \\ read as | "
        + " | ".join(label["short"] for label in classification["labels"])
        + " |",
        "| --- | " + " | ".join("---:" for _ in classification["labels"]) + " |",
    ]
    for label, matrix_row in zip(classification["labels"], classification["matrix"]):
        lines.append(
            f"| {label['label']} | "
            + " | ".join(str(count) for count in matrix_row)
            + " |"
        )
    lines += [
        "",
        f"Classified correctly: **{classification['correct']}/{classification['total']}** "
        f"({_percent(classification['accuracy'])}).",
        "",
        "## Photo rules",
        "",
        f"Labelled rule outcomes: **{summary['photos']['labels_correct']}/"
        f"{summary['photos']['labels_total']}** correct · critical-failure sets: "
        f"**{summary['photos']['critical_correct']}/{summary['photos']['fixtures']}** exact.",
        "",
        "| Rule | Fixtures | Correct | Accuracy |",
        "| --- | ---: | ---: | ---: |",
    ]
    for rule_row in summary["photos"]["rules"]:
        lines.append(
            f"| {rule_row['rule']} | {rule_row['tested']} | {rule_row['correct']} | "
            f"{_percent(rule_row['accuracy'])} |"
        )
    if summary.get("authenticity"):
        lines += _authenticity_markdown(summary["authenticity"])
    if summary["errors"]:
        lines += ["", "## Cases needing attention", ""]
        for error in summary["errors"]:
            lines.append(f"- **{error['case']}** ({error['variant']}): {error['error']}")
    lines += [
        "",
        "## Method",
        "",
        "- Mark sheets are generated from a fixed seed with fictional identities and known marks.",
        "- Class 12 and Class 11 statements share the same table layout but print their class explicitly.",
        "- Variants add grain, blur, a slight tilt, uneven light and JPEG compression.",
        "- Supporting documents include synthetic Aadhaar cards (Verhoeff-valid and invalid) and "
        "income, community and first-graduate certificates with known printed values.",
        "- Mismatch labels come from the generated entry, never from the OCR output.",
        "- Photo expectations are set by the controlled perturbation; every rule is measured "
        "against the same thresholds used in production.",
        "- Face detection is a Haar cascade heuristic and is reported as a warning, not a rejection.",
        "- Authenticity and QR signals are scored on paired tampered and clean samples; a clean "
        "sample flagged by the same test counts as a false positive, and weak indicators are "
        "reported rather than tuned away.",
        "",
    ]
    return "\n".join(lines)


def _store(
    db,
    *,
    dataset_name: str,
    total_cases: int,
    summary: dict[str, Any],
    report_md: str,
    created_by: int | None,
) -> AccuracyRun:
    run = AccuracyRun(
        dataset=dataset_name,
        total_cases=total_cases,
        summary=summary,
        report_md=report_md,
        created_by=created_by,
    )
    db.add(run)
    db.flush()
    return run


def run_evaluation(run_id: int | None = None, created_by: int | None = None) -> int:
    """Run the full evaluation, update the AccuracyRun row, and write the report.

    When `run_id` is supplied the row was already created in `running` state by
    the API route; otherwise a fresh row is stored (CLI use).
    """

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORTS_DIR / "accuracy.md"
    factory = get_session_factory()
    with factory() as db:
        run = db.get(AccuracyRun, run_id) if run_id is not None else None
        if run is None:
            run = _store(
                db,
                dataset_name=rules()["evaluation"]["dataset"],
                total_cases=0,
                summary={
                    "status": "running",
                    "started_at": datetime.now(timezone.utc).isoformat(),
                },
                report_md="",
                created_by=created_by,
            )
            db.commit()
            run_id = run.id

        try:
            dataset = ensure_dataset()
            summary, markdown = evaluate_dataset(dataset)
            summary["started_at"] = (run.summary or {}).get("started_at")
            run.dataset = dataset["dataset"]
            run.total_cases = len(dataset["cases"])
            run.summary = summary
            run.report_md = markdown
            report_path.write_text(markdown, encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 - a failed evaluation is data too
            failed = {
                "status": "failed",
                "dataset": run.dataset,
                "error": f"{type(exc).__name__}: {exc}",
                "finished_at": datetime.now(timezone.utc).isoformat(),
            }
            run.summary = failed
            run.total_cases = 0
            run.report_md = f"# Accuracy evaluation failed\n\n{failed['error']}\n"
            report_path.write_text(run.report_md, encoding="utf-8")
        db.commit()
        return int(run_id)


def latest_run_summary(run: AccuracyRun | None) -> dict[str, Any] | None:
    if run is None:
        return None
    summary = run.summary or {}
    return {
        "id": run.id,
        "dataset": run.dataset,
        "total_cases": run.total_cases,
        "status": summary.get("status", "completed"),
        "summary": summary,
        "created_at": run.created_at.isoformat(),
        "report_path": str(Path("reports") / "accuracy.md"),
    }
