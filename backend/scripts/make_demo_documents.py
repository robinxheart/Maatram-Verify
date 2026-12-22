#!/usr/bin/env python
"""Generate a flat, fully synthetic demo-document pack with Pillow.

Every person, school, address, number and certificate in this pack is
invented. The images are drawings, not photographs of real documents or
people, and every page carries a "SAMPLE DOCUMENT - SYNTHETIC DATA" footer.

Run from the repository root::

    python backend/scripts/make_demo_documents.py

Outputs (all new files):
    demo_documents/marksheet_class10.jpg
    demo_documents/marksheet_class11.jpg
    demo_documents/marksheet_class12.jpg
    demo_documents/aadhaar.jpg
    demo_documents/income_certificate.jpg
    demo_documents/community_certificate.jpg
    demo_documents/first_graduate_certificate.jpg
    demo_documents/profile_photo.jpg
    demo_documents/values.txt
    demo_documents.zip
"""

from __future__ import annotations

import math
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "demo_documents"
ZIP_PATH = ROOT / "demo_documents.zip"

PAGE = (1240, 1754)
CARD = (1240, 780)
PORTRAIT = (450, 600)
FOOTER_TEXT = "SAMPLE DOCUMENT - SYNTHETIC DATA"

PAPER = (252, 250, 245)
INK = (33, 34, 38)
MUTED = (96, 98, 106)
LINE = (198, 192, 181)
WARM = (245, 241, 232)
WHITE = (255, 255, 255)
GREEN = (34, 112, 62)
RED = (150, 48, 42)

NAVY = (42, 67, 112)
NAVY_SOFT = (230, 236, 246)
MAROON = (122, 52, 46)
MAROON_SOFT = (246, 232, 229)
FOREST = (38, 87, 57)
FOREST_SOFT = (228, 241, 232)
TEAL = (27, 94, 84)
INDIGO = (61, 68, 122)

# ---------------------------------------------------------------------------
# Identity (everything below is fictional)
# ---------------------------------------------------------------------------

STUDENT = {
    "name": "Aarthi Sundaram",
    "date_of_birth": "14/06/2008",
    "date_of_birth_iso": "2008-06-14",
    "gender": "Female",
    "father_name": "Sundaram Raman",
    "mother_name": "Kavitha Sundaram",
    "address": "27, Jasmine Street, Nilavari 600099",
    "phone": "+91 90000 00011",
}

SCHOOL = {
    "name": "Kaveri Valley Matriculation Higher Secondary School",
    "address": "School Campus, Nilavari 600101",
    "affiliation": "Affiliated to the Nila State Board of Examinations",
    "code": "School Code NIL-0417",
    "board": "Nila State Board of Examinations",
}

SUBJECTS = {
    10: (
        ("Tamil", 88),
        ("English", 84),
        ("Mathematics", 92),
        ("Science", 89),
        ("Social Science", 86),
    ),
    11: (
        ("Tamil", 85),
        ("English", 82),
        ("Mathematics", 78),
        ("Physics", 80),
        ("Chemistry", 83),
        ("Computer Science", 91),
    ),
    12: (
        ("Tamil", 86),
        ("English", 84),
        ("Mathematics", 88),
        ("Physics", 82),
        ("Chemistry", 85),
        ("Computer Science", 90),
    ),
}

CLASS_INFO = {
    10: {
        "roman": "X",
        "label": "Class X (SSLC) Examination",
        "exam": "March 2024",
        "issued": "20 May 2024",
        "register": "KVN2024C1001",
        "accent": NAVY,
        "soft": NAVY_SOFT,
    },
    11: {
        "roman": "XI",
        "label": "Class XI (Higher Secondary First Year)",
        "exam": "March 2025",
        "issued": "20 May 2025",
        "register": "KVN2025C1101",
        "accent": MAROON,
        "soft": MAROON_SOFT,
    },
    12: {
        "roman": "XII",
        "label": "Class XII (Higher Secondary Second Year)",
        "exam": "March 2026",
        "issued": "20 May 2026",
        "register": "KVN2026C1201",
        "accent": FOREST,
        "soft": FOREST_SOFT,
    },
}

INCOME = {
    "certificate_number": "NIL/INC/2026/1042",
    "issue_date": "10 September 2026",
    "issue_date_short": "10/09/2026",
    "amount": "INR 2,10,000",
    "amount_words": "Rupees Two Lakh Ten Thousand Only",
    "financial_year": "2025-2026",
}

COMMUNITY = {
    "certificate_number": "NIL/COM/2026/2087",
    "issue_date": "12 October 2026",
    "issue_date_short": "12/10/2026",
    "value": "BC",
    "description": "Backward Class",
}

FIRST_GRADUATE = {
    "certificate_number": "NIL/FG/2026/3156",
    "issue_date": "02 November 2026",
    "issue_date_short": "02/11/2026",
    "value": "Yes",
}


# ---------------------------------------------------------------------------
# Verhoeff checksum (for the synthetic Aadhaar number)
# ---------------------------------------------------------------------------

_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)

_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def verhoeff_valid(number: str) -> bool:
    checksum = 0
    for index, character in enumerate(reversed(number)):
        checksum = _D[checksum][_P[index % 8][int(character)]]
    return checksum == 0


def make_aadhaar_number() -> str:
    """Return a never-issued 12-digit number that starts with 1 and passes
    the Verhoeff check digit algorithm."""

    base = "19876543210"
    for digit in range(10):
        candidate = f"{base}{digit}"
        if verhoeff_valid(candidate):
            return candidate
    raise RuntimeError("Could not build a Verhoeff-valid Aadhaar number")


AADHAAR = make_aadhaar_number()


def grouped(number: str) -> str:
    return f"{number[:4]} {number[4:8]} {number[8:]}"


# ---------------------------------------------------------------------------
# Fonts and drawing helpers
# ---------------------------------------------------------------------------

_FONT_FILES = {
    "sans": (
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/Library/Fonts/Arial.ttf",
    ),
    "sans_bold": (
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
    ),
    "serif": (
        "C:/Windows/Fonts/georgia.ttf",
        "C:/Windows/Fonts/times.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    ),
    "serif_bold": (
        "C:/Windows/Fonts/georgiab.ttf",
        "C:/Windows/Fonts/timesbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    ),
    "mono": (
        "C:/Windows/Fonts/consola.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    ),
}


@lru_cache(maxsize=96)
def font(face: str, size: int) -> ImageFont.FreeTypeFont:
    for candidate in _FONT_FILES.get(face, _FONT_FILES["sans"]):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # pragma: no cover - very old Pillow
        return ImageFont.load_default()


def centered(draw: ImageDraw.ImageDraw, y: int, message: str, face: str, size: int,
             fill=INK) -> None:
    draw.text((PAGE[0] // 2, y), message, font=font(face, size), fill=fill, anchor="mm")


def right_text(draw: ImageDraw.ImageDraw, x: int, y: int, message: str,
               face: str, size: int, fill=INK) -> None:
    draw.text((x, y), message, font=font(face, size), fill=fill, anchor="rm")


def footer(image: Image.Image, *, height: int = 34, size: int = 14) -> None:
    draw = ImageDraw.Draw(image)
    width, full_height = image.size
    top = full_height - height
    draw.rectangle([0, top, width, full_height], fill=(239, 235, 226))
    draw.line([0, top, width, top], fill=LINE, width=1)
    draw.text(
        (width // 2, top + height // 2),
        FOOTER_TEXT,
        font=font("sans", size),
        fill=(88, 86, 82),
        anchor="mm",
    )


def draw_seal(draw: ImageDraw.ImageDraw, cx: int, cy: int, radius: int,
              accent: tuple[int, int, int], lines: Iterable[str]) -> None:
    draw.ellipse(
        [cx - radius, cy - radius, cx + radius, cy + radius],
        outline=accent,
        width=4,
    )
    draw.ellipse(
        [cx - radius + 13, cy - radius + 13, cx + radius - 13, cy + radius - 13],
        outline=accent,
        width=1,
    )
    labels = list(lines)
    start = cy - (len(labels) - 1) * 15
    for index, label in enumerate(labels):
        draw.text(
            (cx, start + index * 30),
            label,
            font=font("sans_bold" if index == 1 else "sans", 15 if index == 2 else 17),
            fill=accent,
            anchor="mm",
        )


def grade_for(marks: int) -> str:
    if marks >= 80:
        return "A"
    if marks >= 70:
        return "B"
    if marks >= 60:
        return "C"
    return "D"


def page_frame(accent: tuple[int, int, int]) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", PAGE, PAPER)
    draw = ImageDraw.Draw(image)
    draw.rectangle([36, 36, PAGE[0] - 36, PAGE[1] - 56], outline=accent, width=5)
    draw.rectangle([50, 50, PAGE[0] - 50, PAGE[1] - 70], outline=LINE, width=1)
    draw.rectangle([50, 50, PAGE[0] - 50, 66], fill=accent)
    return image, draw


# ---------------------------------------------------------------------------
# Mark sheets
# ---------------------------------------------------------------------------


def make_marksheet(level: int) -> Image.Image:
    info = CLASS_INFO[level]
    subjects = SUBJECTS[level]
    accent = info["accent"]
    soft = info["soft"]
    image, draw = page_frame(accent)

    # School letterhead.
    draw.text(
        (PAGE[0] // 2, 104),
        SCHOOL["name"].upper(),
        font=font("serif_bold", 29),
        fill=accent,
        anchor="mm",
    )
    centered(draw, 146, SCHOOL["address"], "sans", 19, MUTED)
    centered(draw, 174, SCHOOL["affiliation"], "sans", 17, MUTED)
    centered(draw, 200, SCHOOL["code"], "sans", 16, MUTED)

    draw.rectangle([76, 232, PAGE[0] - 76, 326], fill=soft)
    centered(draw, 264, "STATEMENT OF MARKS", "serif_bold", 44)
    centered(draw, 303, f"{info['label']}  ·  {info['exam']}", "sans", 21, accent)

    # Candidate particulars. Each label sits above its value so an OCR pass
    # reads the two as separate rows instead of treating identity numbers as
    # subject marks.
    draw.rectangle([76, 344, PAGE[0] - 76, 764], outline=LINE, width=1, fill=(249, 247, 241))
    detail_rows = (
        ("Name", STUDENT["name"]),
        ("Date of Birth", STUDENT["date_of_birth"]),
        ("Father's Name", STUDENT["father_name"]),
        ("Mother's Name", STUDENT["mother_name"]),
        ("Address", STUDENT["address"]),
        ("Register Number", info["register"]),
    )
    y = 364
    for label, value in detail_rows:
        draw.text((104, y), label.upper(), font=font("sans", 15), fill=MUTED, anchor="lm")
        draw.line([104, y + 17, 600, y + 17], fill=(232, 227, 217), width=1)
        draw.text((104, y + 36), value, font=font("sans_bold", 23), fill=INK, anchor="lm")
        y += 67

    # Photo box: a drawn silhouette, not a real person and not a photograph.
    draw.rectangle([930, 372, 1112, 614], outline=LINE, width=1, fill=(246, 244, 238))
    draw.ellipse([988, 404, 1054, 470], fill=(208, 203, 193))
    draw.rounded_rectangle([954, 484, 1088, 614], radius=38, fill=(208, 203, 193))

    # Marks table.
    left, right = 76, PAGE[0] - 76
    top = 790
    header_height = 54
    row_height = 56
    draw.rectangle([left, top, right, top + header_height], fill=accent)
    draw.text((left + 24, top + header_height // 2), "Subject", font=font("sans_bold", 20), fill=WHITE, anchor="lm")
    right_text(draw, 748, top + header_height // 2, "Maximum", "sans_bold", 19, WHITE)
    right_text(draw, 928, top + header_height // 2, "Obtained", "sans_bold", 19, WHITE)
    right_text(draw, 1032, top + header_height // 2, "Grade", "sans_bold", 19, WHITE)
    right_text(draw, 1132, top + header_height // 2, "Result", "sans_bold", 19, WHITE)

    y = top + header_height
    total = 0
    maximum_total = 0
    for index, (subject, marks) in enumerate(subjects):
        total += marks
        maximum_total += 100
        if index % 2 == 1:
            draw.rectangle([left, y, right, y + row_height], fill=(246, 243, 236))
        draw.text((left + 24, y + row_height // 2), subject, font=font("sans", 21), fill=INK, anchor="lm")
        right_text(draw, 748, y + row_height // 2, "100", "sans_bold", 24)
        right_text(draw, 928, y + row_height // 2, str(marks), "sans_bold", 24)
        right_text(draw, 1032, y + row_height // 2, grade_for(marks), "sans_bold", 20)
        right_text(draw, 1132, y + row_height // 2, "PASS", "sans", 18, GREEN)
        draw.line([left, y + row_height, right, y + row_height], fill=LINE, width=1)
        y += row_height

    draw.rectangle([left, y, right, y + 64], fill=soft)
    draw.text((left + 24, y + 32), "Total", font=font("sans_bold", 22), fill=INK, anchor="lm")
    right_text(draw, 748, y + 32, str(maximum_total), "sans_bold", 24)
    right_text(draw, 928, y + 32, str(total), "sans_bold", 24)
    draw.text(
        (right - 24, y + 32),
        f"Percentage: {total / maximum_total * 100:.2f}%",
        font=font("sans_bold", 19),
        fill=accent,
        anchor="rm",
    )

    draw.text((left + 4, 1290), "Result", font=font("sans", 18), fill=MUTED, anchor="lm")
    draw.text((left + 92, 1290), "PASS", font=font("sans_bold", 28), fill=GREEN, anchor="lm")
    draw.text((left + 4, 1332), "Date of Issue", font=font("sans", 18), fill=MUTED, anchor="lm")
    draw.text((left + 138, 1332), info["issued"], font=font("sans", 20), fill=INK, anchor="lm")

    draw.text(
        (PAGE[0] // 2, 1394),
        "Marks are shown against a maximum of 100 for each subject.",
        font=font("sans", 18),
        fill=MUTED,
        anchor="mm",
    )

    # Signature and school seal.
    draw_seal(draw, 984, 1500, 82, accent, ("KAVERI VALLEY", "SAMPLE", "NOT VALID"))
    draw.line([700, 1590, 1116, 1590], fill=INK, width=1)
    draw.text((908, 1614), "Controller of Examinations", font=font("serif", 21), fill=INK, anchor="mm")
    draw.text((130, 1540), "This statement is issued by the school", font=font("sans", 16), fill=MUTED, anchor="lm")
    draw.text((130, 1568), "for educational assistance purposes only.", font=font("sans", 16), fill=MUTED, anchor="lm")

    footer(image)
    return image


# ---------------------------------------------------------------------------
# Aadhaar-style card
# ---------------------------------------------------------------------------


def make_aadhaar() -> Image.Image:
    image = Image.new("RGB", CARD, (251, 249, 242))
    draw = ImageDraw.Draw(image)

    # Slim official band and border. The band is plain rather than tricolour
    # so Tesseract does not read its blocks as stray letters.
    draw.rectangle([0, 0, CARD[0], 8], fill=(190, 156, 94))
    draw.rectangle([38, 44, CARD[0] - 38, CARD[1] - 46], outline=LINE, width=2)

    # Synthetic authority mark (not a real emblem).
    draw.ellipse([70, 76, 132, 138], fill=(245, 238, 222), outline=(190, 156, 94), width=2)
    draw.text((101, 107), "N", font=font("serif_bold", 34), fill=(150, 112, 50), anchor="mm")
    draw.text((150, 82), "GOVERNMENT OF NILAVARI", font=font("sans_bold", 21), fill=INK)
    draw.text((150, 112), "Unique Identification Authority of Nilavari", font=font("sans", 17), fill=MUTED)
    draw.text((74, 160), "Aadhaar", font=font("serif_bold", 50), fill=INK)
    draw.line([74, 210, 850, 210], fill=INK, width=2)

    rows = (
        ("Name", STUDENT["name"], 258),
        ("Date of Birth", STUDENT["date_of_birth"], 314),
        ("Gender", STUDENT["gender"], 364),
        ("Address", STUDENT["address"], 414),
    )
    for label, value, y in rows:
        draw.text((78, y), f"{label}: {value}", font=font("sans_bold" if label == "Name" else "sans", 27 if label == "Name" else 23), fill=INK)

    draw.text((78, 494), "Aadhaar Number", font=font("sans", 18), fill=MUTED)
    draw.rectangle([74, 522, 790, 616], fill=(245, 239, 226), outline=(222, 208, 182), width=1)
    draw.text((102, 568), grouped(AADHAAR), font=font("sans_bold", 32), fill=INK, anchor="lm")

    draw.text((78, 648), "Aadhaar is proof of identity, not citizenship.", font=font("sans", 16), fill=MUTED)
    draw.text((78, 674), "This card is a synthetic sample and is not valid for any purpose.", font=font("sans", 16), fill=RED)

    # Decorative sample emblem in the top-right corner. It sits above the
    # identity rows so its words never merge into the printed name or gender.
    draw.ellipse([982, 102, 1114, 234], fill=(248, 245, 236), outline=(154, 123, 67), width=3)
    draw.ellipse([998, 118, 1098, 218], outline=(191, 166, 117), width=1)
    draw.text((1048, 146), "NILAVARI", font=font("sans_bold", 14), fill=(128, 99, 50), anchor="mm")
    draw.text((1048, 168), "SAMPLE", font=font("sans_bold", 18), fill=(128, 99, 50), anchor="mm")
    draw.text((1048, 191), "NOT VALID", font=font("sans", 12), fill=(128, 99, 50), anchor="mm")

    footer(image)
    return image


# ---------------------------------------------------------------------------
# Certificates
# ---------------------------------------------------------------------------


def make_certificate(
    *,
    title: str,
    accent: tuple[int, int, int],
    soft: tuple[int, int, int],
    certificate_number: str,
    issue_date: str,
    issue_date_short: str,
    amount_rows: tuple[tuple[str, str], ...],
    declaration: str,
    seal_lines: tuple[str, str, str],
) -> Image.Image:
    image, draw = page_frame(accent)
    centered(draw, 104, "GOVERNMENT OF NILAVARI", "sans_bold", 23, MUTED)
    centered(draw, 138, "Revenue Department  ·  Taluk Office, Nilavari", "sans", 19, MUTED)
    centered(draw, 226, title, "serif_bold", 50)

    draw.rectangle([112, 282, PAGE[0] - 112, 342], fill=soft)
    draw.text((140, 312), f"Certificate No: {certificate_number}", font=font("sans_bold", 21), fill=INK, anchor="lm")
    draw.text((PAGE[0] - 140, 312), f"Date of Issue: {issue_date_short}", font=font("sans_bold", 21), fill=INK, anchor="rm")

    draw.text((112, 390), "This is to certify that", font=font("serif", 21), fill=MUTED)

    rows = (
        ("Name", STUDENT["name"]),
        ("Father's Name", STUDENT["father_name"]),
        ("Mother's Name", STUDENT["mother_name"]),
        ("Date of Birth", STUDENT["date_of_birth"]),
        ("Address", STUDENT["address"]),
    )
    y = 438
    for label, value in rows:
        draw.text((132, y), f"{label}:", font=font("sans", 19), fill=MUTED, anchor="lm")
        draw.text((380, y), value, font=font("sans_bold", 23), fill=INK, anchor="lm")
        draw.line([132, y + 24, PAGE[0] - 132, y + 24], fill=(235, 230, 221), width=1)
        y += 58

    # Highlighted certificate value(s).
    box_top = 760
    for index, (label, value) in enumerate(amount_rows):
        top = box_top + index * 74
        draw.rectangle([112, top, PAGE[0] - 112, top + 58], fill=(249, 246, 239))
        draw.text((140, top + 29), f"{label}: {value}", font=font("sans_bold", 25), fill=INK, anchor="lm")
        draw.line([112, top + 58, PAGE[0] - 112, top + 58], fill=LINE, width=1)

    draw.text((112, 1022), declaration, font=font("sans", 20), fill=INK)
    draw.text((112, 1070), "The details recorded above have been verified against the revenue records.", font=font("sans", 18), fill=MUTED)
    draw.text((112, 1104), "This certificate is valid only for the educational assistance scheme.", font=font("sans", 18), fill=MUTED)

    draw.text((112, 1196), "Purpose", font=font("sans", 18), fill=MUTED)
    draw.text((230, 1196), "Educational assistance", font=font("sans_bold", 21), fill=INK)
    draw.text((112, 1240), "Issued at", font=font("sans", 18), fill=MUTED)
    draw.text((230, 1240), "Nilavari Taluk Office", font=font("sans_bold", 21), fill=INK)
    draw.text((112, 1284), "Date", font=font("sans", 18), fill=MUTED)
    draw.text((230, 1284), issue_date, font=font("sans_bold", 21), fill=INK)

    draw_seal(draw, 992, 1352, 104, accent, seal_lines)
    draw.line([700, 1512, 1128, 1512], fill=INK, width=1)
    draw.text((914, 1538), "Tahsildar, Nilavari", font=font("serif", 21), fill=INK, anchor="mm")
    draw.text((914, 1564), "Revenue Department", font=font("sans", 16), fill=MUTED, anchor="mm")

    draw.text((112, 1428), "Signature of the issuing authority", font=font("sans", 16), fill=MUTED)
    draw.text((112, 1610), "Certificate No. and date are printed above for verification.", font=font("sans", 15), fill=MUTED)

    footer(image)
    return image


def make_income_certificate() -> Image.Image:
    return make_certificate(
        title="Income Certificate",
        accent=MAROON,
        soft=MAROON_SOFT,
        certificate_number=INCOME["certificate_number"],
        issue_date=INCOME["issue_date"],
        issue_date_short=INCOME["issue_date_short"],
        amount_rows=(
            ("Annual Income", INCOME["amount"]),
            ("Income in Words", INCOME["amount_words"]),
            ("Financial Year", INCOME["financial_year"]),
        ),
        declaration="The annual income of the applicant is recorded as stated above.",
        seal_lines=("NILAVARI", "SAMPLE", "NOT VALID"),
    )


def make_community_certificate() -> Image.Image:
    return make_certificate(
        title="Community Certificate",
        accent=TEAL,
        soft=(226, 242, 238),
        certificate_number=COMMUNITY["certificate_number"],
        issue_date=COMMUNITY["issue_date"],
        issue_date_short=COMMUNITY["issue_date_short"],
        amount_rows=(
            ("Community", COMMUNITY["value"]),
            ("Community Description", COMMUNITY["description"]),
        ),
        declaration="The community of the applicant is recorded as stated above.",
        seal_lines=("NILAVARI", "SAMPLE", "NOT VALID"),
    )


def make_first_graduate_certificate() -> Image.Image:
    return make_certificate(
        title="First Graduate Certificate",
        accent=INDIGO,
        soft=(233, 235, 247),
        certificate_number=FIRST_GRADUATE["certificate_number"],
        issue_date=FIRST_GRADUATE["issue_date"],
        issue_date_short=FIRST_GRADUATE["issue_date_short"],
        amount_rows=(("First Graduate", FIRST_GRADUATE["value"]),),
        declaration="The applicant is recorded as the first graduate in the immediate family.",
        seal_lines=("NILAVARI", "SAMPLE", "NOT VALID"),
    )


# ---------------------------------------------------------------------------
# Drawn portrait
# ---------------------------------------------------------------------------


def make_portrait() -> Image.Image:
    width, height = PORTRAIT
    image = Image.new("RGB", PORTRAIT)
    pixels = image.load()
    for y in range(height):
        ratio = y / (height - 1)
        top = (214, 230, 236)
        bottom = (244, 227, 205)
        colour = tuple(
            int(top[channel] * (1 - ratio) + bottom[channel] * ratio)
            for channel in range(3)
        )
        for x in range(width):
            pixels[x, y] = colour

    draw = ImageDraw.Draw(image)
    skin = (207, 156, 117)
    skin_shadow = (178, 127, 92)
    skin_light = (226, 180, 143)
    hair = (52, 38, 31)
    hair_light = (83, 58, 46)
    shirt = (44, 75, 112)
    shirt_light = (63, 101, 145)

    # Shoulders and neck.
    draw.rounded_rectangle([52, 420, 398, 600], radius=78, fill=shirt)
    draw.polygon([(178, 410), (225, 470), (272, 410)], fill=skin_shadow)
    draw.rectangle([190, 352, 260, 448], fill=skin_shadow)
    draw.polygon([(122, 446), (225, 520), (328, 446), (368, 552), (82, 552)], fill=shirt_light)
    draw.polygon([(174, 430), (225, 490), (276, 430), (252, 420), (225, 448), (198, 420)], fill=(245, 241, 231))

    # Head, ears and hair.
    draw.ellipse([113, 92, 337, 390], fill=skin)
    draw.ellipse([96, 230, 128, 294], fill=skin_shadow)
    draw.ellipse([322, 230, 354, 294], fill=skin_shadow)
    draw.ellipse([104, 70, 346, 300], fill=hair)
    draw.ellipse([124, 96, 326, 272], fill=skin)
    draw.polygon([(104, 178), (130, 118), (178, 90), (120, 148)], fill=hair_light)
    draw.ellipse([140, 72, 310, 168], fill=hair)

    # Eyes, brows, nose and mouth (cartoon, deliberately not a photograph).
    draw.ellipse([151, 214, 211, 258], fill=(252, 249, 241))
    draw.ellipse([239, 214, 299, 258], fill=(252, 249, 241))
    draw.ellipse([169, 222, 199, 252], fill=(81, 55, 37))
    draw.ellipse([251, 222, 281, 252], fill=(81, 55, 37))
    draw.ellipse([176, 229, 192, 245], fill=(20, 16, 14))
    draw.ellipse([258, 229, 274, 245], fill=(20, 16, 14))
    draw.ellipse([184, 229, 191, 236], fill=WHITE)
    draw.ellipse([266, 229, 273, 236], fill=WHITE)
    draw.arc([148, 194, 214, 224], 200, 342, fill=hair, width=7)
    draw.arc([236, 194, 302, 224], 198, 340, fill=hair, width=7)
    draw.line([154, 210, 208, 210], fill=hair, width=3)
    draw.line([242, 210, 296, 210], fill=hair, width=3)
    draw.polygon([(225, 250), (215, 303), (232, 311)], fill=skin_shadow)
    draw.ellipse([209, 300, 241, 316], fill=skin_shadow)
    draw.arc([206, 300, 244, 319], 160, 300, fill=(148, 94, 65), width=2)

    # Smile, cheeks and chin.
    draw.ellipse([158, 296, 196, 322], fill=(216, 151, 130))
    draw.ellipse([254, 296, 292, 322], fill=(216, 151, 130))
    draw.ellipse([184, 322, 266, 354], fill=(118, 58, 56))
    draw.arc([180, 310, 270, 356], 200, 340, fill=(88, 41, 40), width=3)
    draw.ellipse([202, 329, 248, 341], fill=(215, 138, 127))
    draw.line([198, 350, 252, 350], fill=(92, 48, 47), width=3)
    draw.arc([186, 338, 264, 376], 25, 155, fill=skin_light, width=2)

    # Collar shadows and a simple studio vignette.
    draw.line([82, 552, 368, 552], fill=shirt, width=4)
    draw.arc([96, 86, 354, 402], 180, 360, fill=(188, 168, 147), width=1)
    draw.text(
        (width - 14, 16),
        "DRAWN ILLUSTRATION",
        font=font("sans_bold", 10),
        fill=(92, 94, 105),
        anchor="rt",
    )

    footer(image, height=28, size=10)
    return image


# ---------------------------------------------------------------------------
# Text values and zip
# ---------------------------------------------------------------------------


def values_text() -> str:
    lines = [
        "MAATRAM VERIFY - SYNTHETIC DEMO VALUES",
        "Every value on this page is fictional. Use it to fill the demo form.",
        "",
        "STUDENT",
        f"Name: {STUDENT['name']}",
        f"Date of birth: {STUDENT['date_of_birth']} ({STUDENT['date_of_birth_iso']})",
        f"Gender: {STUDENT['gender']}",
        f"Father's name: {STUDENT['father_name']}",
        f"Mother's name: {STUDENT['mother_name']}",
        f"Address: {STUDENT['address']}",
        f"Phone: {STUDENT['phone']}",
        f"School: {SCHOOL['name']}",
        f"Board: {SCHOOL['board']}",
        "",
        "AADHAAR",
        f"Aadhaar number: {grouped(AADHAAR)}",
        "Verhoeff checksum: valid",
        "",
    ]
    for level in (10, 11, 12):
        info = CLASS_INFO[level]
        subjects = SUBJECTS[level]
        total = sum(mark for _, mark in subjects)
        maximum = len(subjects) * 100
        lines.extend(
            [
                f"CLASS {level}  ({info['exam']})",
                f"Register number: {info['register']}",
                f"Examination year: {info['exam'].split()[-1]}",
                f"Board: {SCHOOL['board']}",
                "Subjects:",
            ]
        )
        lines.extend(f"  {subject}: {mark} / 100" for subject, mark in subjects)
        lines.extend(
            [
                f"  Total: {total} / {maximum}",
                f"  Percentage: {total / maximum * 100:.2f}%",
                "",
            ]
        )

    lines.extend(
        [
            "SUPPORTING CERTIFICATES",
            f"Income certificate number: {INCOME['certificate_number']}",
            f"Income certificate issue date: {INCOME['issue_date_short']}",
            f"Annual income: {INCOME['amount']}",
            f"Community certificate number: {COMMUNITY['certificate_number']}",
            f"Community certificate issue date: {COMMUNITY['issue_date_short']}",
            f"Community: {COMMUNITY['value']} ({COMMUNITY['description']})",
            f"First graduate certificate number: {FIRST_GRADUATE['certificate_number']}",
            f"First graduate certificate issue date: {FIRST_GRADUATE['issue_date_short']}",
            f"First graduate: {FIRST_GRADUATE['value']}",
            "",
            "Aadhaar is shown with its full 12 digits because this is a synthetic",
            "training pack. Never use these values as real identity information.",
        ]
    )
    return "\n".join(lines) + "\n"


def write_zip(files: Iterable[str]) -> None:
    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in files:
            archive.write(OUT_DIR / name, arcname=f"demo_documents/{name}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    outputs: list[str] = []

    for level in (10, 11, 12):
        name = f"marksheet_class{level}.jpg"
        make_marksheet(level).save(OUT_DIR / name, format="JPEG", quality=94, optimize=True, progressive=False)
        outputs.append(name)

    documents = (
        ("aadhaar.jpg", make_aadhaar()),
        ("income_certificate.jpg", make_income_certificate()),
        ("community_certificate.jpg", make_community_certificate()),
        ("first_graduate_certificate.jpg", make_first_graduate_certificate()),
        ("profile_photo.jpg", make_portrait()),
    )
    for name, image in documents:
        image.save(OUT_DIR / name, format="JPEG", quality=94, optimize=True, progressive=False)
        outputs.append(name)

    (OUT_DIR / "values.txt").write_text(values_text(), encoding="utf-8")
    outputs.append("values.txt")
    write_zip(outputs)

    print(f"Wrote {len(outputs)} files to {OUT_DIR}")
    for name in outputs:
        path = OUT_DIR / name
        print(f"  {path.stat().st_size:>9,}  {path.relative_to(ROOT)}")
    print(f"  {ZIP_PATH.stat().st_size:>9,}  {ZIP_PATH.relative_to(ROOT)}")
    print(f"Verified Aadhaar number: {grouped(AADHAAR)} (Verhoeff valid={verhoeff_valid(AADHAAR)})")


if __name__ == "__main__":
    main()
