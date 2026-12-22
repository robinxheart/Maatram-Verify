#!/usr/bin/env python
"""Run the real validation pipeline over every synthetic demo scenario.

The script is intentionally a *consumer* of the pipeline: it seeds ordinary
users, applications, education records and uploads, mirrors the upload route's
duplicate detection, then calls ``run_validation`` exactly as the API does.
It never changes a validator or rule.

Run from ``backend/``::

    python scripts/verify_demo_pack.py
    python scripts/verify_demo_pack.py --only 05 --variant clean
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
DEFAULT_PACK = REPO_ROOT / "demo_documents"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

ATTACH_ORDER = (
    "marksheet_10.jpg",
    "marksheet_12.jpg",
    "marksheet_11.jpg",
    "aadhaar.jpg",
    "income.jpg",
    "community.jpg",
    "first_graduate.jpg",
    "profile.jpg",
)

KINDS = {
    "marksheet_10.jpg": "marksheet_10",
    "marksheet_11.jpg": "marksheet_11",
    "marksheet_12.jpg": "marksheet_12",
    "aadhaar.jpg": "aadhaar",
    "income.jpg": "income_certificate",
    "community.jpg": "community_certificate",
    "first_graduate.jpg": "first_graduate_certificate",
    "profile.jpg": "photo",
}

EXPECTED_RE = re.compile(r"```json expected-result\s*(\{.*?\})\s*```", re.DOTALL)
COUNT_KEYS = (
    "critical",
    "warnings",
    "matched",
    "mismatched",
    "missing",
    "extra",
    "subjects_on_sheet",
)
FINDING_KEYS = (
    "category",
    "field",
    "result",
    "severity",
    "entered_value",
    "uploaded_value",
    "measured_value",
    "required_value",
    "difference",
    "detail",
)


# ---------------------------------------------------------------------------
# Input parsing
# ---------------------------------------------------------------------------


def _yes_no(value: str) -> bool:
    return value.strip().lower() in {"yes", "true", "1"}


def parse_form(path: Path) -> dict[str, Any]:
    """Parse the human-readable form order into application values."""

    student: dict[str, Any] = {}
    classes: dict[int, dict[str, Any]] = {}
    section = ""
    current: dict[str, Any] | None = None

    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("All values below"):
            continue
        if line == "Applicant":
            section, current = "student", None
            continue
        if line.startswith("Class "):
            number = line.removeprefix("Class ").strip()
            if number.isdigit():
                section = "class"
                current = {"subjects": []}
                classes[int(number)] = current
                continue
        if line.startswith("Note:"):
            section, current = "", None
            continue
        if ":" not in line:
            continue
        label, value = (part.strip() for part in line.split(":", 1))

        if section == "student":
            if label == "Name":
                student["name"] = value
            elif label == "Date of birth":
                student["date_of_birth"] = value
            elif label == "Father's name":
                student["father_name"] = value
            elif label == "Mother's name":
                student["mother_name"] = value
            elif label == "Phone":
                student["phone"] = value
            elif label == "Orphan":
                student["is_orphan"] = _yes_no(value)
            elif label == "First graduate":
                student["is_first_graduate"] = _yes_no(value)
            elif label == "Address":
                student["address"] = value
        elif section == "class" and current is not None:
            if label == "Register number":
                current["register_number"] = value
            elif label == "Examination year":
                current["exam_year"] = int(value)
            elif label == "Board":
                current["board"] = value
            else:
                match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", value)
                if match:
                    current["subjects"].append(
                        {
                            "subject": label,
                            "marks": float(match.group(1)),
                            "max_marks": float(match.group(2)),
                        }
                    )

    required_student = (
        "name",
        "date_of_birth",
        "father_name",
        "mother_name",
        "phone",
        "address",
    )
    missing = [key for key in required_student if not student.get(key)]
    if missing:
        raise ValueError(f"{path}: missing applicant field(s): {', '.join(missing)}")
    if not classes:
        raise ValueError(f"{path}: no class records found")
    for level, record in classes.items():
        if not record.get("register_number") or not record.get("exam_year"):
            raise ValueError(f"{path}: Class {level} is incomplete")
        if not record["subjects"]:
            raise ValueError(f"{path}: Class {level} has no subjects")
    return {"student": student, "classes": classes}


def parse_expected(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    match = EXPECTED_RE.search(text)
    if match is None:
        raise ValueError(f"{path}: no ```json expected-result block found")
    payload = json.loads(match.group(1))
    variants = payload.get("variants") or {}
    for name in ("clean", "scanlike"):
        if name not in variants:
            raise ValueError(f"{path}: expected result has no {name} variant")
    return variants


# ---------------------------------------------------------------------------
# Seeding (mirrors the API's normal application + upload flow)
# ---------------------------------------------------------------------------


def _new_application(db, user_model, app_model, record_model, mark_model, form, reference):
    student = form["student"]
    user = user_model(
        email=f"{reference.lower()}@demo-verify.invalid",
        password_hash="synthetic-demo-pack-no-login",
        full_name=student["name"],
        role="student",
        is_active=True,
    )
    db.add(user)
    db.flush()

    application = app_model(
        reference=reference,
        student_id=user.id,
        applicant_name=student["name"],
        date_of_birth=date.fromisoformat(student["date_of_birth"]),
        father_name=student["father_name"],
        mother_name=student["mother_name"],
        phone=student["phone"],
        address=student["address"],
        is_orphan=bool(student.get("is_orphan")),
        is_first_graduate=bool(student.get("is_first_graduate")),
        status="submitted",
        submitted_at=datetime.now(timezone.utc),
    )
    db.add(application)
    db.flush()

    for level, values in sorted(form["classes"].items()):
        record = record_model(
            application_id=application.id,
            class_level=level,
            register_number=values["register_number"],
            exam_year=values["exam_year"],
            board=values["board"],
        )
        db.add(record)
        db.flush()
        for subject in values["subjects"]:
            db.add(
                mark_model(
                    education_record_id=record.id,
                    subject=subject["subject"],
                    marks_obtained=subject["marks"],
                    max_marks=subject["max_marks"],
                )
            )
    db.commit()
    return user, application


def _attach_documents(
    db,
    storage,
    models,
    user,
    application,
    scenario_dir: Path,
    variant: str,
    duplicate_limit: int,
) -> None:
    Document = models["document"]
    Application = models["application"]

    for filename in ATTACH_ORDER:
        path = scenario_dir / variant / filename
        if not path.exists():
            continue
        kind = KINDS[filename]
        data = path.read_bytes()
        fmt, pages, size = storage.validate_upload(data, kind)
        digest = storage.checksum(data)
        phash, width, height = storage.phash_bytes(data, fmt)

        student_documents = list(
            db.scalars(
                models["select"](Document)
                .join(Application, Application.id == Document.application_id)
                .where(Application.student_id == user.id)
            )
        )

        exact = next(
            (item for item in student_documents if item.sha256 == digest),
            None,
        )
        near = None
        if exact is None and phash:
            near = next(
                (
                    item
                    for item in student_documents
                    if item.phash
                    and storage.hamming_hex(item.phash, phash) <= duplicate_limit
                ),
                None,
            )

        stored_name, _path = storage.store_bytes(application.id, data)
        document = Document(
            application_id=application.id,
            kind=kind,
            classification={
                "method": "override",
                "kind": kind,
                "requested": kind,
                "confidence": 100.0,
            },
            original_filename=filename,
            stored_name=stored_name,
            mime_type=storage.MIME[fmt],
            size_bytes=size,
            sha256=digest,
            phash=phash,
            page_count=pages,
            width=width,
            height=height,
            encrypted=True,
            duplicate_of_id=(exact or near).id if (exact or near) else None,
            uploaded_by_id=user.id,
        )
        db.add(document)
        db.commit()


def _validate(db, session_factory, models, application):
    ValidationRun = models["validation_run"]
    Finding = models["finding"]
    select = models["select"]

    run = ValidationRun(application_id=application.id, status="pending", summary={})
    db.add(run)
    db.commit()

    models["run_validation"](run.id, session_factory)

    read = session_factory()
    try:
        stored_run = read.get(ValidationRun, run.id)
        if stored_run is None:
            raise RuntimeError("validation run disappeared")
        findings = list(
            read.scalars(
                select(Finding)
                .where(Finding.run_id == stored_run.id)
                .order_by(Finding.sort_order, Finding.id)
            )
        )
        return stored_run, findings
    finally:
        read.close()


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------


def _normalise(value: Any) -> Any:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _finding_signature(item: dict[str, Any]) -> tuple[str, str]:
    return (str(item.get("category")), str(item.get("field")))


def _compare_finding(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    for key in FINDING_KEYS:
        if key not in expected:
            continue
        wanted = expected[key]
        got = actual.get(key)
        if key == "difference":
            try:
                same = abs(float(wanted) - float(got)) < 1e-6
            except (TypeError, ValueError):
                same = False
        else:
            same = _normalise(wanted) == _normalise(got)
        if not same:
            problems.append(
                f"finding {expected['category']}/{expected['field']}: "
                f"{key} expected {wanted!r}, got {got!r}"
            )
    return problems


def compare(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    problems: list[str] = []

    if expected["overall"] != actual["overall"]:
        problems.append(
            f"overall expected {expected['overall']!r}, got {actual['overall']!r}"
        )
    for key in COUNT_KEYS:
        if int(expected[key]) != int(actual[key]):
            problems.append(f"{key} expected {expected[key]}, got {actual[key]}")

    expected_findings = list(expected.get("findings") or [])
    actual_findings = list(actual.get("findings") or [])
    if len(expected_findings) != len(actual_findings):
        problems.append(
            f"finding count expected {len(expected_findings)}, "
            f"got {len(actual_findings)}"
        )

    remaining = list(actual_findings)
    for wanted in expected_findings:
        match = next(
            (
                item
                for item in remaining
                if _finding_signature(item) == _finding_signature(wanted)
            ),
            None,
        )
        if match is None:
            problems.append(
                f"missing finding {wanted['category']}/{wanted['field']} "
                f"({wanted['result']}, {wanted['severity']})"
            )
            continue
        remaining.remove(match)
        problems.extend(_compare_finding(wanted, match))

    for extra in remaining:
        problems.append(
            "unexpected finding "
            f"{extra.get('category')}/{extra.get('field')} "
            f"({extra.get('result')}, {extra.get('severity')})"
        )
    return problems


def _actual_payload(run, findings) -> dict[str, Any]:
    summary = run.summary or {}
    visible = [
        {
            "category": item.category,
            "field": item.field,
            "result": item.result,
            "severity": item.severity,
            "entered_value": item.entered_value,
            "uploaded_value": item.uploaded_value,
            "measured_value": item.measured_value,
            "required_value": item.required_value,
            "difference": item.difference,
            "detail": item.detail,
        }
        for item in findings
        if item.severity in {"critical", "warning"}
    ]
    return {
        "overall": run.overall,
        "critical": summary.get("critical", 0),
        "warnings": summary.get("warnings", 0),
        "matched": summary.get("matched", 0),
        "mismatched": summary.get("mismatched", 0),
        "missing": summary.get("missing", 0),
        "extra": summary.get("extra", 0),
        "subjects_on_sheet": summary.get("subjects_on_sheet", 0),
        "findings": visible,
    }


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def _scenario_folders(pack: Path, only: str | None) -> list[Path]:
    folders = sorted(
        path for path in pack.iterdir() if path.is_dir() and path.name[:2].isdigit()
    )
    if only:
        folders = [
            path
            for path in folders
            if only == path.name[:2] or only in path.name
        ]
    return folders


def _prepare_environment() -> Path:
    temp = Path(tempfile.mkdtemp(prefix="maatram-demo-verify-"))
    os.environ["APP_ENV"] = "test"
    os.environ["DATABASE_URL"] = f"sqlite:///{(temp / 'verify.db').as_posix()}"
    os.environ["UPLOAD_DIR"] = str(temp / "uploads")
    os.environ["SECRET_KEY"] = "demo-pack-verification-only"
    os.environ["MAX_UPLOAD_MB"] = "15"
    return temp


def _build_models() -> dict[str, Any]:
    from sqlalchemy import create_engine, select  # noqa: PLC0415
    from sqlalchemy.orm import Session, sessionmaker  # noqa: PLC0415

    from app.core.config import get_settings, rules  # noqa: PLC0415
    from app.models import (  # noqa: PLC0415
        Application,
        Base,
        Document,
        EducationRecord,
        EnteredMark,
        Finding,
        User,
        ValidationRun,
    )
    from app.services import storage  # noqa: PLC0415
    from app.services.validation import run_validation  # noqa: PLC0415

    settings = get_settings()
    engine = create_engine(
        settings.resolved_database_url(),
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False, class_=Session
    )
    return {
        "application": Application,
        "document": Document,
        "education_record": EducationRecord,
        "entered_mark": EnteredMark,
        "finding": Finding,
        "user": User,
        "validation_run": ValidationRun,
        "storage": storage,
        "run_validation": run_validation,
        "select": select,
        "session_factory": session_factory,
        "duplicate_limit": int(rules()["validation"]["duplicate_phash_distance"]),
    }


def run_pack(pack: Path, only: str | None, variants: list[str]) -> int:
    folders = _scenario_folders(pack, only)
    if not folders:
        print(f"No scenario folders matched in {pack}")
        return 1

    models = _build_models()
    session_factory = models["session_factory"]
    storage = models["storage"]
    passed = 0
    total = 0
    failures: list[str] = []

    for scenario_dir in folders:
        form = parse_form(scenario_dir / "form_values.txt")
        expected_variants = parse_expected(scenario_dir / "expected_result.md")
        for variant in variants:
            total += 1
            label = f"{scenario_dir.name}/{variant}"
            reference = f"DEMO-{scenario_dir.name[:2]}-{variant[:2].upper()}"
            db = session_factory()
            try:
                user, application = _new_application(
                    db,
                    models["user"],
                    models["application"],
                    models["education_record"],
                    models["entered_mark"],
                    form,
                    reference,
                )
                _attach_documents(
                    db,
                    storage,
                    models,
                    user,
                    application,
                    scenario_dir,
                    variant,
                    models["duplicate_limit"],
                )
                run, findings = _validate(
                    db, session_factory, models, application
                )
                if run.status != "completed":
                    failures.append(
                        f"{label}: validation status {run.status!r} "
                        f"({run.error or 'no error recorded'})"
                    )
                    print(f"FAIL {label}: validation did not complete")
                    continue
                actual = _actual_payload(run, findings)
                problems = compare(expected_variants[variant], actual)
            finally:
                db.close()

            if problems:
                failures.append(f"{label}: " + "; ".join(problems))
                print(f"FAIL {label}")
                for problem in problems:
                    print(f"     - {problem}")
                print("     actual findings:")
                for item in actual["findings"]:
                    print(
                        "       "
                        f"{item['category']}/{item['field']} "
                        f"{item['result']}/{item['severity']} "
                        f"entered={item['entered_value']!r} "
                        f"uploaded={item['uploaded_value']!r} "
                        f"detail={item['detail']!r}"
                    )
            else:
                passed += 1
                print(
                    f"PASS {label}  overall={actual['overall']} "
                    f"critical={actual['critical']} warnings={actual['warnings']} "
                    f"matched={actual['matched']} missing={actual['missing']} "
                    f"mismatched={actual['mismatched']}"
                )

    print()
    print(f"{passed}/{total} scenario-variant checks passed")
    if failures:
        print("\nFailures:")
        for failure in failures:
            print(f"- {failure}")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pack",
        type=Path,
        default=DEFAULT_PACK,
        help=f"demo pack directory (default: {DEFAULT_PACK})",
    )
    parser.add_argument(
        "--only",
        help="scenario number or slug fragment, e.g. 05 or duplicate",
    )
    parser.add_argument(
        "--variant",
        choices=("clean", "scanlike", "both"),
        default="both",
        help="variant(s) to run (default: both)",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="keep the temporary database and upload store for inspection",
    )
    args = parser.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

    temp = _prepare_environment()
    variants = ["clean", "scanlike"] if args.variant == "both" else [args.variant]
    try:
        code = run_pack(args.pack.resolve(), args.only, variants)
    finally:
        if args.keep:
            print(f"\nTemporary verification data kept at {temp}")
        else:
            shutil.rmtree(temp, ignore_errors=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
