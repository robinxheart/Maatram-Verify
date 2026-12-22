"""Build the self-contained, fully synthetic ``demo_documents`` pack.

Every person, school, board, certificate number and Aadhaar-shaped number in
this pack is invented. The images are drawn from primitives in this file; no
real photograph, student record or government document is copied.

Run from ``backend/``::

    python scripts/make_demo_pack.py
    python scripts/verify_demo_pack.py

The generator writes ten numbered scenario folders at the repository root.
Each scenario has a ``clean/`` and a ``scanlike/`` set of the files it needs,
plus ``form_values.txt`` (the exact application-form values, in form order) and
``expected_result.md`` (the concrete expected outcome and a machine-readable
JSON block consumed by the verifier).

The layout deliberately differs from ``app/services/synthetic.py``: the
accuracy corpus is a benchmark, this pack is a presentation aid. Only the font
helpers and grade convention are reused.
"""

from __future__ import annotations

import json
import random
import shutil
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Iterable

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps
from rapidfuzz import fuzz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.synthetic import _font, _grade  # noqa: E402
from app.services.subjects import clean  # noqa: E402
from app.validators.aadhaar import verhoeff_checksum_digit  # noqa: E402

SEED = 2601
REPO_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_ROOT = REPO_ROOT / "demo_documents"

SAMPLE_TEXT = "SAMPLE DOCUMENT - SYNTHETIC DATA - NOT VALID"
PAPER = (252, 250, 244)
INK = (32, 31, 27)
MUTED = (106, 101, 91)
FAINT = (148, 142, 130)
LINE = (201, 195, 181)
WARM = (242, 237, 226)
WHITE = (255, 255, 255)
MAROON = (137, 49, 36)
TEAL = (33, 91, 82)
INDIGO = (54, 66, 111)
GREEN = (45, 96, 61)
ORANGE = (196, 109, 38)

SSC_SUBJECTS = ("Mathematics", "Science", "Social Science", "English", "Tamil")
HSC_SUBJECTS = ("Mathematics", "English", "Physics", "Chemistry", "Computer Science")

FILE_KINDS = {
    "profile.jpg": "photo",
    "aadhaar.jpg": "aadhaar",
    "income.jpg": "income_certificate",
    "community.jpg": "community_certificate",
    "first_graduate.jpg": "first_graduate_certificate",
    "marksheet_10.jpg": "marksheet_10",
    "marksheet_11.jpg": "marksheet_11",
    "marksheet_12.jpg": "marksheet_12",
}


# ---------------------------------------------------------------------------
# Scenario model
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Subject:
    name: str
    marks: int
    maximum: int = 100


@dataclass(slots=True)
class ClassRecord:
    level: int
    register_number: str
    exam_year: int
    board: str
    subjects: list[Subject]


@dataclass(slots=True)
class Supporting:
    certificate_number: str
    issue_date: str
    father_name: str
    address: str
    value: str
    printed_name: str | None = None


@dataclass(slots=True)
class Scenario:
    number: str
    slug: str
    title: str
    purpose: str
    student: dict[str, Any]
    classes: dict[int, ClassRecord]
    sheets: dict[int, ClassRecord] = field(default_factory=dict)
    sheet_names: dict[int, str] = field(default_factory=dict)
    copy_sheet_from: dict[int, int] = field(default_factory=dict)
    photo: str = "good"
    aadhaar: dict[str, Any] | None = None
    income: Supporting | None = None
    community: Supporting | None = None
    first_graduate: Supporting | None = None
    notes: list[str] = field(default_factory=list)
    expected: dict[str, Any] = field(default_factory=dict)

    @property
    def files(self) -> list[str]:
        names = ["profile.jpg"]
        for name, value in (
            ("aadhaar.jpg", self.aadhaar),
            ("income.jpg", self.income),
            ("community.jpg", self.community),
            ("first_graduate.jpg", self.first_graduate),
        ):
            if value is not None:
                names.append(name)
        for level in sorted(self.classes):
            names.append(f"marksheet_{level}.jpg")
        return names


def _subjects(names: Iterable[str], marks: Iterable[int]) -> list[Subject]:
    return [Subject(name, int(mark)) for name, mark in zip(names, marks)]


def _aadhaar(seed: int, *, valid: bool = True) -> str:
    """A 12-digit, leading-1, never-issued number for the checksum paths."""

    rng = random.Random(seed)
    base = "1" + "".join(str(rng.randrange(10)) for _ in range(10))
    number = base + verhoeff_checksum_digit(base)
    if valid:
        return number
    return number[:-1] + str((int(number[-1]) + 1) % 10)


def _record(
    level: int,
    year: int,
    register: str,
    board: str,
    names: Iterable[str],
    marks: Iterable[int],
) -> ClassRecord:
    return ClassRecord(level, register, year, board, _subjects(names, marks))


def _student(
    name: str,
    dob: str,
    father: str,
    mother: str,
    phone: str,
    address: str,
    *,
    gender: str = "Female",
    first_graduate: bool = False,
    orphan: bool = False,
) -> dict[str, Any]:
    return {
        "name": name,
        "date_of_birth": dob,
        "father_name": father,
        "mother_name": mother,
        "phone": phone,
        "address": address,
        "gender": gender,
        "is_first_graduate": first_graduate,
        "is_orphan": orphan,
    }


def _classes(
    number: int,
    years: tuple[int, int, int],
    marks10: Iterable[int],
    marks11: Iterable[int],
    marks12: Iterable[int],
    *,
    hsc11: Iterable[str] = HSC_SUBJECTS,
    hsc12: Iterable[str] = HSC_SUBJECTS,
) -> dict[int, ClassRecord]:
    y10, y11, y12 = years
    return {
        10: _record(
            10,
            y10,
            f"KSB{y10}A{7000 + number:04d}",
            "Kaveri State Board of Secondary Education",
            SSC_SUBJECTS,
            marks10,
        ),
        11: _record(
            11,
            y11,
            f"NHS{y11}A{8000 + number:04d}",
            "Nila Higher Secondary Examination Board",
            hsc11,
            marks11,
        ),
        12: _record(
            12,
            y12,
            f"NHS{y12}A{9000 + number:04d}",
            "Nila Higher Secondary Examination Board",
            hsc12,
            marks12,
        ),
    }


# ---------------------------------------------------------------------------
# Small drawing helpers
# ---------------------------------------------------------------------------


def _right_text(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    *,
    font,
    fill=INK,
) -> None:
    width = draw.textlength(text, font=font)
    draw.text((x - width, y), text, font=font, fill=fill)


def _center_text(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    *,
    font,
    fill=INK,
) -> None:
    width = draw.textlength(text, font=font)
    draw.text((x - width / 2, y), text, font=font, fill=fill)


def _footer_band(
    image: Image.Image,
    *,
    font_size: int = 15,
    band_height: int = 44,
    text: str = SAMPLE_TEXT,
    fill: tuple[int, int, int] = (238, 234, 225),
    text_fill: tuple[int, int, int] = MUTED,
) -> None:
    draw = ImageDraw.Draw(image)
    width, height = image.size
    top = height - band_height
    draw.rectangle([0, top, width, height], fill=fill)
    draw.line([0, top, width, top], fill=LINE, width=1)
    font = _font("sans", font_size)
    text_width = draw.textlength(text, font=font)
    draw.text(
        (max(4, (width - text_width) / 2), top + max(2, (band_height - font_size) // 2 - 2)),
        text,
        font=font,
        fill=text_fill,
    )


def _save_jpeg(image: Image.Image, path: Path, *, quality: int = 95) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="JPEG", quality=quality, optimize=True, progressive=False)


def _scanlike(image: Image.Image, seed: int, *, fill: tuple[int, int, int] = PAPER) -> Image.Image:
    """1-2 degree tilt, mild blur, grain and a soft lighting gradient."""

    angle = 0.8 + (seed % 5) * 0.2
    work = image.rotate(
        angle,
        resample=Image.Resampling.BICUBIC,
        expand=False,
        fillcolor=fill,
    )
    work = work.filter(ImageFilter.GaussianBlur(0.35 + (seed % 3) * 0.08))
    pixels = np.asarray(work).astype(np.float32)
    height, width = pixels.shape[:2]
    horizontal = np.linspace(0.955, 1.035, width, dtype=np.float32)[None, :, None]
    vertical = np.linspace(1.01, 0.985, height, dtype=np.float32)[:, None, None]
    rng = np.random.default_rng(seed)
    noise = rng.normal(0.0, 2.1, size=pixels.shape).astype(np.float32)
    pixels = np.clip(pixels * horizontal * vertical + noise, 0, 255).astype(np.uint8)
    return Image.fromarray(pixels, "RGB")


def _qr_tile(payload: str, size: int) -> Image.Image:
    encoder = cv2.QRCodeEncoder_create()
    matrix = encoder.encode(payload)
    tile = Image.fromarray(matrix).convert("L")
    tile = ImageOps.expand(tile, border=4, fill=255)
    tile = tile.resize((size, size), Image.Resampling.NEAREST)
    return tile.convert("RGB")


def _scale(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    return image.resize(size, Image.Resampling.LANCZOS)


# ---------------------------------------------------------------------------
# Drawn portrait (no real face)
# ---------------------------------------------------------------------------

_PORTRAITS = (
    ((207, 222, 231), (171, 193, 209), (197, 149, 113), (160, 112, 80), (38, 30, 25), (39, 69, 96), (58, 95, 128)),
    ((226, 219, 207), (197, 187, 173), (184, 132, 94), (146, 99, 68), (47, 35, 27), (105, 55, 48), (134, 77, 66)),
    ((216, 227, 218), (176, 197, 183), (171, 122, 88), (135, 92, 63), (30, 25, 23), (44, 83, 67), (63, 111, 91)),
    ((224, 218, 231), (190, 181, 204), (207, 157, 121), (169, 120, 88), (51, 37, 29), (62, 57, 97), (87, 81, 126)),
    ((227, 221, 211), (196, 186, 171), (178, 127, 94), (140, 96, 68), (34, 28, 24), (91, 73, 45), (118, 96, 61)),
)


def _portrait(seed: int, *, small: bool = False) -> Image.Image:
    """A deliberately illustrated face that Haar can still find."""

    width, height = 480, 600
    bg_top, bg_bottom, skin, shadow, hair, shirt, shirt_light = _PORTRAITS[seed % len(_PORTRAITS)]
    array = np.zeros((height, width, 3), dtype=np.uint8)
    for y in range(height):
        t = y / (height - 1)
        array[y, :, :] = [int(bg_top[i] * (1 - t) + bg_bottom[i] * t) for i in range(3)]
    image = Image.fromarray(array, "RGB")
    draw = ImageDraw.Draw(image)

    light = tuple(min(255, int(value * 1.10) + 8) for value in skin)
    deep = tuple(max(0, int(value * 0.82)) for value in shadow)

    # Shoulders and neck.
    draw.ellipse([20, 440, 460, 760], fill=shirt)
    draw.polygon([(120, 475), (190, 505), (240, 600), (40, 600)], fill=shirt_light)
    draw.rounded_rectangle([198, 380, 282, 490], radius=36, fill=shadow)
    draw.ellipse([180, 360, 300, 480], fill=shadow)
    draw.ellipse([112, 240, 158, 330], fill=shadow)
    draw.ellipse([322, 240, 368, 330], fill=shadow)
    draw.ellipse([126, 100, 354, 414], fill=skin)
    draw.ellipse([150, 150, 330, 380], fill=light)
    draw.arc([140, 210, 340, 430], 20, 160, fill=shadow, width=5)

    # Hair and a simple side part.
    draw.chord([112, 65, 368, 310], 180, 360, fill=hair)
    draw.ellipse([108, 100, 170, 300], fill=hair)
    draw.ellipse([310, 100, 372, 300], fill=hair)
    draw.polygon([(210, 80), (236, 58), (262, 84), (246, 104), (220, 102)], fill=hair)

    # Brows, eyes, nose and mouth. The features are drawn with deliberate
    # contrast so the same Haar cascade used for real uploads still finds the
    # face after JPEG compression and the scan-like blur.
    socket = tuple(max(0, int(value * 0.86)) for value in skin)
    draw.ellipse([156, 230, 230, 288], fill=socket)
    draw.ellipse([250, 230, 324, 288], fill=socket)
    draw.arc([158, 202, 226, 236], 195, 345, fill=hair, width=12)
    draw.arc([254, 202, 322, 236], 195, 345, fill=hair, width=12)
    draw.ellipse([166, 242, 224, 278], fill=(252, 250, 244))
    draw.ellipse([256, 242, 314, 278], fill=(252, 250, 244))
    for cx in (195, 285):
        draw.ellipse([cx - 13, 248, cx + 13, 272], fill=(58, 41, 30))
        draw.ellipse([cx - 6, 253, cx + 6, 267], fill=(10, 9, 8))
    draw.line([168, 245, 222, 245], fill=hair, width=6)
    draw.line([258, 245, 312, 245], fill=hair, width=6)
    draw.arc([166, 238, 224, 278], 180, 360, fill=hair, width=5)
    draw.arc([256, 238, 314, 278], 180, 360, fill=hair, width=5)
    draw.polygon([(236, 270), (224, 324), (246, 334)], fill=deep)
    draw.ellipse([216, 318, 250, 338], fill=deep)
    draw.arc([220, 316, 254, 342], 160, 300, fill=(102, 65, 44), width=3)
    draw.polygon([(206, 336), (196, 360), (214, 376)], fill=socket)
    draw.polygon([(268, 336), (278, 360), (260, 376)], fill=socket)
    draw.ellipse([200, 348, 282, 378], fill=(99, 46, 45))
    draw.arc([198, 334, 284, 378], 200, 340, fill=(58, 28, 28), width=4)
    draw.ellipse([218, 352, 264, 364], fill=(206, 126, 118))
    draw.line([210, 373, 272, 373], fill=(62, 30, 30), width=4)
    draw.arc([194, 358, 286, 408], 20, 160, fill=deep, width=4)

    # Collar.
    draw.polygon([(150, 468), (210, 500), (178, 600), (70, 600)], fill=shirt_light)
    draw.polygon([(330, 468), (270, 500), (302, 600), (410, 600)], fill=shirt_light)
    draw.polygon([(210, 500), (240, 540), (270, 500), (252, 486), (228, 486)], fill=(226, 221, 210))

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    shade = ImageDraw.Draw(overlay)
    shade.ellipse([120, 360, 230, 430], fill=(130, 80, 50, 28))
    shade.ellipse([250, 360, 360, 430], fill=(130, 80, 50, 28))
    shade.rectangle([0, 0, width, 18], fill=(255, 255, 255, 16))
    image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")

    if small:
        image = _scale(image, (260, 340))
        _footer_band(image, font_size=6, band_height=18)
    else:
        _footer_band(image, font_size=10, band_height=26)
    return image


# ---------------------------------------------------------------------------
# Mark sheets: three layouts, none copied from the accuracy corpus
# ---------------------------------------------------------------------------


def _sheet_frame(record: ClassRecord) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", (1240, 1754), PAPER)
    return image, ImageDraw.Draw(image)


def _draw_sheet_10(record: ClassRecord, name: str) -> Image.Image:
    image, draw = _sheet_frame(record)
    draw.rectangle([0, 0, 1240, 176], fill=MAROON)
    draw.text((90, 30), "KAVERI STATE BOARD OF SECONDARY EDUCATION", font=_font("sans_bold", 23), fill=(246, 231, 216))
    draw.text((90, 68), "Class X (SSLC) Examination", font=_font("serif_bold", 47), fill=WHITE)
    draw.text((90, 132), f"Statement of Marks · March {record.exam_year}", font=_font("serif", 24), fill=(238, 218, 205))
    draw.line([90, 208, 1100, 208], fill=INK, width=2)

    fields = [
        ("Candidate", name, "sans_bold", 28),
        ("Register Number", record.register_number, "mono", 28),
        ("Examination Session", f"March {record.exam_year}", "sans", 26),
        ("Board", record.board, "sans", 23),
    ]
    y = 242
    for label, value, face, size in fields:
        draw.text((96, y), label, font=_font("sans", 18), fill=MUTED)
        draw.text((96, y + 42), value, font=_font(face, size), fill=INK)
        draw.line([90, y + 88, 1100, y + 88], fill=LINE, width=1)
        y += 112

    top = 762
    draw.rectangle([90, top, 1100, top + 56], fill=WARM)
    draw.text((110, top + 15), "Subject", font=_font("sans_bold", 21), fill=INK)
    _right_text(draw, 850, top + 15, "Maximum", font=_font("sans_bold", 21))
    _right_text(draw, 1030, top + 15, "Obtained", font=_font("sans_bold", 21))
    draw.line([90, top, 1100, top], fill=INK, width=2)
    draw.line([90, top + 56, 1100, top + 56], fill=INK, width=1)

    row_height = 78
    for index, subject in enumerate(record.subjects):
        y = top + 56 + index * row_height
        draw.text((110, y + 20), subject.name, font=_font("sans", 27), fill=INK)
        _right_text(draw, 850, y + 20, str(subject.maximum), font=_font("mono", 26))
        _right_text(draw, 1030, y + 20, str(subject.marks), font=_font("mono", 26))
        draw.line([90, y + row_height, 1100, y + row_height], fill=LINE, width=1)

    draw.text((96, 1500), "Result: PASS", font=_font("sans_bold", 28), fill=GREEN)
    draw.text((96, 1546), "Marks are printed in figures only.", font=_font("sans", 19), fill=MUTED)
    draw.text((870, 1590), "Controller of Examinations", font=_font("serif", 24), fill=MUTED)
    draw.line([870, 1630, 1090, 1630], fill=LINE, width=1)
    _footer_band(image)

    # The board's printed edge strip. It also gives this sheet a coarse
    # silhouette distinct from the Class 11 and Class 12 statements, so the
    # uploader's duplicate check does not mistake them for the same page.
    draw.rectangle([1120, 0, 1240, 1754], fill=MAROON)
    for y in (120, 400, 680, 960, 1240, 1520):
        draw.rectangle([1168, y, 1192, y + 24], fill=(226, 186, 168))
    return image


def _draw_sheet_11(record: ClassRecord, name: str) -> Image.Image:
    image, draw = _sheet_frame(record)
    draw.rectangle([0, 0, 24, 1754], fill=TEAL)
    draw.rectangle([90, 72, 1110, 112], fill=WARM)
    draw.text((110, 79), "NILA HIGHER SECONDARY EXAMINATION BOARD", font=_font("sans_bold", 23), fill=MUTED)
    draw.text((90, 142), "First Year Statement of Marks", font=_font("serif_bold", 48), fill=INK)
    draw.text((90, 212), f"Class XI · Examination Session {record.exam_year}", font=_font("sans", 25), fill=MUTED)

    draw.rounded_rectangle([80, 268, 1160, 706], radius=10, fill=(248, 245, 237), outline=LINE, width=2)
    fields = [
        ("Name", name, "sans_bold", 29, 302),
        ("Register No", record.register_number, "mono", 27, 418),
        ("Exam Year", str(record.exam_year), "mono", 27, 534),
    ]
    for label, value, face, size, y in fields:
        draw.text((120, y), label, font=_font("sans", 18), fill=MUTED)
        draw.text((120, y + 42), value, font=_font(face, size), fill=INK)

    top = 762
    draw.rectangle([90, top, 1150, top + 56], fill=(230, 239, 235))
    draw.text((110, top + 15), "Subject", font=_font("sans_bold", 21), fill=INK)
    _right_text(draw, 800, top + 15, "Max", font=_font("sans_bold", 21))
    _right_text(draw, 980, top + 15, "Marks", font=_font("sans_bold", 21))
    draw.text((1060, top + 15), "Grade", font=_font("sans_bold", 21), fill=INK)
    draw.line([90, top, 1150, top], fill=INK, width=2)
    draw.line([90, top + 56, 1150, top + 56], fill=INK, width=1)

    row_height = 80
    for index, subject in enumerate(record.subjects):
        y = top + 56 + index * row_height
        draw.text((110, y + 21), subject.name, font=_font("sans", 27), fill=INK)
        _right_text(draw, 800, y + 21, str(subject.maximum), font=_font("mono", 26))
        _right_text(draw, 980, y + 21, str(subject.marks), font=_font("mono", 26))
        draw.text((1075, y + 21), _grade(subject.marks), font=_font("sans_bold", 24), fill=INK)
        draw.line([90, y + row_height, 1150, y + row_height], fill=LINE, width=1)

    draw.text((96, 1500), "Result: PASS", font=_font("sans_bold", 28), fill=GREEN)
    draw.rectangle([0, 1544, 1240, 1754], fill=TEAL)
    draw.text((96, 1584), "This statement is issued once. Keep it safe.", font=_font("sans", 20), fill=(225, 240, 235))
    draw.text((855, 1604), "Controller of Examinations", font=_font("serif", 24), fill=(225, 240, 235))
    draw.line([855, 1650, 1150, 1650], fill=(180, 214, 202), width=1)
    _footer_band(image)
    return image


def _draw_sheet_12(record: ClassRecord, name: str) -> Image.Image:
    image, draw = _sheet_frame(record)
    draw.rectangle([0, 0, 1240, 210], fill=(39, 83, 54))
    draw.text((90, 30), "NILA HIGHER SECONDARY EXAMINATION BOARD", font=_font("sans_bold", 23), fill=(220, 238, 225))
    draw.text((90, 68), "Higher Secondary Certificate", font=_font("serif_bold", 46), fill=WHITE)
    draw.text((90, 134), f"Statement of Marks · March {record.exam_year}", font=_font("serif", 24), fill=(207, 230, 213))
    draw.line([90, 240, 1150, 240], fill=INK, width=2)

    fields = [
        ("Candidate", name, "sans_bold", 28, 272),
        ("Register Number", record.register_number, "mono", 28, 380),
        ("Examination", f"March {record.exam_year}", "sans", 25, 488),
        ("Board", record.board, "sans", 23, 596),
    ]
    for label, value, face, size, y in fields:
        draw.text((96, y), label, font=_font("sans", 18), fill=MUTED)
        draw.text((96, y + 40), value, font=_font(face, size), fill=INK)
        draw.line([90, y + 84, 1150, y + 84], fill=LINE, width=1)

    top = 762
    draw.rectangle([90, top, 1150, top + 56], fill=WARM)
    draw.text((110, top + 15), "Subject", font=_font("sans_bold", 21), fill=INK)
    _right_text(draw, 760, top + 15, "Maximum", font=_font("sans_bold", 21))
    _right_text(draw, 940, top + 15, "Obtained", font=_font("sans_bold", 21))
    draw.text((1010, top + 15), "Grade", font=_font("sans_bold", 21), fill=INK)
    draw.line([90, top, 1150, top], fill=INK, width=2)
    draw.line([90, top + 56, 1150, top + 56], fill=INK, width=1)

    row_height = 82
    for index, subject in enumerate(record.subjects):
        y = top + 56 + index * row_height
        draw.text((110, y + 22), subject.name, font=_font("sans", 27), fill=INK)
        _right_text(draw, 760, y + 22, str(subject.maximum), font=_font("mono", 26))
        _right_text(draw, 940, y + 22, str(subject.marks), font=_font("mono", 26))
        draw.text((1025, y + 22), _grade(subject.marks), font=_font("sans_bold", 24), fill=INK)
        draw.line([90, y + row_height, 1150, y + row_height], fill=LINE, width=1)

    draw.text((96, 1500), "Result: PASS", font=_font("sans_bold", 28), fill=GREEN)
    draw.rectangle([0, 1544, 1240, 1754], fill=(39, 83, 54))
    draw.text((96, 1584), "A consolidated statement issued by the Board.", font=_font("sans", 20), fill=(207, 230, 213))
    draw.text((855, 1604), "Controller of Examinations", font=_font("serif", 24), fill=(220, 238, 225))
    draw.line([855, 1650, 1150, 1650], fill=(170, 205, 181), width=1)
    _footer_band(image)
    return image


def _draw_marksheet(record: ClassRecord, name: str, layout: int) -> Image.Image:
    if layout == 10:
        return _draw_sheet_10(record, name)
    if layout == 11:
        return _draw_sheet_11(record, name)
    return _draw_sheet_12(record, name)


# ---------------------------------------------------------------------------
# Aadhaar-style card
# ---------------------------------------------------------------------------


def _render_aadhaar(
    *,
    name: str,
    number: str,
    gender: str,
    address: str,
    date_of_birth: str,
) -> Image.Image:
    width, height = 1240, 780
    image = Image.new("RGB", (width, height), PAPER)
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, width, 20], fill=(244, 146, 54))
    draw.rectangle([0, 20, width, 30], fill=WHITE)
    draw.rectangle([0, 30, width, 50], fill=(19, 136, 8))
    draw.rectangle([54, 70, width - 54, height - 70], outline=LINE, width=2)
    draw.text((78, 92), "GOVERNMENT OF INDIA", font=_font("sans_bold", 23), fill=MUTED)
    draw.text((78, 126), "Unique Identification Authority of India", font=_font("sans", 21), fill=MUTED)
    draw.text((78, 166), "Aadhaar", font=_font("serif_bold", 54), fill=INK)
    draw.line([78, 246, 790, 246], fill=INK, width=2)

    fields = [
        ("Name", name, 286, "sans_bold", 29),
        ("Date of Birth", date_of_birth, 348, "sans", 26),
        ("Gender", gender, 408, "sans", 26),
        ("Address", address, 466, "sans", 21),
    ]
    for label, value, y, face, size in fields:
        draw.text(
            (80, y),
            f"{label}: {value}",
            font=_font(face, size),
            fill=INK,
        )

    draw.rectangle([78, 548, 780, 652], fill=WARM)
    grouped = f"{number[:4]} {number[4:8]} {number[8:]}"
    draw.text((108, 568), grouped, font=_font("sans_bold", 48), fill=INK)
    draw.text((80, 668), "Aadhaar is proof of identity, not citizenship.", font=_font("sans", 17), fill=MUTED)

    qr = _qr_tile(number, 180)
    image.paste(qr, (950, 82))
    draw.rectangle([950, 82, 1130, 262], outline=LINE, width=1)
    draw.text((925, 272), "Scan to verify", font=_font("sans", 15), fill=MUTED)

    _footer_band(image)
    return image


# ---------------------------------------------------------------------------
# Certificates
# ---------------------------------------------------------------------------


def _render_income(identity: dict[str, Any], doc: Supporting) -> Image.Image:
    image = Image.new("RGB", (1240, 1754), PAPER)
    draw = ImageDraw.Draw(image)
    accent = MAROON

    # A tall letterhead band gives this certificate a silhouette unlike the
    # other page kinds (and keeps coarse duplicate hashes distinct).
    draw.rectangle([0, 0, 1240, 596], fill=accent)
    draw.rectangle([72, 72, 1168, 1634], outline=LINE, width=2)
    draw.text((112, 96), "GOVERNMENT OF NILAVARI", font=_font("sans_bold", 25), fill=(246, 226, 212))
    draw.text((112, 138), "Revenue Department · Taluk Office", font=_font("sans", 21), fill=(236, 210, 194))
    draw.text((112, 222), "Income Certificate", font=_font("serif_bold", 58), fill=WHITE)
    draw.text(
        (112, 308),
        "For educational assistance · Nilavari Revenue Department",
        font=_font("serif", 24),
        fill=(240, 222, 210),
    )
    draw.line([112, 368, 1128, 368], fill=(226, 186, 168), width=2)
    draw.ellipse([920, 180, 1120, 380], outline=(240, 214, 198), width=3)
    _center_text(draw, 1020, 252, "NILAVARI", font=_font("sans_bold", 22), fill=(245, 226, 212))
    _center_text(draw, 1020, 292, "REVENUE", font=_font("sans", 16), fill=(235, 208, 192))
    _center_text(draw, 1020, 320, "SAMPLE", font=_font("sans_bold", 18), fill=(245, 226, 212))

    draw.text(
        (112, 636),
        f"Certificate No: {doc.certificate_number}",
        font=_font("sans", 24),
        fill=INK,
    )
    draw.text(
        (760, 636),
        f"Date of Issue: {doc.issue_date}",
        font=_font("sans", 24),
        fill=INK,
    )

    fields = [
        ("Name", doc.printed_name or identity["name"], 706, "sans_bold", 29),
        ("Father's Name", doc.father_name, 772, "sans", 25),
        ("Address", doc.address, 838, "sans", 21),
    ]
    for label, value, y, face, size in fields:
        draw.text((112, y), f"{label}: {value}", font=_font(face, size), fill=INK)

    draw.rectangle([112, 928, 1128, 1014], fill=(249, 246, 239))
    draw.text((140, 950), f"Annual Income: {doc.value}", font=_font("sans_bold", 27), fill=INK)
    draw.line([112, 1014, 1128, 1014], fill=LINE, width=1)

    draw.text(
        (112, 1090),
        "The annual income recorded above has been verified by the Taluk Office.",
        font=_font("sans", 21),
        fill=MUTED,
    )
    draw.text(
        (112, 1140),
        "This certificate is valid only for the educational assistance scheme named above.",
        font=_font("sans", 19),
        fill=MUTED,
    )

    draw.ellipse([900, 1215, 1110, 1425], outline=accent, width=3)
    draw.ellipse([925, 1240, 1085, 1400], outline=accent, width=1)
    _center_text(draw, 1005, 1292, "SAMPLE", font=_font("sans_bold", 26), fill=accent)
    _center_text(draw, 1005, 1334, "NOT VALID", font=_font("sans", 17), fill=accent)
    draw.text((870, 1470), "Tahsildar", font=_font("serif", 25), fill=MUTED)
    draw.line([870, 1510, 1128, 1510], fill=LINE, width=1)

    _footer_band(image)
    return image


def _render_community(identity: dict[str, Any], doc: Supporting) -> Image.Image:
    image = Image.new("RGB", (1240, 1754), PAPER)
    draw = ImageDraw.Draw(image)
    accent = TEAL
    left = 390

    # A full-height side panel is the community certificate's signature.
    draw.rectangle([0, 0, 322, 1754], fill=accent)
    draw.rectangle([72, 72, 1168, 1634], outline=LINE, width=2)
    draw.text((40, 120), "GOVERNMENT", font=_font("sans_bold", 22), fill=(222, 242, 236))
    draw.text((40, 152), "OF NILAVARI", font=_font("sans_bold", 22), fill=(222, 242, 236))
    draw.text((40, 206), "Revenue", font=_font("sans", 19), fill=(205, 233, 225))
    draw.text((40, 234), "Department", font=_font("sans", 19), fill=(205, 233, 225))
    draw.text((40, 262), "Taluk Office", font=_font("sans", 19), fill=(205, 233, 225))
    draw.line([40, 310, 282, 310], fill=(150, 200, 188), width=1)
    draw.ellipse([56, 470, 266, 680], outline=(220, 242, 236), width=3)
    draw.ellipse([78, 492, 244, 658], outline=(180, 220, 208), width=1)
    _center_text(draw, 161, 554, "SAMPLE", font=_font("sans_bold", 22), fill=(230, 246, 241))
    _center_text(draw, 161, 592, "NOT VALID", font=_font("sans", 14), fill=(210, 236, 229))
    draw.text((40, 760), "Issued for", font=_font("sans", 17), fill=(210, 236, 229))
    draw.text((40, 786), "educational", font=_font("sans", 17), fill=(210, 236, 229))
    draw.text((40, 812), "assistance only", font=_font("sans", 17), fill=(210, 236, 229))

    draw.text((left, 118), "GOVERNMENT OF NILAVARI", font=_font("sans_bold", 22), fill=MUTED)
    draw.text((left, 152), "Revenue Department · Taluk Office", font=_font("sans", 19), fill=MUTED)
    draw.text((left, 214), "Community Certificate", font=_font("serif_bold", 50), fill=INK)
    draw.text(
        (left, 292),
        "For educational assistance · Nilavari Revenue Department",
        font=_font("serif", 21),
        fill=MUTED,
    )
    draw.line([left, 344, 1130, 344], fill=INK, width=2)

    draw.text(
        (left, 382),
        f"Certificate No: {doc.certificate_number}",
        font=_font("sans", 23),
        fill=INK,
    )
    draw.text(
        (left, 426),
        f"Date of Issue: {doc.issue_date}",
        font=_font("sans", 23),
        fill=INK,
    )

    fields = [
        ("Name", doc.printed_name or identity["name"], 500, "sans_bold", 29),
        ("Father's Name", doc.father_name, 566, "sans", 25),
        ("Address", doc.address, 632, "sans", 21),
    ]
    for label, value, y, face, size in fields:
        draw.text((left, y), f"{label}: {value}", font=_font(face, size), fill=INK)

    draw.rectangle([left, 728, 1130, 814], fill=(240, 248, 245))
    draw.text((left + 28, 750), f"Community: {doc.value}", font=_font("sans_bold", 27), fill=INK)
    draw.line([left, 814, 1130, 814], fill=LINE, width=1)

    draw.text(
        (left, 930),
        "The community recorded above is entered in the revenue records.",
        font=_font("sans", 21),
        fill=MUTED,
    )
    draw.text(
        (left, 980),
        "This certificate is valid only for the educational assistance scheme named above.",
        font=_font("sans", 19),
        fill=MUTED,
    )

    draw.ellipse([900, 1080, 1110, 1290], outline=accent, width=3)
    draw.ellipse([925, 1105, 1085, 1265], outline=accent, width=1)
    _center_text(draw, 1005, 1157, "SAMPLE", font=_font("sans_bold", 26), fill=accent)
    _center_text(draw, 1005, 1199, "NOT VALID", font=_font("sans", 17), fill=accent)
    draw.text((870, 1390), "Tahsildar", font=_font("serif", 25), fill=MUTED)
    draw.line([870, 1430, 1128, 1430], fill=LINE, width=1)

    _footer_band(image)
    return image


def _render_first_graduate(identity: dict[str, Any], doc: Supporting) -> Image.Image:
    image = Image.new("RGB", (1240, 1754), PAPER)
    draw = ImageDraw.Draw(image)
    accent = INDIGO

    draw.rectangle([0, 0, 1240, 16], fill=accent)
    draw.rectangle([72, 72, 1168, 1634], outline=LINE, width=2)
    draw.text((112, 96), "GOVERNMENT OF NILAVARI", font=_font("sans_bold", 25), fill=MUTED)
    draw.text((112, 138), "Revenue Department · Taluk Office", font=_font("sans", 21), fill=MUTED)
    draw.text((112, 214), "First Graduate Certificate", font=_font("serif_bold", 54), fill=INK)
    draw.text(
        (112, 292),
        "For educational assistance · Nilavari Revenue Department",
        font=_font("serif", 24),
        fill=MUTED,
    )
    draw.line([112, 350, 1128, 350], fill=INK, width=2)

    draw.text(
        (112, 386),
        f"Certificate No: {doc.certificate_number}",
        font=_font("sans", 24),
        fill=INK,
    )
    draw.text(
        (780, 386),
        f"Date of Issue: {doc.issue_date}",
        font=_font("sans", 24),
        fill=INK,
    )

    fields = [
        ("Name", doc.printed_name or identity["name"], 470, "sans_bold", 29),
        ("Father's Name", doc.father_name, 536, "sans", 25),
        ("Address", doc.address, 602, "sans", 21),
    ]
    for label, value, y, face, size in fields:
        draw.text((112, y), f"{label}: {value}", font=_font(face, size), fill=INK)

    draw.rectangle([112, 698, 1128, 784], fill=(242, 243, 250))
    draw.text((140, 720), f"First Graduate: {doc.value}", font=_font("sans_bold", 27), fill=INK)
    draw.line([112, 784, 1128, 784], fill=LINE, width=1)

    draw.text(
        (112, 900),
        "This certificate records that the applicant is a first graduate in the family.",
        font=_font("sans", 21),
        fill=MUTED,
    )
    draw.text(
        (112, 948),
        "Issued for the educational assistance scheme only. It is not valid for any other purpose.",
        font=_font("sans", 18),
        fill=MUTED,
    )
    draw.text(
        (112, 1002),
        "Verified against the family records held by the Taluk Office.",
        font=_font("sans", 18),
        fill=MUTED,
    )

    # A deep footer band gives the first-graduate certificate its own shape.
    draw.rectangle([0, 1333, 1240, 1754], fill=accent)
    draw.ellipse([900, 1362, 1108, 1570], outline=(214, 219, 240), width=3)
    draw.ellipse([924, 1386, 1084, 1546], outline=(180, 187, 220), width=1)
    _center_text(draw, 1004, 1438, "SAMPLE", font=_font("sans_bold", 26), fill=(226, 230, 247))
    _center_text(draw, 1004, 1480, "NOT VALID", font=_font("sans", 17), fill=(200, 207, 235))
    draw.text((860, 1600), "Tahsildar", font=_font("serif", 25), fill=(226, 230, 247))
    draw.line([860, 1640, 1128, 1640], fill=(170, 177, 214), width=1)

    _footer_band(image)
    return image


# ---------------------------------------------------------------------------
# Expected outcomes
# ---------------------------------------------------------------------------


def _finding(
    category: str,
    field: str,
    result: str,
    severity: str,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "category": category,
        "field": field,
        "result": result,
        "severity": severity,
        **{key: value for key, value in extra.items() if value is not None},
    }


def _expectation(
    *,
    overall: str,
    findings: list[dict[str, Any]],
    matched: int,
    mismatched: int = 0,
    missing: int = 0,
    extra: int = 0,
    subjects_on_sheet: int = 15,
) -> dict[str, Any]:
    critical = sum(1 for item in findings if item["severity"] == "critical")
    warnings = sum(1 for item in findings if item["severity"] == "warning")
    return {
        "overall": overall,
        "critical": critical,
        "warnings": warnings,
        "matched": matched,
        "mismatched": mismatched,
        "missing": missing,
        "extra": extra,
        "subjects_on_sheet": subjects_on_sheet,
        "findings": findings,
    }


def _name_similarity(entered: str, uploaded: str) -> str:
    score = fuzz.token_set_ratio(clean(entered), clean(uploaded))
    return f"{score:.0f}% similarity"


def attach_expectations(scenario: Scenario) -> None:
    """Fill the expected result for clean and scan-like variants."""

    if scenario.number == "01":
        expected = _expectation(overall="pass", findings=[], matched=15)
        scenario.expected = {"clean": expected, "scanlike": expected}
        return

    if scenario.number == "02":
        finding = _finding(
            "mark",
            "Physics",
            "mismatch",
            "critical",
            entered_value="78",
            uploaded_value="81",
            measured_value="81",
            required_value="78",
            difference=3.0,
            detail="Entered 78 but the sheet reads 81 (difference +3).",
        )
        expected = _expectation(overall="fail", findings=[finding], matched=14, mismatched=1)
        scenario.expected = {"clean": expected, "scanlike": expected}
        return

    if scenario.number == "03":
        finding = _finding(
            "photo",
            "Resolution",
            "fail",
            "critical",
            uploaded_value="profile.jpg",
            measured_value="260 × 340 px",
            required_value="300–6000 × 400–8000 px",
            detail=(
                "The scan is 260 × 340 px. Use at least 300 × 400 px so the face "
                "can be checked."
            ),
        )
        expected = _expectation(overall="fail", findings=[finding], matched=15)
        scenario.expected = {"clean": expected, "scanlike": expected}
        return

    if scenario.number == "04":
        finding = _finding(
            "mark",
            "Physics",
            "missing_upload",
            "critical",
            entered_value="76",
            detail="The subject entered on the application was not found on the mark sheet.",
        )
        expected = _expectation(
            overall="fail",
            findings=[finding],
            matched=14,
            missing=1,
            subjects_on_sheet=14,
        )
        scenario.expected = {"clean": expected, "scanlike": expected}
        return

    if scenario.number == "05":
        findings = [
            _finding(
                "duplicate",
                "Duplicate upload",
                "fail",
                "warning",
                uploaded_value="marksheet_11.jpg",
            ),
            _finding(
                "identity",
                "Examination year",
                "mismatch",
                "warning",
                entered_value="2024",
                uploaded_value="2025",
                detail="The year printed on the mark sheet differs from the application.",
            ),
        ]
        expected = _expectation(overall="review", findings=findings, matched=15)
        scenario.expected = {"clean": expected, "scanlike": expected}
        return

    if scenario.number == "06":
        finding = _finding(
            "document",
            "Annual income",
            "fail",
            "critical",
            uploaded_value="INR 320,000",
            required_value="at most INR 250,000",
            difference=70000.0,
            detail=(
                "The certificate records INR 320,000 annual income, above the "
                "INR 250,000 limit."
            ),
        )
        expected = _expectation(overall="fail", findings=[finding], matched=15)
        scenario.expected = {"clean": expected, "scanlike": expected}
        return

    if scenario.number == "07":
        finding = _finding(
            "document",
            "Issue date",
            "fail",
            "critical",
            uploaded_value="2025-03-15",
            measured_value="expired 2026-03-15",
            required_value="issued within the last 12 months",
            detail=(
                "The income certificate expired on 2026-03-15. Only certificates "
                "issued in the last 12 months are accepted."
            ),
        )
        expected = _expectation(overall="fail", findings=[finding], matched=15)
        scenario.expected = {"clean": expected, "scanlike": expected}
        return

    if scenario.number == "08":
        number = str(scenario.aadhaar["number"]) if scenario.aadhaar else ""
        masked = f"XXXX XXXX {number[-4:]}"
        findings = [
            _finding(
                "document",
                "Aadhaar number",
                "fail",
                "critical",
                uploaded_value=masked,
                detail="The printed Aadhaar number failed the Verhoeff checksum.",
            ),
            _finding(
                "ocr",
                "Aadhaar reading",
                "pending",
                "warning",
                uploaded_value="aadhaar.jpg",
                detail=(
                    f"The printed Aadhaar number {masked} failed the Verhoeff "
                    "checksum."
                ),
            ),
        ]
        expected = _expectation(overall="fail", findings=findings, matched=15)
        scenario.expected = {"clean": expected, "scanlike": expected}
        return

    if scenario.number == "09":
        uploaded = "Harini Raghunathan"
        entered = scenario.student["name"]
        finding = _finding(
            "identity",
            "Applicant name",
            "mismatch",
            "critical",
            entered_value=entered,
            uploaded_value=uploaded,
            measured_value=_name_similarity(entered, uploaded),
            required_value="at least 86%",
            detail="The name printed on this document does not match the application.",
        )
        expected = _expectation(overall="fail", findings=[finding], matched=15)
        scenario.expected = {"clean": expected, "scanlike": expected}
        return

    if scenario.number == "10":
        uploaded = "Aditya Raghavan"
        entered = scenario.student["name"]
        finding = _finding(
            "identity",
            "Applicant name",
            "mismatch",
            "critical",
            entered_value=entered,
            uploaded_value=uploaded,
            measured_value=_name_similarity(entered, uploaded),
            required_value="at least 86%",
            detail="The name printed on the mark sheet does not match the application.",
        )
        expected = _expectation(overall="fail", findings=[finding], matched=15)
        scenario.expected = {"clean": expected, "scanlike": expected}
        return

    raise ValueError(f"Unknown scenario {scenario.number}")


# ---------------------------------------------------------------------------
# Scenario catalogue
# ---------------------------------------------------------------------------


def build_scenarios() -> list[Scenario]:
    scenarios: list[Scenario] = []

    scenarios.append(
        Scenario(
            number="01",
            slug="all_valid",
            title="All documents valid",
            purpose=(
                "Every entered mark, identity field, supporting certificate and photo "
                "check agrees. The application should pass without a review."
            ),
            student=_student(
                "Aarav Natarajan",
                "2008-06-14",
                "Arun Natarajan",
                "Kalaiselvi Natarajan",
                "+91 90000 00001",
                "22, Aravind Nagar, Adyar, Chennai 600041",
                gender="Male",
                first_graduate=True,
            ),
            classes=_classes(
                1,
                (2023, 2024, 2025),
                (94, 91, 88, 90, 86),
                (88, 90, 85, 84, 92),
                (92, 88, 90, 86, 89),
            ),
            aadhaar={"number": _aadhaar(SEED)},
            income=Supporting(
                certificate_number="INC/2026/0910",
                issue_date="10/09/2026",
                father_name="Arun Natarajan",
                address="22, Aravind Nagar, Adyar, Chennai 600041",
                value="INR 2,10,000",
            ),
            community=Supporting(
                certificate_number="COM/2026/1012",
                issue_date="12/10/2026",
                father_name="Arun Natarajan",
                address="22, Aravind Nagar, Adyar, Chennai 600041",
                value="BC",
            ),
            first_graduate=Supporting(
                certificate_number="FG/2026/1102",
                issue_date="02/11/2026",
                father_name="Arun Natarajan",
                address="22, Aravind Nagar, Adyar, Chennai 600041",
                value="YES",
            ),
            notes=[
                "This is the only scenario intended to reach `pass`.",
                "The Aadhaar QR carries the printed number, so the QR check matches.",
                "Certificate dates are fixed in 2026; re-generate if the 12-month income window has moved.",
            ],
        )
    )

    c02 = _classes(
        2,
        (2023, 2024, 2025),
        (88, 82, 79, 85, 80),
        (79, 84, 81, 78, 86),
        (85, 92, 81, 78, 83),
    )
    c02[12] = _record(
        12,
        2025,
        "NHS2025A9002",
        "Nila Higher Secondary Examination Board",
        HSC_SUBJECTS,
        (85, 92, 81, 78, 83),
    )
    form02 = _record(
        12,
        2025,
        "NHS2025A9002",
        "Nila Higher Secondary Examination Board",
        HSC_SUBJECTS,
        (85, 92, 78, 78, 83),
    )
    c02[12] = form02
    scenarios.append(
        Scenario(
            number="02",
            slug="marks_mismatch",
            title="One mark does not match the sheet",
            purpose=(
                "The applicant entered Physics 78 but the Class 12 mark sheet reads 81. "
                "The rest of the application is clean, so the only critical finding is "
                "the Physics mismatch."
            ),
            student=_student(
                "Meera Balakrishnan",
                "2008-02-09",
                "Balakrishnan Iyer",
                "Sridevi Iyer",
                "+91 90000 00002",
                "7/3, Lake View Street, Coimbatore 641012",
            ),
            classes=c02,
            sheets={
                **c02,
                12: _record(
                    12,
                    2025,
                    "NHS2025A9002",
                    "Nila Higher Secondary Examination Board",
                    HSC_SUBJECTS,
                    (85, 92, 81, 78, 83),
                ),
            },
            notes=[
                "Entered Physics 78 · uploaded sheet Physics 81.",
                "Only Class 12 differs; Classes 10 and 11 match exactly.",
            ],
        )
    )

    scenarios.append(
        Scenario(
            number="03",
            slug="bad_photo",
            title="Profile photo below the minimum size",
            purpose=(
                "Every mark and identity field matches, but the photograph is only "
                "260 × 340 px. The photo rule must fail on resolution while the rest "
                "of the application remains clean."
            ),
            student=_student(
                "Karthik Venkatesan",
                "2007-12-21",
                "Venkatesan Ravi",
                "Nirmala Ravi",
                "+91 90000 00003",
                "18, Temple Road, Madurai 625001",
                gender="Male",
            ),
            classes=_classes(
                3,
                (2023, 2024, 2025),
                (76, 74, 71, 78, 73),
                (72, 75, 70, 69, 77),
                (80, 78, 76, 74, 79),
            ),
            photo="small",
            notes=[
                "The photo is a drawn illustration, not a real person.",
                "Resolution 260 × 340 px is below the 300 × 400 px minimum.",
            ],
        )
    )

    scenarios.append(
        Scenario(
            number="04",
            slug="missing_subject",
            title="Physics missing from the Class 12 sheet",
            purpose=(
                "The form enters Physics 76, but the uploaded Class 12 sheet has no "
                "Physics row. The comparison must report one critical missing subject."
            ),
            student=_student(
                "Divya Sundaram",
                "2008-08-03",
                "Sundaram Pillai",
                "Vasanthi Pillai",
                "+91 90000 00004",
                "5, Green Park, Trichy 620001",
            ),
            classes={
                **_classes(
                    4,
                    (2023, 2024, 2025),
                    (83, 80, 77, 82, 79),
                    (78, 81, 76, 74, 80),
                    (86, 81, 76, 79, 82),
                ),
                12: _record(
                    12,
                    2025,
                    "NHS2025A9004",
                    "Nila Higher Secondary Examination Board",
                    HSC_SUBJECTS,
                    (86, 81, 76, 79, 82),
                ),
            },
            sheets={
                **_classes(
                    4,
                    (2023, 2024, 2025),
                    (83, 80, 77, 82, 79),
                    (78, 81, 76, 74, 80),
                    (86, 81, 76, 79, 82),
                ),
                12: _record(
                    12,
                    2025,
                    "NHS2025A9004",
                    "Nila Higher Secondary Examination Board",
                    ("Mathematics", "English", "Chemistry", "Computer Science"),
                    (86, 81, 79, 82),
                ),
            },
            notes=[
                "Entered Class 12: Mathematics 86, English 81, Physics 76, Chemistry 79, Computer Science 82.",
                "Uploaded Class 12 sheet prints the same rows except Physics.",
            ],
        )
    )

    c05 = _classes(
        5,
        (2023, 2024, 2025),
        (91, 89, 86, 90, 88),
        (88, 92, 85, 83, 90),
        (88, 92, 85, 83, 90),
    )
    c05[11] = _record(
        11,
        2024,
        c05[12].register_number,
        c05[12].board,
        HSC_SUBJECTS,
        (88, 92, 85, 83, 90),
    )
    scenarios.append(
        Scenario(
            number="05",
            slug="duplicate_upload",
            title="Class 12 sheet attached in the Class 11 slot",
            purpose=(
                "The same bytes are uploaded as both the Class 11 and Class 12 mark "
                "sheet. The duplicate check must warn, and the Class 11 examination "
                "year (2024 on the form) differs from the sheet (2025)."
            ),
            student=_student(
                "Naveen Ponnusamy",
                "2007-09-17",
                "Ponnusamy Devar",
                "Malathi Devar",
                "+91 90000 00005",
                "31, Market Street, Salem 636001",
                gender="Male",
            ),
            classes=c05,
            sheets={**c05, 12: c05[12]},
            copy_sheet_from={11: 12},
            notes=[
                "Class 11 and Class 12 uploads are byte-for-byte identical.",
                "Class 11 form register number matches the copied sheet; only the exam year differs.",
            ],
        )
    )

    scenarios.append(
        Scenario(
            number="06",
            slug="income_above_limit",
            title="Income certificate above the limit",
            purpose=(
                "The income certificate records INR 320,000, above the INR 250,000 "
                "limit. Marks, identity and the portrait are otherwise clean."
            ),
            student=_student(
                "Lakshmi Narayanan",
                "2008-04-26",
                "Narayanan Krishnan",
                "Gomathi Krishnan",
                "+91 90000 00006",
                "9, Riverbank Road, Thanjavur 613001",
            ),
            classes=_classes(
                6,
                (2024, 2025, 2026),
                (85, 83, 80, 84, 81),
                (82, 84, 79, 77, 83),
                (87, 85, 83, 81, 84),
            ),
            income=Supporting(
                certificate_number="INC/2026/0911",
                issue_date="10/09/2026",
                father_name="Narayanan Krishnan",
                address="9, Riverbank Road, Thanjavur 613001",
                value="INR 3,20,000",
            ),
            notes=["The certificate is current; the amount is the only critical finding."],
        )
    )

    scenarios.append(
        Scenario(
            number="07",
            slug="income_expired",
            title="Income certificate older than twelve months",
            purpose=(
                "The income amount is within the limit, but the certificate was issued "
                "on 15/03/2025 and expired before today. The issue-date rule must fail."
            ),
            student=_student(
                "Vikram Chandran",
                "2007-10-11",
                "Chandran Nair",
                "Radha Nair",
                "+91 90000 00007",
                "44, Hill View Colony, Vellore 632001",
                gender="Male",
            ),
            classes=_classes(
                7,
                (2024, 2025, 2026),
                (74, 72, 69, 76, 70),
                (70, 73, 68, 66, 74),
                (78, 76, 74, 72, 77),
            ),
            income=Supporting(
                certificate_number="INC/2025/0315",
                issue_date="15/03/2025",
                father_name="Chandran Nair",
                address="44, Hill View Colony, Vellore 632001",
                value="INR 2,00,000",
            ),
            notes=["The amount is below the limit; only the issue date is stale."],
        )
    )

    aadhaar_invalid = _aadhaar(SEED + 8, valid=False)
    scenarios.append(
        Scenario(
            number="08",
            slug="aadhaar_checksum",
            title="Aadhaar number fails the Verhoeff checksum",
            purpose=(
                "The Aadhaar number has the right shape and a matching QR payload but "
                "deliberately fails the Verhoeff check digit. The validator must reject "
                "it without changing its behaviour."
            ),
            student=_student(
                "Sneha Ramesh",
                "2008-01-30",
                "Ramesh Babu",
                "Anitha Babu",
                "+91 90000 00008",
                "12, Rose Garden, Erode 638001",
            ),
            classes=_classes(
                8,
                (2024, 2025, 2026),
                (90, 87, 84, 88, 85),
                (85, 88, 82, 80, 86),
                (89, 86, 84, 82, 87),
            ),
            aadhaar={"number": aadhaar_invalid, "invalid": True},
            notes=[
                "The printed number starts with 1 and has 12 digits.",
                "The QR payload is the same invalid number, so the QR check itself matches.",
            ],
        )
    )

    scenarios.append(
        Scenario(
            number="09",
            slug="community_name_mismatch",
            title="Community certificate carries another name",
            purpose=(
                "The community certificate is otherwise well formed, but it prints "
                "Harini Raghunathan instead of the applicant Harini Krishnamurthy. "
                "The name comparison must fail critically."
            ),
            student=_student(
                "Harini Krishnamurthy",
                "2008-05-08",
                "Krishnamurthy Rao",
                "Shobha Rao",
                "+91 90000 00009",
                "3, College Road, Tirunelveli 627001",
            ),
            classes=_classes(
                9,
                (2024, 2025, 2026),
                (81, 79, 76, 80, 78),
                (77, 80, 75, 73, 79),
                (84, 82, 80, 78, 83),
            ),
            community=Supporting(
                certificate_number="COM/2026/1013",
                issue_date="12/10/2026",
                father_name="Krishnamurthy Rao",
                address="3, College Road, Tirunelveli 627001",
                value="BC",
                printed_name="Harini Raghunathan",
            ),
            notes=[
                "The certificate father's name and address match the application.",
                "Only the applicant name is different.",
            ],
        )
    )

    scenarios.append(
        Scenario(
            number="10",
            slug="class11_class12_name_conflict",
            title="Class 11 and Class 12 names disagree",
            purpose=(
                "The Class 11 sheet prints Aditya Raghavan while the application and "
                "Class 12 sheet print Aditya Rajagopal. The Class 11 identity check "
                "must fail critically; the rest of the application is clean."
            ),
            student=_student(
                "Aditya Rajagopal",
                "2008-03-19",
                "Rajagopal Menon",
                "Deepa Menon",
                "+91 90000 00010",
                "27, Station Road, Kumbakonam 612001",
                gender="Male",
            ),
            classes=_classes(
                10,
                (2024, 2025, 2026),
                (87, 85, 82, 86, 83),
                (83, 86, 81, 79, 85),
                (88, 85, 83, 81, 86),
            ),
            sheet_names={11: "Aditya Raghavan"},
            notes=[
                "Class 10 and Class 12 print the correct name.",
                "Only the Class 11 name differs.",
            ],
        )
    )

    for scenario in scenarios:
        attach_expectations(scenario)
    return scenarios


# ---------------------------------------------------------------------------
# Pack writing
# ---------------------------------------------------------------------------


def _form_text(scenario: Scenario) -> str:
    student = scenario.student
    lines = [
        f"Maatram Verify demo application - scenario {scenario.number}_{scenario.slug}",
        "All values below are fictional. No real person or document is represented.",
        "",
        "Applicant",
        f"Name: {student['name']}",
        f"Date of birth: {student['date_of_birth']}",
        f"Father's name: {student['father_name']}",
        f"Mother's name: {student['mother_name']}",
        f"Phone: {student['phone']}",
        f"Orphan: {'Yes' if student['is_orphan'] else 'No'}",
        f"First graduate: {'Yes' if student['is_first_graduate'] else 'No'}",
        f"Address: {student['address']}",
        "",
    ]
    for level in sorted(scenario.classes):
        record = scenario.classes[level]
        lines.extend(
            [
                f"Class {level}",
                f"Register number: {record.register_number}",
                f"Examination year: {record.exam_year}",
                f"Board: {record.board}",
            ]
        )
        for subject in record.subjects:
            lines.append(f"{subject.name}: {subject.marks} / {subject.maximum}")
        lines.append("")
    if scenario.number == "05":
        lines.extend(
            [
                "Note: the form Class 11 register number is intentionally the same as "
                "Class 12 because the Class 12 sheet is the file uploaded in both slots.",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def _uploaded_rows(scenario: Scenario) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = [
        (
            "profile.jpg",
            "Drawn illustration; "
            + ("260 × 340 px" if scenario.photo == "small" else "480 × 600 px")
            + "; sample band at the foot.",
        )
    ]
    if scenario.aadhaar:
        number = str(scenario.aadhaar["number"])
        rows.append(
            (
                "aadhaar.jpg",
                f"Name {scenario.student['name']}; DOB {scenario.student['date_of_birth']}; "
                f"number {number[:4]} {number[4:8]} {number[8:]}; QR carries the same number.",
            )
        )
    if scenario.income:
        rows.append(
            (
                "income.jpg",
                f"Certificate {scenario.income.certificate_number}; annual income "
                f"{scenario.income.value}; issue date {scenario.income.issue_date}.",
            )
        )
    if scenario.community:
        rows.append(
            (
                "community.jpg",
                f"Certificate {scenario.community.certificate_number}; name "
                f"{scenario.community.printed_name or scenario.student['name']}; "
                f"community {scenario.community.value}; issue date {scenario.community.issue_date}.",
            )
        )
    if scenario.first_graduate:
        rows.append(
            (
                "first_graduate.jpg",
                f"Certificate {scenario.first_graduate.certificate_number}; "
                f"first graduate {scenario.first_graduate.value}; issue date "
                f"{scenario.first_graduate.issue_date}.",
            )
        )
    for level in sorted(scenario.classes):
        record = scenario.classes[level]
        sheet = scenario.sheets.get(level, record)
        printed = ", ".join(f"{item.name} {item.marks}" for item in sheet.subjects)
        extra = ""
        if level in scenario.copy_sheet_from:
            extra = " Byte-for-byte copy of the Class 12 upload."
        rows.append(
            (
                f"marksheet_{level}.jpg",
                f"Name {scenario.sheet_names.get(level, scenario.student['name'])}; "
                f"register {sheet.register_number}; session {sheet.exam_year}; {printed}.{extra}",
            )
        )
    return rows


def _markdown_table(rows: list[list[str]], headers: list[str]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(value.replace("|", "\\|") for value in row) + " |")
    return "\n".join(lines)


def _expected_markdown(scenario: Scenario) -> str:
    clean = scenario.expected["clean"]
    scanlike = scenario.expected["scanlike"]
    payload = {
        "scenario": f"{scenario.number}_{scenario.slug}",
        "variants": {"clean": clean, "scanlike": scanlike},
    }

    lines = [
        f"# {scenario.number} · {scenario.title}",
        "",
        "> All names, institutions, numbers and documents in this folder are fictional. "
        "The images are synthetic drawings and are not valid identity or education records.",
        "",
        "## What this scenario demonstrates",
        "",
        scenario.purpose,
        "",
        "## Entered application values",
        "",
        f"- **Applicant:** {scenario.student['name']}",
        f"- **Date of birth:** {scenario.student['date_of_birth']}",
        f"- **Father's name:** {scenario.student['father_name']}",
        f"- **Mother's name:** {scenario.student['mother_name']}",
        f"- **Phone:** {scenario.student['phone']}",
        f"- **Address:** {scenario.student['address']}",
        f"- **Orphan:** {'Yes' if scenario.student['is_orphan'] else 'No'}",
        f"- **First graduate:** {'Yes' if scenario.student['is_first_graduate'] else 'No'}",
        "",
        "The complete field-by-field form order is in [`form_values.txt`](form_values.txt).",
        "",
        "## Uploaded documents",
        "",
        _markdown_table([[name, value] for name, value in _uploaded_rows(scenario)], ["File", "Printed values"]),
        "",
        "Each file above is present in both `clean/` and `scanlike/`. The scan-like "
        "variant has a 1–2° tilt, mild blur, light grain and uneven lighting; it is "
        "not a different document.",
        "",
        "## Expected pipeline outcome",
        "",
    ]

    if not clean["findings"]:
        lines.append(
            "**Pass.** Every subject mark matches, the identity fields are consistent, "
            "the photograph satisfies every photo rule, and the supporting documents "
            "are current and within their limits. No review item is created."
        )
    else:
        lines.append(
            f"**Overall: {clean['overall']}.** {clean['critical']} critical finding(s) "
            f"and {clean['warnings']} warning(s) are expected."
        )
        table_rows = []
        for item in clean["findings"]:
            table_rows.append(
                [
                    item["category"],
                    item["field"],
                    item["result"],
                    item["severity"],
                    str(item.get("entered_value", "—")),
                    str(item.get("uploaded_value", "—")),
                    str(item.get("detail", "—")),
                ]
            )
        lines.extend(
            [
                "",
                _markdown_table(
                    table_rows,
                    ["Category", "Field", "Result", "Severity", "Entered", "Uploaded", "Detail"],
                ),
            ]
        )

    lines.extend(
        [
            "",
            "### Summary",
            "",
            _markdown_table(
                [
                    ["Overall", clean["overall"], scanlike["overall"]],
                    ["Critical findings", str(clean["critical"]), str(scanlike["critical"])],
                    ["Warnings", str(clean["warnings"]), str(scanlike["warnings"])],
                    ["Matched subject marks", str(clean["matched"]), str(scanlike["matched"])],
                    ["Mismatched marks", str(clean["mismatched"]), str(scanlike["mismatched"])],
                    ["Missing subjects", str(clean["missing"]), str(scanlike["missing"])],
                    ["Subjects on sheet", str(clean["subjects_on_sheet"]), str(scanlike["subjects_on_sheet"])],
                ],
                ["Measure", "clean", "scanlike"],
            ),
        ]
    )

    if scenario.notes:
        lines.extend(["", "## Notes for the presenter", ""])
        lines.extend(f"- {note}" for note in scenario.notes)

    lines.extend(
        [
            "",
            "## Machine-readable expectation",
            "",
            "The verifier reads the JSON block below and compares it with the real "
            "validation run. `findings` lists every finding whose severity is "
            "`critical` or `warning`; informational findings are not listed.",
            "",
            "```json expected-result",
            json.dumps(payload, indent=2, ensure_ascii=False),
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def _write_scenario(scenario: Scenario, scenario_dir: Path) -> None:
    scenario_dir.mkdir(parents=True, exist_ok=True)
    (scenario_dir / "form_values.txt").write_text(_form_text(scenario), encoding="utf-8")
    (scenario_dir / "expected_result.md").write_text(_expected_markdown(scenario), encoding="utf-8")

    for variant in ("clean", "scanlike"):
        variant_dir = scenario_dir / variant
        variant_dir.mkdir(parents=True, exist_ok=True)
        seed = SEED + int(scenario.number) * 31 + (0 if variant == "clean" else 17)

        photo = _portrait(seed, small=scenario.photo == "small")
        if variant == "scanlike":
            photo = _scanlike(photo, seed + 3, fill=(205, 216, 224))
        _save_jpeg(photo, variant_dir / "profile.jpg", quality=94 if variant == "clean" else 90)

        rendered: dict[int, Image.Image] = {}
        for level in sorted(scenario.classes):
            if level in scenario.copy_sheet_from:
                continue
            record = scenario.sheets.get(level, scenario.classes[level])
            name = scenario.sheet_names.get(level, scenario.student["name"])
            rendered[level] = _draw_marksheet(record, name, level)
            if variant == "scanlike":
                rendered[level] = _scanlike(rendered[level], seed + level)
            _save_jpeg(
                rendered[level],
                variant_dir / f"marksheet_{level}.jpg",
                quality=95 if variant == "clean" else 90,
            )

        for level, source_level in scenario.copy_sheet_from.items():
            source = variant_dir / f"marksheet_{source_level}.jpg"
            target = variant_dir / f"marksheet_{level}.jpg"
            shutil.copyfile(source, target)

        if scenario.aadhaar:
            number = str(scenario.aadhaar["number"])
            card = _render_aadhaar(
                name=scenario.student["name"],
                number=number,
                gender=scenario.student["gender"],
                address=scenario.student["address"],
                date_of_birth=date.fromisoformat(scenario.student["date_of_birth"]).strftime("%d/%m/%Y"),
            )
            if variant == "scanlike":
                card = _scanlike(card, seed + 13)
            _save_jpeg(card, variant_dir / "aadhaar.jpg", quality=95 if variant == "clean" else 90)

        if scenario.income:
            image = _render_income(scenario.student, scenario.income)
            if variant == "scanlike":
                image = _scanlike(image, seed + 19)
            _save_jpeg(image, variant_dir / "income.jpg", quality=95 if variant == "clean" else 90)

        if scenario.community:
            image = _render_community(scenario.student, scenario.community)
            if variant == "scanlike":
                image = _scanlike(image, seed + 23)
            _save_jpeg(image, variant_dir / "community.jpg", quality=95 if variant == "clean" else 90)

        if scenario.first_graduate:
            image = _render_first_graduate(scenario.student, scenario.first_graduate)
            if variant == "scanlike":
                image = _scanlike(image, seed + 29)
            _save_jpeg(image, variant_dir / "first_graduate.jpg", quality=95 if variant == "clean" else 90)


def _readme(scenarios: list[Scenario]) -> str:
    rows = [
        [f"{item.number}_{item.slug}", item.title]
        for item in scenarios
    ]
    return (
        "# Synthetic demo document pack\n\n"
        "Every file in this folder is generated by "
        "`backend/scripts/make_demo_pack.py` from a fixed seed. The people, "
        "schools, boards, certificate numbers and Aadhaar-shaped numbers are "
        "invented. No real face, student record or government document is used. "
        "Each document carries the margin band `SAMPLE DOCUMENT - SYNTHETIC DATA - "
        "NOT VALID`.\n\n"
        "## Layout\n\n"
        "```\n"
        "demo_documents/\n"
        "  README.md\n"
        "  01_all_valid/\n"
        "    form_values.txt\n"
        "    expected_result.md\n"
        "    clean/\n"
        "      profile.jpg\n"
        "      ...\n"
        "    scanlike/\n"
        "      profile.jpg\n"
        "      ...\n"
        "  ...\n"
        "```\n\n"
        "A scenario folder contains only the files that scenario needs. "
        "`clean/` is the reference image. `scanlike/` adds a 1–2° rotation, mild "
        "blur, light grain and uneven lighting. The content is identical.\n\n"
        "## Scenarios\n\n"
        + _markdown_table(rows, ["Folder", "What it proves"])
        + "\n\n"
        "`01_all_valid` is the only scenario expected to reach **pass**. "
        "`05_duplicate_upload` and `08_aadhaar_checksum` are expected to reach "
        "**review** only if their documented warnings are present; the rest are "
        "expected to **fail** on exactly the listed critical finding.\n\n"
        "## Rebuilding and checking\n\n"
        "From `backend/`:\n\n"
        "```powershell\n"
        "python scripts/make_demo_pack.py\n"
        "python scripts/verify_demo_pack.py\n"
        "```\n\n"
        "The verifier runs the real `run_validation` pipeline over every scenario "
        "and both variants, compares the findings with the JSON block in each "
        "`expected_result.md`, and prints the pass rate. It does not call the lab "
        "validators directly and it does not change any validation rule.\n\n"
        "The certificate dates in the pack are fixed in 2026. If the demo is run "
        "after the 12-month income-certificate window has moved, rebuild the pack "
        "with new fixed dates; the income rule is intentionally not modified.\n\n"
        "## Privacy\n\n"
        "The portrait is drawn with Pillow primitives (eyes, nose, mouth, hair) and "
        "is checked by the same Haar face detector as a real upload. It is not a "
        "photograph of a person. The Aadhaar numbers start with `1`, have 12 "
        "digits, and exist only to exercise the checksum and masking paths. Keep "
        "real documents out of the repository: `real_documents/` and `*.real.*` "
        "are ignored by Git.\n"
    )


def main() -> None:
    if OUTPUT_ROOT.exists():
        shutil.rmtree(OUTPUT_ROOT)
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)

    scenarios = build_scenarios()
    for scenario in scenarios:
        folder = OUTPUT_ROOT / f"{scenario.number}_{scenario.slug}"
        _write_scenario(scenario, folder)

    (OUTPUT_ROOT / "README.md").write_text(_readme(scenarios), encoding="utf-8")

    files = sum(len(scenario.files) for scenario in scenarios) * 2
    print(f"Wrote {len(scenarios)} scenarios and {files} document files to {OUTPUT_ROOT}")
    print("Run `python scripts/verify_demo_pack.py` from backend/ to check the pack.")


if __name__ == "__main__":
    main()
