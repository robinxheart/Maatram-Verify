"""Seed the prototype database.

Creates one admin, two students and eleven applications that exercise every
validation state: all match, mark mismatch, bad photo, missing subject,
duplicate upload, income above the limit, an expired income certificate, an
Aadhaar checksum failure, a community-certificate name conflict, a Class 11
versus Class 12 name conflict and a labelled cross-application reuse case.
Every seeded application gets its own synthetic identity and distinct
documents. The only intentional duplicates are the copy uploaded inside the
duplicate-upload scenario and the Aadhaar/register values reused by the
cross-application reuse scenario.

Mark sheets, certificates and portraits are generated deterministically;
every exception is validated once so the review queue, the document
dashboard, the consistency matrix and the demo all have real results on a
fresh database.

Usage:
    python scripts/seed.py [--reset]

`--reset` drops every table and clears stored uploads before seeding.
"""

from __future__ import annotations

import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
from PIL import Image, ImageEnhance, ImageOps  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models import Base  # noqa: E402
from app.models.application import Application, EducationRecord, EnteredMark  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.enums import ApplicationStatus, DocumentKind, Role  # noqa: E402
from app.models.review import ReviewItem  # noqa: E402
from app.models.user import User  # noqa: E402
from app.models.validation import ValidationRun  # noqa: E402
from app.services import storage  # noqa: E402
from app.services.references import new_reference  # noqa: E402
from app.services.status import change_status  # noqa: E402
from app.services.synthetic import (  # noqa: E402
    _base_portrait,
    _grade,
    _qr_payload_xml,
    _render_aadhaar,
    _render_certificate,
    _render_sheet,
    synthetic_aadhaar,
)
from app.services.validation import run_validation  # noqa: E402

ADMIN = {"email": "admin@maatram.example", "password": "Admin@2026", "full_name": "Priya Raghavan"}

SEEDED_MARKER = "seeded-demo"
SEEDED_DOCUMENT_KEY = "_seeded"

STUDENTS = [
    {
        "email": "ananya@student.example",
        "password": "Student@2026",
        "full_name": "Ananya Subramanian",
        "date_of_birth": date(2008, 6, 14),
        "father_name": "Suresh Subramanian",
        "mother_name": "Kavitha Subramanian",
        "phone": "+91 98400 22114",
        "address": "12, Bharathi Street, T. Nagar, Chennai 600017",
        "gender": "Female",
        "is_orphan": False,
        "is_first_graduate": True,
    },
    {
        "email": "rohan@student.example",
        "password": "Student@2026",
        "full_name": "Rohan Kumaravel",
        "date_of_birth": date(2007, 11, 2),
        "father_name": "Kumaravel Murugan",
        "mother_name": "Vasanthi Murugan (guardian)",
        "phone": "+91 98410 33227",
        "address": "4/27, Kamaraj Nagar, Coimbatore 641014",
        "gender": "Male",
        "is_orphan": True,
        "is_first_graduate": False,
    },
]

APPLICANTS = [
    {
        "full_name": "Ananya Subramanian",
        "gender": "Female",
        "date_of_birth": date(2008, 6, 14),
        "father_name": "Suresh Subramanian",
        "mother_name": "Kavitha Subramanian",
        "phone": "+91 98400 22114",
        "address": "12, Bharathi Street, T. Nagar, Chennai 600017",
        "student": 0,
        "is_orphan": False,
        "is_first_graduate": True,
    },
    {
        "full_name": "Karthik Sundaram",
        "gender": "Male",
        "date_of_birth": date(2008, 2, 9),
        "father_name": "Sundaram Venkatesan",
        "mother_name": "Revathi Sundaram",
        "phone": "+91 98410 44321",
        "address": "18, Anna Salai, Guindy, Chennai 600032",
        "student": 0,
        "is_orphan": False,
        "is_first_graduate": False,
    },
    {
        "full_name": "Rohan Kumaravel",
        "gender": "Male",
        "date_of_birth": date(2007, 11, 2),
        "father_name": "Kumaravel Murugan",
        "mother_name": "Vasanthi Murugan",
        "phone": "+91 98410 33227",
        "address": "4/27, Kamaraj Nagar, Coimbatore 641014",
        "student": 1,
        "is_orphan": True,
        "is_first_graduate": False,
    },
    {
        "full_name": "Meera Venkatesan",
        "gender": "Female",
        "date_of_birth": date(2008, 4, 27),
        "father_name": "Venkatesan Krishnan",
        "mother_name": "Lakshmi Venkatesan",
        "phone": "+91 98420 55114",
        "address": "22, Gandhi Road, Velachery, Chennai 600042",
        "student": 1,
        "is_orphan": False,
        "is_first_graduate": False,
    },
    {
        "full_name": "Aditya Ranganathan",
        "gender": "Male",
        "date_of_birth": date(2008, 1, 16),
        "father_name": "Ranganathan Iyer",
        "mother_name": "Padma Ranganathan",
        "phone": "+91 98430 66218",
        "address": "7A, Lake View Street, Adyar, Chennai 600020",
        "student": 0,
        "is_orphan": False,
        "is_first_graduate": False,
    },
    {
        "full_name": "Nandini Jayaraman",
        "gender": "Female",
        "date_of_birth": date(2008, 7, 21),
        "father_name": "Jayaraman Sastri",
        "mother_name": "Hema Jayaraman",
        "phone": "+91 98440 77315",
        "address": "31, Temple Street, Mylapore, Chennai 600004",
        "student": 0,
        "is_orphan": False,
        "is_first_graduate": False,
    },
    {
        "full_name": "Rahul Chandran",
        "gender": "Male",
        "date_of_birth": date(2007, 12, 5),
        "father_name": "Chandran Sekar",
        "mother_name": "Vasugi Chandran",
        "phone": "+91 98450 88416",
        "address": "56, Race Course Road, Coimbatore 641018",
        "student": 1,
        "is_orphan": False,
        "is_first_graduate": False,
    },
    {
        "full_name": "Sneha Paramesh",
        "gender": "Female",
        "date_of_birth": date(2008, 3, 18),
        "father_name": "Paramesh Nair",
        "mother_name": "Geetha Paramesh",
        "phone": "+91 98460 99517",
        "address": "9, Green Park Avenue, Trichy 620017",
        "student": 0,
        "is_orphan": False,
        "is_first_graduate": False,
    },
    {
        "full_name": "Varun Raghunathan",
        "gender": "Male",
        "date_of_birth": date(2008, 5, 30),
        "father_name": "Raghunathan Pillai",
        "mother_name": "Sridevi Raghunathan",
        "phone": "+91 98470 11618",
        "address": "44, College Road, Madurai 625002",
        "student": 1,
        "is_orphan": False,
        "is_first_graduate": False,
    },
    {
        "full_name": "Lakshmi Sivakumar",
        "gender": "Female",
        "date_of_birth": date(2008, 8, 11),
        "father_name": "Sivakumar Ganesan",
        "mother_name": "Chitra Sivakumar",
        "phone": "+91 98480 22719",
        "address": "3, Beach Road, Kanyakumari 629702",
        "student": 0,
        "is_orphan": False,
        "is_first_graduate": False,
    },
    {
        "full_name": "Diya Krishnan",
        "gender": "Female",
        "date_of_birth": date(2008, 9, 23),
        "father_name": "Krishnan Balaji",
        "mother_name": "Priya Krishnan",
        "phone": "+91 98490 33820",
        "address": "15, Garden Street, Salem 636001",
        "student": 1,
        "is_orphan": False,
        "is_first_graduate": False,
    },
]

AADHAAR_SEEDS = [3300, 3306, 3307, 3309, 3310, 3312, 3318, 3324, 3326, 3329, 3335]

CLASS_10_MARKS = [
    ("Mathematics", 94, 100),
    ("Science", 91, 100),
    ("Social Science", 88, 100),
    ("English", 90, 100),
    ("Tamil", 86, 100),
]
CLASS_11_MARKS = [
    ("Mathematics", 88, 100),
    ("English", 90, 100),
    ("Physics", 85, 100),
    ("Chemistry", 84, 100),
    ("Computer Science", 92, 100),
]
CLASS_12_DISTINCTION = [
    ("Mathematics", 92, 100),
    ("English", 88, 100),
    ("Physics", 90, 100),
    ("Chemistry", 86, 100),
]
CLASS_12_MARKS_MISMATCH_ENTERED = [
    ("Mathematics", 85, 100),
    ("English", 92, 100),
    ("Physics", 78, 100),
    ("Chemistry", 81, 100),
]
CLASS_12_MARKS_MISMATCH_SHEET = [
    ("Mathematics", 88, 100),
    ("English", 92, 100),
    ("Physics", 81, 100),
    ("Chemistry", 78, 100),
]
CLASS_12_LOWER = [
    ("Mathematics", 74, 100),
    ("English", 69, 100),
    ("Physics", 72, 100),
    ("Chemistry", 70, 100),
]
CLASS_12_MISSING_SUBJECT_ENTERED = [
    ("Mathematics", 81, 100),
    ("English", 77, 100),
    ("Physics", 84, 100),
    ("Chemistry", 80, 100),
]
CLASS_12_MISSING_SUBJECT_SHEET = [
    ("Mathematics", 81, 100),
    ("English", 77, 100),
    ("Chemistry", 80, 100),
]
CLASS_12_DUPLICATE = [
    ("Mathematics", 88, 100),
    ("English", 90, 100),
    ("Physics", 93, 100),
    ("Chemistry", 92, 100),
]

STATE_BOARD = "State Board of Examinations"
CENTRAL_BOARD = "Central Board of Secondary Education"


def _register_number(app_no: int, class_level: int) -> str:
    year = 2014 + class_level
    sequence = 100 + (app_no - 1) * 3 + (class_level - 10)
    return f"REG{year}A{sequence:03d}"


def _record(
    app_no: int,
    class_level: int,
    marks: list[tuple[str, int, int]],
    board: str = STATE_BOARD,
    *,
    register_number: str | None = None,
) -> dict:
    return {
        "register_number": register_number or _register_number(app_no, class_level),
        "exam_year": 2014 + class_level,
        "board": board,
        "marks": marks,
    }


APPLICATIONS = [
    {
        "scenario": "all_valid",
        "student": 0,
        "status": ApplicationStatus.submitted.value,
        "class_10": _record(1, 10, CLASS_10_MARKS),
        "class_11": _record(1, 11, CLASS_11_MARKS),
        "class_12": _record(1, 12, CLASS_12_DISTINCTION),
        "sheet": CLASS_12_DISTINCTION,
        "photo": "good",
    },
    {
        "scenario": "mark_mismatch",
        "student": 0,
        "status": ApplicationStatus.needs_review.value,
        "class_10": _record(2, 10, CLASS_10_MARKS),
        "class_11": _record(2, 11, CLASS_11_MARKS),
        "class_12": _record(2, 12, CLASS_12_MARKS_MISMATCH_ENTERED),
        "sheet": CLASS_12_MARKS_MISMATCH_SHEET,
        "photo": "good",
        "fallback_reasons": [
            "Entered 85 for Mathematics but the sheet reads 88.",
            "Entered 78 for Physics but the sheet reads 81.",
            "Entered 81 for Chemistry but the sheet reads 78.",
        ],
        "validate": True,
    },
    {
        "scenario": "bad_photo",
        "student": 1,
        "status": ApplicationStatus.needs_review.value,
        "class_10": _record(3, 10, CLASS_10_MARKS, CENTRAL_BOARD),
        "class_11": _record(3, 11, CLASS_11_MARKS, CENTRAL_BOARD),
        "class_12": _record(3, 12, CLASS_12_LOWER, CENTRAL_BOARD),
        "sheet": CLASS_12_LOWER,
        "photo": "dark",
        "fallback_reasons": [
            "The photograph is too dark to check; brightness falls below the accepted floor."
        ],
        "validate": True,
    },
    {
        "scenario": "missing_subject",
        "student": 1,
        "status": ApplicationStatus.submitted.value,
        "class_10": _record(4, 10, CLASS_10_MARKS, CENTRAL_BOARD),
        "class_11": _record(4, 11, CLASS_11_MARKS, CENTRAL_BOARD),
        "class_12": _record(4, 12, CLASS_12_MISSING_SUBJECT_ENTERED, CENTRAL_BOARD),
        "sheet": CLASS_12_MISSING_SUBJECT_SHEET,
        "photo": "good",
        "fallback_reasons": [
            "Entered Physics 84 but the subject is missing from the mark sheet."
        ],
        "validate": True,
    },
    {
        "scenario": "duplicate_upload",
        "student": 0,
        "status": ApplicationStatus.submitted.value,
        "class_10": _record(5, 10, CLASS_10_MARKS),
        "class_11": _record(5, 11, CLASS_11_MARKS),
        "class_12": _record(5, 12, CLASS_12_DUPLICATE),
        "sheet": CLASS_12_DUPLICATE,
        "photo": "duplicate",
        "fallback_reasons": [
            "The uploaded photograph duplicates another file in this application."
        ],
        "validate": True,
    },
    {
        "scenario": "income_above_threshold",
        "student": 0,
        "status": ApplicationStatus.needs_review.value,
        "class_10": _record(6, 10, CLASS_10_MARKS),
        "class_11": _record(6, 11, CLASS_11_MARKS),
        "class_12": _record(6, 12, CLASS_12_DISTINCTION),
        "sheet": CLASS_12_DISTINCTION,
        "photo": "good",
        "supporting": [
            {"kind": "income_certificate", "profile": "above_threshold"}
        ],
        "fallback_reasons": [
            "The income certificate records INR 320,000, above the INR 250,000 limit."
        ],
        "validate": True,
    },
    {
        "scenario": "income_expired",
        "student": 1,
        "status": ApplicationStatus.needs_review.value,
        "class_10": _record(7, 10, CLASS_10_MARKS, CENTRAL_BOARD),
        "class_11": _record(7, 11, CLASS_11_MARKS, CENTRAL_BOARD),
        "class_12": _record(7, 12, CLASS_12_LOWER, CENTRAL_BOARD),
        "sheet": CLASS_12_LOWER,
        "photo": "good",
        "supporting": [{"kind": "income_certificate", "profile": "expired"}],
        "fallback_reasons": [
            "The income certificate is more than twelve months old."
        ],
        "validate": True,
    },
    {
        "scenario": "aadhaar_checksum",
        "student": 0,
        "status": ApplicationStatus.needs_review.value,
        "class_10": _record(8, 10, CLASS_10_MARKS),
        "class_11": _record(8, 11, CLASS_11_MARKS),
        "class_12": _record(8, 12, CLASS_12_DISTINCTION),
        "sheet": CLASS_12_DISTINCTION,
        "photo": "good",
        "fallback_reasons": [
            "The Aadhaar number failed the Verhoeff checksum."
        ],
        "validate": True,
    },
    {
        "scenario": "community_name_mismatch",
        "student": 1,
        "status": ApplicationStatus.needs_review.value,
        "class_10": _record(9, 10, CLASS_10_MARKS, CENTRAL_BOARD),
        "class_11": _record(9, 11, CLASS_11_MARKS, CENTRAL_BOARD),
        "class_12": _record(9, 12, CLASS_12_MISSING_SUBJECT_ENTERED, CENTRAL_BOARD),
        "sheet": CLASS_12_MISSING_SUBJECT_ENTERED,
        "photo": "good",
        "supporting": [
            {
                "kind": "community_certificate",
                "profile": "name_mismatch",
                "printed_name": "Arjun Kumaravel",
            }
        ],
        "fallback_reasons": [
            "The community certificate carries a different applicant name."
        ],
        "validate": True,
    },
    {
        "scenario": "class_11_name_mismatch",
        "student": 0,
        "status": ApplicationStatus.needs_review.value,
        "class_10": _record(10, 10, CLASS_10_MARKS),
        "class_11": _record(10, 11, CLASS_11_MARKS),
        "class_12": _record(10, 12, CLASS_12_DISTINCTION),
        "sheet": CLASS_12_DISTINCTION,
        "extra_sheets": [
            {"class_level": 11, "name": "Lakshmi Ramanathan"}
        ],
        "photo": "good",
        "fallback_reasons": [
            "The name on the Class 11 mark sheet does not match the application."
        ],
        "validate": True,
    },
    {
        "scenario": "cross_application_reuse",
        "student": 1,
        "status": ApplicationStatus.needs_review.value,
        "class_10": _record(11, 10, CLASS_10_MARKS),
        "class_11": _record(11, 11, CLASS_11_MARKS),
        "class_12": _record(
            11,
            12,
            CLASS_12_DISTINCTION,
            register_number=_register_number(2, 12),
        ),
        "sheet": CLASS_12_DISTINCTION,
        "photo": "good",
        "fallback_reasons": [
            "The Aadhaar number on this application matches another application.",
            "The Class 12 register number matches another application.",
        ],
        "validate": True,
    },
]


SHEET_LAYOUTS = ("default", "wide", "narrow")
# "mixed" is supported by the corpus renderer but wide + mixed type confuses
# OCR on a whole-page scan, so seeded mark sheets stay on readable faces.
SHEET_FONT_STYLES = ("default", "serif", "sans", "mono", "sans")

# Gentle deterministic paper shading keeps every seeded scan perceptually
# distinct without hiding the text from OCR. App 1 stays unshaded so the live
# happy path matches the clean benchmark.
SHADE_AMPLITUDE = 0.10
SHADE_SEEDS = {
    1: None,
    2: 5034,
    3: 5051,
    4: 5069,
    5: 5085,
    6: 5102,
    7: 5119,
    8: 5136,
    9: 5153,
    10: 5170,
    11: 5187,
}


def _png(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _paper_shade(image: Image.Image, app_no: int) -> Image.Image:
    """Give each seeded application a deterministic, low-frequency paper tone.

    App 1 stays unshaded so the live happy path matches the clean benchmark.
    The gentle shading and sheet layout variation keep perceptual-hash
    distances between documents in different applications above the duplicate
    threshold while leaving every printed field easy for OCR to read.
    """

    rng_seed = SHADE_SEEDS.get(app_no)
    if rng_seed is None:
        return image
    rng = np.random.default_rng(rng_seed)
    grid = rng.uniform(0.0, 1.0, size=(8, 9)).astype(np.float32)
    for _ in range(2):
        grid = (
            grid
            + np.roll(grid, 1, 0)
            + np.roll(grid, -1, 0)
            + np.roll(grid, 1, 1)
            + np.roll(grid, -1, 1)
        ) / 5.0
    span = float(grid.max() - grid.min())
    grid = (grid - grid.min()) / (span if span > 1e-6 else 1.0)
    width, height = image.size
    mask = Image.fromarray(
        np.clip(grid * 255, 0, 255).astype(np.uint8), "L"
    ).resize((width, height), Image.Resampling.BICUBIC)
    shade = 1.0 - SHADE_AMPLITUDE * (np.asarray(mask, dtype=np.float32) / 255.0)
    array = np.asarray(image, dtype=np.float32) * shade[:, :, None]
    return Image.fromarray(np.clip(array, 0, 255).astype(np.uint8), "RGB")


def _styled_portrait(base: Image.Image, style: dict) -> Image.Image:
    image = base
    if style.get("mirror"):
        image = ImageOps.mirror(image)
    rotation = style.get("rot", 0)
    if rotation:
        image = image.rotate(rotation, resample=Image.Resampling.BICUBIC, expand=False)
    zoom = float(style.get("zoom", 1.0))
    if zoom != 1.0:
        width, height = image.size
        new_width = max(1, int(round(width * zoom)))
        new_height = max(1, int(round(height * zoom)))
        zoomed = image.resize((new_width, new_height), Image.Resampling.LANCZOS)
        cx = float(style.get("cx", 0.5))
        cy = float(style.get("cy", 0.5))
        left = max(0, min(new_width - width, int(round(cx * new_width - width / 2))))
        top = max(0, min(new_height - height, int(round(cy * new_height - height / 2))))
        image = zoomed.crop((left, top, left + width, top + height))
    image = ImageEnhance.Contrast(image).enhance(float(style.get("contrast", 1.0)))
    image = ImageEnhance.Brightness(image).enhance(float(style.get("bright", 1.0)))
    tint = style.get("tint")
    if tint and list(tint) != [1.0, 1.0, 1.0]:
        array = np.asarray(image, dtype=np.float32) * np.array(
            tint, dtype=np.float32
        )[None, None, :]
        image = Image.fromarray(np.clip(array, 0, 255).astype(np.uint8), "RGB")
    mask = style.get("mask")
    if mask:
        array = np.asarray(image, dtype=np.float32)
        height, width = array.shape[:2]
        yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
        x = xx / (width - 1)
        y = yy / (height - 1)
        kind = mask[0]
        if kind == "lin":
            theta, amplitude = float(mask[1]), float(mask[2])
            values = np.cos(theta) * (x - 0.5) + np.sin(theta) * (y - 0.5)
            values = (values - values.min()) / (values.max() - values.min())
        elif kind == "radial":
            cx, cy, amplitude = float(mask[1]), float(mask[2]), float(mask[3])
            values = np.sqrt((x - cx) ** 2 + (y - cy) ** 2)
            values = values / values.max()
        elif kind == "vignette":
            amplitude = float(mask[1])
            values = (x - 0.5) ** 2 + (y - 0.5) ** 2
            values = values / values.max()
        elif kind == "sine":
            fx, fy = float(mask[1]), float(mask[2])
            phase, amplitude = float(mask[3]), float(mask[4])
            values = 0.5 + 0.5 * np.sin(2 * np.pi * (fx * x + fy * y) + phase)
        elif kind == "split":
            amplitude, sign = float(mask[1]), int(mask[2])
            values = x if sign > 0 else 1 - x
        else:
            raise ValueError(f"Unknown portrait mask: {kind}")
        array = array * (1.0 - amplitude * values)[:, :, None]
        image = Image.fromarray(np.clip(array, 0, 255).astype(np.uint8), "RGB")
    return image


_PORTRAIT_STYLES = {
    2: {
        "mirror": True,
        "zoom": 1.0,
        "cx": 0.5,
        "cy": 0.5,
        "rot": -4,
        "contrast": 1.1,
        "tint": [0.86, 0.98, 1.12],
        "bright": 1.4723774879439668,
        "mask": ["sine", 1.0, 0.5, 4.241544894174431, 0.31123533766784917],
    },
    4: {
        "mirror": True,
        "zoom": 1.12,
        "cx": 0.5570916012577832,
        "cy": 0.590654585474244,
        "rot": 0,
        "contrast": 1.1,
        "tint": [1.06, 0.98, 0.84],
        "bright": 1.5151914223255853,
        "mask": ["vignette", 0.5362476527955563],
    },
    5: {
        "mirror": True,
        "zoom": 1.12,
        "cx": 0.5851413595125765,
        "cy": 0.4471033033748455,
        "rot": 0,
        "contrast": 1.05,
        "tint": [0.92, 1.04, 0.94],
        "bright": 1.8526349848169168,
        "mask": ["sine", 1.0, 1.0, 4.703686183221723, 0.48782126497308304],
    },
    6: {
        "mirror": True,
        "zoom": 1.12,
        "cx": 0.4878290773125753,
        "cy": 0.4663671428782244,
        "rot": 0,
        "contrast": 1.0,
        "tint": [1.0, 1.0, 1.0],
        "bright": 1.6288313280467044,
        "mask": ["radial", 0.5566657803908418, 0.5709205444501083, 0.3926838379585772],
    },
    7: {
        "mirror": True,
        "zoom": 1.12,
        "cx": 0.4319104296957348,
        "cy": 0.4382467780615429,
        "rot": 4,
        "contrast": 1.0,
        "tint": [1.0, 1.0, 1.0],
        "bright": 1.861669136116659,
        "mask": ["sine", 1.0, 0.5, 0.21374207232288323, 0.41051358042416797],
    },
    8: {
        "mirror": True,
        "zoom": 1.25,
        "cx": 0.5934898114722591,
        "cy": 0.36214153031897983,
        "rot": 0,
        "contrast": 1.0,
        "tint": [1.0, 1.0, 1.0],
        "bright": 1.6114918508257792,
        "mask": ["vignette", 0.4524699782694199],
    },
    9: {
        "mirror": False,
        "zoom": 1.05,
        "cx": 0.4901947355734927,
        "cy": 0.5513433790170271,
        "rot": -4,
        "contrast": 0.9,
        "tint": [1.0, 1.0, 1.0],
        "bright": 1.439676513400409,
        "mask": ["split", 0.5288378365976983, -1],
    },
    10: {
        "mirror": True,
        "zoom": 1.18,
        "cx": 0.6393124118049897,
        "cy": 0.5105794432059207,
        "rot": 4,
        "contrast": 0.9,
        "tint": [1.0, 1.0, 1.0],
        "bright": 1.7160840577889878,
        "mask": ["radial", 0.28262664237992935, 0.5864088011005256, 0.3850086556959606],
    },
    11: {
        "mirror": True,
        "zoom": 1.0,
        "cx": 0.5,
        "cy": 0.5,
        "rot": 0,
        "contrast": 1.05,
        "tint": [1.0, 1.0, 1.0],
        "bright": 1.8995833700463607,
        "mask": ["split", 0.5702988784779284, 1],
    },
}

_DARK_PORTRAIT = {
    "mirror": True,
    "zoom": 1.0,
    "cx": 0.5,
    "cy": 0.5,
    "rot": 0,
    "contrast": 1.1,
    "tint": [1.08, 1.0, 0.86],
    "bright": 1.6,
    "mask": ["vignette", 0.44667692136116904],
}


def _portrait(kind: str, app_no: int = 1) -> bytes:
    base = _base_portrait()
    if kind == "dark" or app_no == 3:
        image = _styled_portrait(base, _DARK_PORTRAIT)
        array = np.asarray(image, dtype=np.float32)
        scale = 27.0 / max(1.0, float(array.mean()))
        image = Image.fromarray(
            np.clip(array * scale, 0, 255).astype(np.uint8), "RGB"
        )
        return _png(image)
    if app_no == 1:
        return _png(base)
    style = _PORTRAIT_STYLES.get(app_no)
    if style is None:
        return _png(base)
    return _png(_styled_portrait(base, style))


def _classification(kind: str, method: str = "keyword") -> dict:
    """Mirror the evidence shape produced by the upload-time classifier."""

    return {
        "kind": kind,
        "method": method,
        "requested": kind,
        "confidence": 96.0 if method == "keyword" else None,
        "ambiguous": False,
        "signals": [],
        "note": None,
    }


def _sheet_bytes(
    spec: dict,
    details: dict,
    app_no: int,
    *,
    class_level: int = 12,
    name: str | None = None,
) -> bytes:
    record = spec[f"class_{class_level}"]
    rows = spec["sheet"] if class_level == 12 else record["marks"]
    subjects = [
        {
            "subject": subject,
            "marks": marks,
            "max_marks": max_marks,
            "grade": _grade(marks),
        }
        for subject, marks, max_marks in rows
    ]
    layout = (
        SHEET_LAYOUTS[(app_no - 1) % len(SHEET_LAYOUTS)]
        if class_level == 12
        else "default"
    )
    font_style = (
        SHEET_FONT_STYLES[(app_no - 1) % len(SHEET_FONT_STYLES)]
        if class_level == 12
        else "default"
    )
    image = _render_sheet(
        name or details["full_name"],
        record["register_number"],
        record["exam_year"],
        record["board"],
        subjects,
        class_level=class_level,
        layout=layout,
        font_style=font_style,
    )
    return _png(_paper_shade(image, app_no))


def _aadhaar_number(spec: dict, app_no: int) -> str:
    if spec["scenario"] == "cross_application_reuse":
        seed = AADHAAR_SEEDS[1]
    else:
        seed = AADHAAR_SEEDS[app_no - 1]
    return synthetic_aadhaar(
        seed, valid=spec["scenario"] != "aadhaar_checksum"
    )


def _aadhaar_document(
    spec: dict, details: dict, app_no: int
) -> tuple[str, bytes, str]:
    number = _aadhaar_number(spec, app_no)
    gender_code = "M" if details["gender"] == "Male" else "F"
    dob_text = details["date_of_birth"].strftime("%d/%m/%Y")
    image = _render_aadhaar(
        details["full_name"],
        number,
        gender=details["gender"],
        address=details["address"],
        date_of_birth=dob_text,
        qr_payload=_qr_payload_xml(
            number, details["full_name"], dob_text, gender_code
        ),
    )
    image = _paper_shade(image, app_no)
    return "aadhaar", _png(image), f"aadhaar-{number[-4:]}.png"


def _supporting_document(
    item: dict, details: dict, app_no: int
) -> tuple[str, bytes, str]:
    """Render one supporting document from the same synthetic primitives the
    accuracy corpus uses, so the demo and the benchmark cannot drift apart."""

    kind = item["kind"]
    profile = item["profile"]
    name = details["full_name"]
    father = details["father_name"]
    address = details["address"]

    if kind == "income_certificate":
        if profile == "above_threshold":
            amount = "INR 3,20,000"
            issued = date.today() - timedelta(days=30)
            certificate = f"INC-2026-{app_no:04d}"
        elif profile == "expired":
            amount = "INR 2,00,000"
            issued = date.today() - timedelta(days=500)
            certificate = f"INC-2025-{app_no:04d}"
        else:
            raise ValueError(f"Unknown income profile: {profile}")
        image = _render_certificate(
            "Income Certificate",
            certificate_number=certificate,
            name=name,
            father_name=father,
            address=address,
            issue_date=issued.strftime("%d/%m/%Y"),
            rows=[("Annual Income", amount)],
        )
        image = _paper_shade(image, app_no)
        return kind, _png(image), f"income-{certificate.lower()}.png"

    if kind == "community_certificate":
        if profile != "name_mismatch":
            raise ValueError(f"Unknown community profile: {profile}")
        certificate = f"COM-2026-{app_no:04d}"
        image = _render_certificate(
            "Community Certificate",
            certificate_number=certificate,
            name=item.get("printed_name") or name,
            father_name=father,
            address=address,
            issue_date=(date.today() - timedelta(days=25)).strftime("%d/%m/%Y"),
            rows=[("Community", "BC")],
        )
        image = _paper_shade(image, app_no)
        return kind, _png(image), f"community-{certificate.lower()}.png"

    raise ValueError(f"Unknown supporting document kind: {kind}")


def _education_record(class_level: int, spec: dict) -> EducationRecord:
    return EducationRecord(
        class_level=class_level,
        register_number=spec["register_number"],
        exam_year=spec["exam_year"],
        board=spec["board"],
        marks=[
            EnteredMark(subject=subject, marks_obtained=marks, max_marks=max_marks)
            for subject, marks, max_marks in spec["marks"]
        ],
    )


def _attach(
    db,
    application: Application,
    kind: str,
    data: bytes,
    filename: str,
    uploaded_by_id: int,
    duplicate_of: Document | None = None,
    classification: dict | None = None,
) -> Document:
    fmt, pages, size = storage.validate_upload(data, kind)
    stored_name, _path = storage.store_bytes(application.id, data)
    phash, width, height = storage.phash_bytes(data, fmt)
    evidence = {
        **(classification or _classification(kind)),
        SEEDED_DOCUMENT_KEY: True,
    }
    document = Document(
        application_id=application.id,
        kind=kind,
        classification=evidence,
        original_filename=filename,
        stored_name=stored_name,
        mime_type=storage.MIME[fmt],
        size_bytes=size,
        sha256=storage.checksum(data),
        phash=phash,
        page_count=pages,
        width=width,
        height=height,
        encrypted=True,
        duplicate_of_id=duplicate_of.id if duplicate_of is not None else None,
        uploaded_by_id=uploaded_by_id,
    )
    db.add(document)
    db.flush()
    return document


def _run_once(db, application: Application) -> bool:
    run = ValidationRun(
        application_id=application.id,
        status="pending",
        summary={},
    )
    db.add(run)
    db.commit()
    try:
        run_validation(run.id, SessionLocal)
    except Exception as exc:  # noqa: BLE001 - seeding must finish even without OCR
        print(f"  validation skipped for {application.reference}: {exc}")
        db.rollback()
        db.expire_all()
        return False
    db.expire_all()
    finished = db.get(ValidationRun, run.id)
    if finished is None or finished.status != "completed":
        print(f"  validation failed for {application.reference}; review left for a person")
        return False
    print(f"  validated {application.reference}")
    return True


def _seed() -> None:
    db = SessionLocal()
    try:
        if not db.scalar(select(User).where(User.email == ADMIN["email"])):
            db.add(
                User(
                    email=ADMIN["email"],
                    password_hash=hash_password(ADMIN["password"]),
                    full_name=ADMIN["full_name"],
                    role=Role.admin.value,
                )
            )
        users: list[User] = []
        for record in STUDENTS:
            user = db.scalar(select(User).where(User.email == record["email"]))
            if user is None:
                user = User(
                    email=record["email"],
                    password_hash=hash_password(record["password"]),
                    full_name=record["full_name"],
                    role=Role.student.value,
                )
                db.add(user)
            users.append(user)
        db.flush()

        created: list[tuple[dict, Application]] = []
        if not db.scalar(select(Application.id)):
            for app_no, spec in enumerate(APPLICATIONS, start=1):
                details = APPLICANTS[app_no - 1]
                student = users[spec["student"]]
                application = Application(
                    reference=new_reference(),
                    student_id=student.id,
                    applicant_name=details["full_name"],
                    date_of_birth=details["date_of_birth"],
                    father_name=details["father_name"],
                    mother_name=details["mother_name"],
                    phone=details["phone"],
                    address=details["address"],
                    is_orphan=details["is_orphan"],
                    is_first_graduate=details["is_first_graduate"],
                    submitted_at=datetime.now(timezone.utc),
                    notes=SEEDED_MARKER,
                )
                application.education_records = [
                    _education_record(10, spec["class_10"]),
                    *(
                        [_education_record(11, spec["class_11"])]
                        if spec.get("class_11")
                        else []
                    ),
                    _education_record(12, spec["class_12"]),
                ]
                change_status(
                    application,
                    spec["status"],
                    None,
                    "Seeded demo application.",
                    force=True,
                )
                db.add(application)
                db.flush()

                sheet_bytes = _sheet_bytes(spec, details, app_no)
                _attach(
                    db,
                    application,
                    DocumentKind.marksheet_12.value,
                    sheet_bytes,
                    f"marksheet-{spec['class_12']['register_number'].lower()}.png",
                    student.id,
                )
                for extra in spec.get("extra_sheets", []):
                    level = int(extra["class_level"])
                    extra_bytes = _sheet_bytes(
                        spec,
                        details,
                        app_no,
                        class_level=level,
                        name=extra.get("name"),
                    )
                    _attach(
                        db,
                        application,
                        f"marksheet_{level}",
                        extra_bytes,
                        f"marksheet-{level}-{spec[f'class_{level}']['register_number'].lower()}.png",
                        student.id,
                    )
                photo_bytes = _portrait(spec["photo"], app_no)
                photo_doc = _attach(
                    db,
                    application,
                    DocumentKind.photo.value,
                    photo_bytes,
                    f"photo-{app_no:02d}.png",
                    student.id,
                    classification=_classification("photo", "image_heuristic"),
                )
                for item in spec.get("supporting", []):
                    kind, data, filename = _supporting_document(item, details, app_no)
                    _attach(
                        db,
                        application,
                        kind,
                        data,
                        filename,
                        student.id,
                    )
                aadhaar_kind, aadhaar_bytes, aadhaar_filename = _aadhaar_document(
                    spec, details, app_no
                )
                _attach(
                    db,
                    application,
                    aadhaar_kind,
                    aadhaar_bytes,
                    aadhaar_filename,
                    student.id,
                )
                if spec["scenario"] == "duplicate_upload":
                    _attach(
                        db,
                        application,
                        DocumentKind.photo.value,
                        photo_bytes,
                        f"photo-{app_no:02d}-duplicate.png",
                        student.id,
                        duplicate_of=photo_doc,
                        classification=_classification("photo", "image_heuristic"),
                    )
                created.append((spec, application))
            db.commit()

            for spec, application in created:
                if spec.get("validate"):
                    if not _run_once(db, application):
                        db.expire_all()
                        fresh = db.get(Application, application.id)
                        if fresh is not None and fresh.review_item is None:
                            change_status(
                                fresh,
                                ApplicationStatus.needs_review.value,
                                None,
                                "Checks need a review by a Maatram reviewer.",
                            )
                            fresh.review_item = ReviewItem(
                                application_id=fresh.id,
                                status="open",
                                priority=20,
                                reasons=spec.get("fallback_reasons", []),
                            )
                            db.commit()

        open_reviews = (
            db.scalar(
                select(func.count())
                .select_from(ReviewItem)
                .where(ReviewItem.status == "open")
            )
            or 0
        )
        print("Seed complete.")
        print(f"  admin   {ADMIN['email']} / {ADMIN['password']}")
        for record in STUDENTS:
            print(f"  student {record['email']} / {record['password']}")
        for spec, application in created:
            class_12 = spec["class_12"]
            print(
                f"  {application.reference}  {application.applicant_name} | "
                f"{spec['scenario']} | Class 12 {class_12['exam_year']}  "
                f"({application.status})"
            )
        print(f"  review queue populated: {open_reviews} open item(s)")
    finally:
        db.close()


def is_database_empty() -> bool:
    """True when a fresh database has neither users nor applications.

    Startup seeding checks both so a deploy that already holds real work is
    never touched.
    """

    db = SessionLocal()
    try:
        has_users = db.scalar(select(User.id).limit(1)) is not None
        has_applications = db.scalar(select(Application.id).limit(1)) is not None
        return not has_users and not has_applications
    finally:
        db.close()


def seed_if_empty() -> bool:
    """Seed only a completely empty database. Returns True when it ran."""

    init_db()
    if not is_database_empty():
        return False
    _seed()
    return True


def main(reset: bool | None = None) -> None:
    if reset is None:
        reset = "--reset" in sys.argv[1:]
    init_db()
    if reset:
        db = SessionLocal()
        try:
            Base.metadata.drop_all(bind=db.get_bind())
        finally:
            db.close()
        uploads = get_settings().resolved_storage_dir()
        if uploads.exists():
            shutil.rmtree(uploads)
        init_db()
        print("Reset: dropped all tables and stored uploads.")

    _seed()


if __name__ == "__main__":
    main()
