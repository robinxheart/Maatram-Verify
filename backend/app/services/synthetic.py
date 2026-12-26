"""Deterministic synthetic corpus for accuracy evaluation and demos.

Every mark sheet is generated from a fixed seed, carries a fictional identity,
and is paired with the exact values printed on it. Variants add the kind of
degradation a real phone photograph brings: grain, blur, a slight tilt, uneven
light and JPEG compression. Photos use a public-domain stand-in portrait and
controlled perturbations, so each photo fixture has a known rule outcome.
"""

from __future__ import annotations

import io
import json
import random
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from app.core.config import ASSETS_DIR, SYNTHETIC_DIR, rules
from app.validators.aadhaar import verhoeff_checksum_digit, verhoeff_valid

PAPER = (250, 248, 240)
INK = (28, 27, 22)
MUTED = (110, 105, 92)
LINE = (196, 190, 174)
HEADER_FILL = (236, 231, 218)
ACCENT = (166, 58, 27)
WARM = (231, 225, 211)

SHEET_SIZE = (1240, 1754)
CARD_SIZE = (1240, 780)
VARIANTS = ("clean", "noise", "blur", "rotate", "shadow", "jpeg")
CLASS11_CASES = 6

NAMES = (
    "AARAV NATARAJAN",
    "DIYA MENON",
    "KARTHIK RANGANATHAN",
    "MEERA BALAKRISHNAN",
    "NITHIN VARGHESE",
    "PRIYANKA SELVAM",
    "RAHUL CHANDRASEKHAR",
    "SAHANA IYER",
    "TARUN MOHAN",
    "VAISHNAVI RAJENDRAN",
    "ADITYA NARAYANAN",
    "BHAVANA SURESH",
    "DINESH KUMARAVEL",
    "ESHA PRABHAKARAN",
    "GANESH SUNDARAM",
    "HARINI VENKATESAN",
    "IRFAN AHAMED",
    "JANANI MURUGAN",
    "KAVIN ALAGAPPAN",
    "LAKSHMI DEVI",
    "MANOJ PERUMAL",
    "NANDINI KRISHNAN",
    "OM PRAKASH",
    "PAVITHRA SHANMUGAM",
    "RITHIKA ARUNACHALAM",
    "SURIYA BHARATHI",
    "TRISHA GOPINATH",
    "UDHAYA KUMAR",
    "VARSHINI MOHANRAJ",
    "YASHWANTH RAMESH",
)

BASE_SUBJECTS = ("Mathematics", "English", "Physics", "Chemistry")
OPTIONAL_SUBJECTS = ("Computer Science", "Biology", "Accountancy", "Economics")

FONT_PATHS = {
    "serif": ("C:/Windows/Fonts/georgia.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"),
    "serif_bold": (
        "C:/Windows/Fonts/georgiab.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    ),
    "sans": ("C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    "sans_bold": (
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ),
    "mono": ("C:/Windows/Fonts/cour.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
}


def _font(kind: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_PATHS[kind]:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # pragma: no cover - old Pillow
        return ImageFont.load_default()


def _grade(marks: int) -> str:
    if marks >= 90:
        return "A+"
    if marks >= 80:
        return "A"
    if marks >= 70:
        return "B+"
    return "B"


SHEET_LAYOUTS: dict[str, dict[str, Any]] = {
    "default": {
        "margin": 110,
        "board_size": 26,
        "title_size": 64,
        "subtitle_size": 24,
        "label_size": 17,
        "value_size": 27,
        "header_size": 20,
        "cell_size": 26,
        "footer_bold_size": 28,
        "footer_size": 19,
        "signature_size": 24,
        "field_column_gap": 520,
        "field_row_height": 74,
        "field_value_offset": 26,
        "table_top_offset": 190,
        "table_offsets": (520, 720, 880),
        "header_height": 58,
        "header_top_pad": 18,
        "row_height": 74,
        "cell_top_pad": 22,
        "footer_offset": 300,
        "footer_result_offset": 30,
        "footer_note_offset": 80,
        "footer_signature_offset": 150,
        "footer_line_offset": 190,
        "signature_width": 300,
    },
    "wide": {
        "margin": 86,
        "board_size": 24,
        "title_size": 58,
        "subtitle_size": 22,
        "label_size": 16,
        "value_size": 25,
        "header_size": 19,
        "cell_size": 24,
        "footer_bold_size": 26,
        "footer_size": 18,
        "signature_size": 22,
        "field_column_gap": 540,
        "field_row_height": 68,
        "field_value_offset": 25,
        "table_top_offset": 178,
        "table_offsets": (520, 760, 930),
        "header_height": 54,
        "header_top_pad": 17,
        "row_height": 68,
        "cell_top_pad": 20,
        "footer_offset": 280,
        "footer_result_offset": 28,
        "footer_note_offset": 74,
        "footer_signature_offset": 140,
        "footer_line_offset": 180,
        "signature_width": 280,
    },
    "narrow": {
        "margin": 136,
        "board_size": 24,
        "title_size": 60,
        "subtitle_size": 22,
        "label_size": 18,
        "value_size": 24,
        "header_size": 20,
        "cell_size": 25,
        "footer_bold_size": 27,
        "footer_size": 18,
        "signature_size": 23,
        "field_column_gap": 470,
        "field_row_height": 80,
        "field_value_offset": 28,
        "table_top_offset": 200,
        "table_offsets": (450, 650, 820),
        "header_height": 60,
        "header_top_pad": 18,
        "row_height": 80,
        "cell_top_pad": 26,
        "footer_offset": 260,
        "footer_result_offset": 28,
        "footer_note_offset": 78,
        "footer_signature_offset": 140,
        "footer_line_offset": 185,
        "signature_width": 280,
    },
}

SHEET_FONT_STYLES: dict[str, dict[str, str]] = {
    "default": {
        "board": "sans_bold",
        "title": "serif",
        "subtitle": "sans",
        "label": "sans",
        "value": "sans_bold",
        "header": "sans_bold",
        "subject": "sans",
        "numeric": "mono",
        "footer_bold": "sans_bold",
        "footer": "sans",
        "signature": "serif",
    },
    "serif": {
        "board": "serif_bold",
        "title": "serif",
        "subtitle": "serif",
        "label": "serif",
        "value": "serif_bold",
        "header": "serif_bold",
        "subject": "serif",
        "numeric": "serif_bold",
        "footer_bold": "serif_bold",
        "footer": "serif",
        "signature": "serif",
    },
    "sans": {
        "board": "sans_bold",
        "title": "sans_bold",
        "subtitle": "sans",
        "label": "sans",
        "value": "sans_bold",
        "header": "sans_bold",
        "subject": "sans",
        "numeric": "sans",
        "footer_bold": "sans_bold",
        "footer": "sans",
        "signature": "sans",
    },
    "mono": {
        "board": "mono",
        "title": "mono",
        "subtitle": "mono",
        "label": "mono",
        "value": "mono",
        "header": "mono",
        "subject": "mono",
        "numeric": "mono",
        "footer_bold": "mono",
        "footer": "mono",
        "signature": "mono",
    },
    "mixed": {
        "board": "serif_bold",
        "title": "sans_bold",
        "subtitle": "serif",
        "label": "mono",
        "value": "sans",
        "header": "serif_bold",
        "subject": "serif",
        "numeric": "mono",
        "footer_bold": "mono",
        "footer": "serif",
        "signature": "sans",
    },
}


def _render_sheet(
    name: str,
    register: str,
    exam_year: int,
    board: str,
    subjects: list[dict[str, Any]],
    *,
    class_level: int = 12,
    layout: str = "default",
    font_style: str = "default",
) -> Image.Image:
    if layout not in SHEET_LAYOUTS:
        raise ValueError(f"Unknown sheet layout: {layout}")
    if font_style not in SHEET_FONT_STYLES:
        raise ValueError(f"Unknown sheet font style: {font_style}")
    profile = SHEET_LAYOUTS[layout]
    fonts = SHEET_FONT_STYLES[font_style]
    width, height = SHEET_SIZE
    image = Image.new("RGB", (width, height), PAPER)
    draw = ImageDraw.Draw(image)
    margin = int(profile["margin"])
    roman = "XII" if class_level == 12 else "XI"
    subtitle = (
        f"Class {roman} · Higher Secondary Certificate Examination · March {exam_year}"
        if class_level == 12
        else f"Class {roman} · Higher Secondary First Year Examination · March {exam_year}"
    )

    draw.rectangle(
        [margin - 40, margin - 40, width - margin + 40, height - margin + 40],
        outline=LINE,
        width=2,
    )
    draw.text(
        (margin, margin),
        "STATE BOARD OF EXAMINATIONS",
        font=_font(fonts["board"], int(profile["board_size"])),
        fill=MUTED,
    )
    draw.text(
        (margin, margin + 56),
        "Statement of Marks",
        font=_font(fonts["title"], int(profile["title_size"])),
        fill=INK,
    )
    draw.line([margin, margin + 150, width - margin, margin + 150], fill=INK, width=2)
    draw.text(
        (margin, margin + 176),
        subtitle,
        font=_font(fonts["subtitle"], int(profile["subtitle_size"])),
        fill=MUTED,
    )

    fields = [
        ("Candidate", name),
        ("Register No.", register),
        ("Examination", f"March {exam_year}"),
        ("Board", board),
    ]
    top = margin + 250
    for index, (label, value) in enumerate(fields):
        column = index % 2
        row = index // 2
        x = margin + column * int(profile["field_column_gap"])
        y = top + row * int(profile["field_row_height"])
        draw.text(
            (x, y),
            label.upper(),
            font=_font(fonts["label"], int(profile["label_size"])),
            fill=MUTED,
        )
        draw.text(
            (x, y + int(profile["field_value_offset"])),
            value,
            font=_font(fonts["value"], int(profile["value_size"])),
            fill=INK,
        )

    table_top = top + int(profile["table_top_offset"])
    offsets = profile["table_offsets"]
    columns = [margin, *(margin + int(offset) for offset in offsets), width - margin]
    headers = ["Subject", "Maximum", "Obtained", "Grade"]
    header_height = int(profile["header_height"])
    draw.rectangle(
        [margin, table_top, width - margin, table_top + header_height],
        fill=HEADER_FILL,
    )
    for column, header in zip(columns, headers):
        offset = 0 if header == "Subject" else 8
        draw.text(
            (column + offset, table_top + int(profile["header_top_pad"])),
            header,
            font=_font(fonts["header"], int(profile["header_size"])),
            fill=INK,
        )
    draw.line([margin, table_top, width - margin, table_top], fill=INK, width=2)
    draw.line(
        [margin, table_top + header_height, width - margin, table_top + header_height],
        fill=LINE,
        width=1,
    )

    row_height = int(profile["row_height"])
    for index, subject in enumerate(subjects):
        y = table_top + header_height + index * row_height
        draw.line(
            [margin, y + row_height, width - margin, y + row_height],
            fill=LINE,
            width=1,
        )
        values = [
            str(subject["subject"]),
            str(subject["max_marks"]),
            str(subject["marks"]),
            str(subject["grade"]),
        ]
        for column, value in zip(columns, values):
            offset = 0 if column == margin else 8
            face = fonts["subject"] if column == margin else fonts["numeric"]
            draw.text(
                (column + offset, y + int(profile["cell_top_pad"])),
                value,
                font=_font(face, int(profile["cell_size"])),
                fill=INK,
            )

    footer = height - int(profile["footer_offset"])
    signature_width = int(profile["signature_width"])
    draw.line([margin, footer, width - margin, footer], fill=LINE, width=1)
    draw.text(
        (margin, footer + int(profile["footer_result_offset"])),
        "Result: PASS",
        font=_font(fonts["footer_bold"], int(profile["footer_bold_size"])),
        fill=INK,
    )
    draw.text(
        (margin, footer + int(profile["footer_note_offset"])),
        "Synthetic evaluation document · not a real student record.",
        font=_font(fonts["footer"], int(profile["footer_size"])),
        fill=MUTED,
    )
    draw.text(
        (width - margin - signature_width, footer + int(profile["footer_signature_offset"])),
        "Controller of Examinations",
        font=_font(fonts["signature"], int(profile["signature_size"])),
        fill=MUTED,
    )
    draw.line(
        [
            width - margin - signature_width,
            footer + int(profile["footer_line_offset"]),
            width - margin,
            footer + int(profile["footer_line_offset"]),
        ],
        fill=LINE,
        width=1,
    )
    return image


def synthetic_aadhaar(seed: int, *, valid: bool = True) -> str:
    """Return a 12-digit synthetic Aadhaar-shaped number.

    It starts with 0 or 1, is not issued to anybody, and only exists so the
    Verhoeff and masking paths can be measured. ``valid=False`` changes the
    check digit, which is enough to make the checksum fail.
    """

    rng = random.Random(seed)
    base = rng.choice("01") + "".join(str(rng.randrange(10)) for _ in range(10))
    number = base + verhoeff_checksum_digit(base)
    if valid:
        return number
    return number[:-1] + str((int(number[-1]) + 1) % 10)


def _qr_image(payload: str, target: int = 220) -> Image.Image:
    """Render one synthetic QR payload as a crisp RGB image."""

    encoder = cv2.QRCodeEncoder_create()
    matrix = encoder.encode(payload)
    if matrix is None or matrix.size == 0:
        raise ValueError("QR payload could not be encoded")
    modules = max(matrix.shape)
    scale = max(3, target // (modules + 8))
    gray = np.where(matrix == 0, 0, 255).astype(np.uint8)
    sized = cv2.resize(
        gray,
        (matrix.shape[1] * scale, matrix.shape[0] * scale),
        interpolation=cv2.INTER_NEAREST,
    )
    bordered = cv2.copyMakeBorder(
        sized,
        4 * scale,
        4 * scale,
        4 * scale,
        4 * scale,
        cv2.BORDER_CONSTANT,
        value=255,
    )
    return Image.fromarray(cv2.cvtColor(bordered, cv2.COLOR_GRAY2RGB))


def _qr_payload_xml(number: str, name: str, dob: str, gender: str = "M") -> str:
    """Minimal synthetic QR payload; the full number is never written to disk."""

    return (
        f'<PrintLetterBarcodeData uid="{number}" name="{name}" '
        f'gender="{gender}" dob="{dob}"/>'
    )


def _render_aadhaar(
    name: str,
    number: str,
    *,
    gender: str,
    address: str,
    date_of_birth: str | None = None,
    year_of_birth: int | None = None,
    qr_payload: str | None = None,
) -> Image.Image:
    width, height = CARD_SIZE
    image = Image.new("RGB", (width, height), PAPER)
    draw = ImageDraw.Draw(image)
    margin = 80

    draw.rectangle([0, 0, width, 18], fill=(244, 146, 54))
    draw.rectangle([0, 18, width, 30], fill=(255, 255, 255))
    draw.rectangle([0, 30, width, 48], fill=(19, 136, 8))
    draw.rectangle(
        [margin - 24, 70, width - margin + 24, height - 54],
        outline=LINE,
        width=2,
    )
    draw.text(
        (margin, 92),
        "GOVERNMENT OF INDIA",
        font=_font("sans_bold", 24),
        fill=MUTED,
    )
    draw.text(
        (margin, 128),
        "Unique Identification Authority of India",
        font=_font("sans", 22),
        fill=MUTED,
    )
    draw.text((margin, 168), "Aadhaar", font=_font("serif_bold", 58), fill=INK)
    draw.line([margin, 246, width - margin, 246], fill=LINE, width=1)

    draw.text((margin, 278), f"Name: {name}", font=_font("sans_bold", 31), fill=INK)
    line_y = 336
    if date_of_birth is not None:
        draw.text(
            (margin, line_y),
            f"Date of Birth: {date_of_birth}",
            font=_font("sans", 29),
            fill=INK,
        )
        line_y += 54
    elif year_of_birth is not None:
        draw.text(
            (margin, line_y),
            f"Year of Birth: {year_of_birth}",
            font=_font("sans", 29),
            fill=INK,
        )
        line_y += 54
    draw.text((margin, line_y), f"Gender: {gender}", font=_font("sans", 29), fill=INK)
    draw.text((margin, line_y + 54), f"Address: {address}", font=_font("sans", 27), fill=INK)

    draw.rectangle([margin, 548, width - margin, 650], fill=WARM)
    number_text = f"{number[:4]} {number[4:8]} {number[8:]}"
    draw.text(
        (margin + 38, 568),
        number_text,
        font=_font("mono", 58),
        fill=INK,
    )
    draw.text(
        (margin, height - 40),
        "Synthetic evaluation card · not a real Aadhaar.",
        font=_font("sans", 18),
        fill=MUTED,
    )
    if qr_payload:
        qr = _qr_image(qr_payload)
        image.paste(qr, (width - margin - qr.width, 272))
    return image


def _render_certificate(
    title: str,
    *,
    certificate_number: str,
    name: str,
    father_name: str,
    address: str,
    issue_date: str,
    rows: list[tuple[str, str]],
) -> Image.Image:
    width, height = SHEET_SIZE
    image = Image.new("RGB", (width, height), PAPER)
    draw = ImageDraw.Draw(image)
    margin = 120

    draw.rectangle(
        [margin - 42, margin - 42, width - margin + 42, height - margin + 42],
        outline=LINE,
        width=2,
    )
    draw.text(
        (margin, margin - 6),
        "GOVERNMENT OF TAMIL NADU",
        font=_font("sans_bold", 25),
        fill=MUTED,
    )
    draw.text(
        (margin, margin + 32),
        "Revenue Department · Taluk Office",
        font=_font("sans", 21),
        fill=MUTED,
    )
    draw.text((margin, margin + 104), title, font=_font("serif_bold", 62), fill=INK)
    draw.line([margin, margin + 208, width - margin, margin + 208], fill=INK, width=2)
    draw.text(
        (margin, margin + 238),
        f"Certificate No: {certificate_number}",
        font=_font("sans_bold", 28),
        fill=INK,
    )

    fields = [
        ("Name", name),
        ("Father's Name", father_name),
        ("Address", address),
    ]
    top = margin + 310
    for label, value in fields:
        draw.text((margin, top), f"{label}: {value}", font=_font("sans", 29), fill=INK)
        top += 66

    top += 18
    for label, value in rows:
        draw.text((margin, top), f"{label}: {value}", font=_font("sans_bold", 30), fill=INK)
        top += 68

    top += 22
    draw.text((margin, top), f"Date of Issue: {issue_date}", font=_font("sans", 29), fill=INK)

    footer = height - 330
    draw.line([margin, footer, width - margin, footer], fill=LINE, width=1)
    draw.text(
        (margin, footer + 34),
        "This certificate is issued for educational assistance purposes.",
        font=_font("sans", 21),
        fill=MUTED,
    )
    draw.text(
        (margin, footer + 92),
        "Synthetic evaluation document · not a real certificate.",
        font=_font("sans", 20),
        fill=MUTED,
    )
    draw.text(
        (width - margin - 300, footer + 170),
        "Tahsildar",
        font=_font("serif", 26),
        fill=MUTED,
    )
    draw.line([width - margin - 300, footer + 210, width - margin, footer + 210], fill=LINE, width=1)
    return image


def _apply_variant(image: Image.Image, variant: str, seed: int) -> tuple[Image.Image, str]:
    if variant == "clean":
        return image, "image/png"
    if variant == "noise":
        rng = np.random.default_rng(seed)
        pixels = np.asarray(image).astype(np.int16)
        noise = rng.normal(0, 9, size=pixels.shape).astype(np.int16)
        return Image.fromarray(np.clip(pixels + noise, 0, 255).astype(np.uint8), "RGB"), "image/png"
    if variant == "blur":
        return image.filter(ImageFilter.GaussianBlur(1.3)), "image/png"
    if variant == "rotate":
        angle = 0.9 + (seed % 3) * 0.25
        return (
            image.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=PAPER),
            "image/png",
        )
    if variant == "shadow":
        width, height = image.size
        gradient = np.linspace(0.78, 1.0, width, dtype=np.float32)[None, :, None]
        pixels = np.asarray(image).astype(np.float32) * gradient
        return Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), "RGB"), "image/png"
    if variant == "jpeg":
        return image, "image/jpeg"
    raise ValueError(f"Unknown sheet variant: {variant}")


def _entered_marks(
    subjects: list[dict[str, Any]], design: int, rng: random.Random
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    entered = [
        {
            "subject": row["subject"],
            "marks": row["marks"],
            "max_marks": row["max_marks"],
        }
        for row in subjects
    ]
    expected: dict[str, Any] = {
        "mismatches": [],
        "missing_upload": [],
        "extra_on_sheet": [],
    }

    if design in (1, 2):
        chosen = rng.sample(range(len(subjects)), design)
        for index in chosen:
            sheet_marks = subjects[index]["marks"]
            delta = rng.choice((-5, -3, 3, 4))
            entered_marks = sheet_marks + delta
            if not 0 <= entered_marks <= 100 or entered_marks == sheet_marks:
                entered_marks = sheet_marks - 2 if sheet_marks >= 2 else sheet_marks + 2
            entered[index]["marks"] = entered_marks
            expected["mismatches"].append(
                {
                    "subject": subjects[index]["subject"],
                    "entered": entered_marks,
                    "sheet": sheet_marks,
                }
            )
    elif design == 3:
        entered.append({"subject": "Biology", "marks": 71, "max_marks": 100})
        expected["missing_upload"].append("Biology")
    elif design == 4:
        dropped = entered.pop()
        expected["extra_on_sheet"].append(dropped["subject"])

    return entered, expected


def _noise_image(width: int, height: int, low: int, high: int, seed: int) -> Image.Image:
    rng = np.random.default_rng(seed)
    pixels = rng.integers(low, high + 1, size=(height, width, 3), dtype=np.uint8)
    return Image.fromarray(pixels, "RGB")


def _base_portrait() -> Image.Image:
    path = ASSETS_DIR / "portrait-standin.jpg"
    with Image.open(path) as source:
        image = source.convert("RGB")
    # The original is 512 x 600; crop to 480 x 600 so the frame is inside the
    # portrait aspect rules while keeping the whole face.
    left = (image.width - 480) // 2
    return image.crop((left, 0, left + 480, image.height))


def _photo_fixtures(root: Path) -> list[dict[str, Any]]:
    photos = root / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    base = _base_portrait()
    width, height = base.size
    fixtures: list[dict[str, Any]] = []

    def save(name: str, image: Image.Image, image_format: str = "PNG") -> str:
        suffix = ".jpg" if image_format == "JPEG" else f".{image_format.lower()}"
        path = photos / f"{name}{suffix}"
        if image_format == "JPEG":
            image.save(path, format="JPEG", quality=88)
            return f"photos/{path.name}"
        image.save(path, format=image_format)
        return f"photos/{path.name}"

    def add(
        slug: str,
        file: str,
        mime: str,
        expected: dict[str, str],
        expected_critical: list[str],
        note: str,
    ) -> None:
        fixtures.append(
            {
                "id": f"photo-{slug}",
                "file": file,
                "mime": mime,
                "expected": expected,
                "expected_critical": expected_critical,
                "note": note,
            }
        )

    good = save("photo-good", base)
    add(
        "good",
        good,
        "image/png",
        {
            "Resolution": "pass",
            "Aspect ratio": "pass",
            "Orientation": "pass",
            "File size": "pass",
            "Format": "pass",
            "Brightness": "pass",
            "Sharpness": "pass",
            "Exposure": "pass",
            "Face": "pass",
        },
        [],
        "Clean portrait, within every rule.",
    )

    dark = ImageEnhance.Brightness(base).enhance(0.32)
    add(
        "dark",
        save("photo-dark", dark),
        "image/png",
        {"Brightness": "fail"},
        ["Brightness"],
        "Underexposed portrait.",
    )

    washed = Image.blend(base, Image.new("RGB", (width, height), (255, 255, 255)), 0.82)
    add(
        "washed",
        save("photo-washed", washed),
        "image/png",
        {"Brightness": "fail"},
        ["Brightness", "Sharpness", "Exposure"],
        "Overexposed portrait; detail collapses along with the exposure.",
    )

    blurry = base.filter(ImageFilter.GaussianBlur(18))
    add(
        "blurry",
        save("photo-blurry", blurry),
        "image/png",
        {"Sharpness": "fail"},
        ["Sharpness"],
        "Heavily defocused portrait.",
    )

    blank = _noise_image(width, height, 170, 240, 4401)
    add(
        "blank",
        save("photo-blank", blank),
        "image/png",
        {"Exposure": "fail"},
        ["Exposure"],
        "Bright but no subject detail.",
    )

    small = base.resize((220, 275), Image.Resampling.LANCZOS)
    add(
        "lowres",
        save("photo-lowres", small),
        "image/png",
        {"Resolution": "fail"},
        ["Resolution"],
        "Thumbnail-sized portrait.",
    )

    landscape = base.rotate(90, expand=True)
    add(
        "landscape",
        save("photo-landscape", landscape),
        "image/png",
        {"Orientation": "fail", "Aspect ratio": "fail"},
        [],
        "Sideways portrait; warnings, not a rejection.",
    )

    no_face = _noise_image(width, height, 90, 210, 4402)
    add(
        "no-face",
        save("photo-no-face", no_face),
        "image/png",
        {"Face": "fail"},
        [],
        "No face in frame; reviewer warning.",
    )

    two = Image.new("RGB", (640, 800), (232, 226, 212))
    first = base.resize((300, 375), Image.Resampling.LANCZOS)
    second = first.copy()
    two.paste(first, (10, 220))
    two.paste(second, (330, 220))
    add(
        "two-faces",
        save("photo-two-faces", two),
        "image/png",
        {"Face": "fail"},
        [],
        "Two faces in the frame.",
    )

    tiny = _noise_image(width, height, 105, 195, 4403)
    tiny_face = base.resize((64, 80), Image.Resampling.LANCZOS)
    tiny.paste(tiny_face, (208, 260))
    add(
        "tiny-face",
        save("photo-tiny-face", tiny),
        "image/png",
        {"Face": "fail"},
        [],
        "Subject too small in the frame.",
    )

    bmp = save("photo-bmp", base, "BMP")
    add(
        "bmp",
        bmp,
        "image/bmp",
        {"Format": "fail"},
        ["Format"],
        "Unsupported container.",
    )

    return fixtures


def _document_fixtures(root: Path, seed: int) -> list[dict[str, Any]]:
    """Render supporting documents with their exact printed values.

    Aadhaar fixtures carry only the masked last four digits and the expected
    checksum state in ground truth. The full synthetic number is never written
    to ``dataset.json``.
    """

    folder = root / "documents"
    folder.mkdir(parents=True, exist_ok=True)
    fixtures: list[dict[str, Any]] = []

    def save(slug: str, image: Image.Image, variant: str) -> tuple[str, str]:
        rendered, mime = _apply_variant(image, variant, seed + len(fixtures) * 19)
        suffix = ".jpg" if mime == "image/jpeg" else ".png"
        path = folder / f"{slug}{suffix}"
        if mime == "image/jpeg":
            rendered.save(path, format="JPEG", quality=74)
        else:
            rendered.save(path, format="PNG", optimize=True)
        return f"documents/{path.name}", mime

    def add(
        slug: str,
        kind: str,
        image: Image.Image,
        variant: str,
        expected: dict[str, Any],
        note: str,
    ) -> None:
        file, mime = save(slug, image, variant)
        fixtures.append(
            {
                "id": slug,
                "kind": kind,
                "file": file,
                "mime": mime,
                "variant": variant,
                "expected": expected,
                "note": note,
            }
        )

    people = [
        (NAMES[0], "Ravi Natarajan", "12, Gandhi Street, Chennai 600028", "Male"),
        (NAMES[1], "Suresh Menon", "44, Lake View Road, Kochi 682016", "Female"),
        (NAMES[2], "Ranganathan Iyer", "8, Temple Street, Madurai 625001", "Male"),
        (NAMES[3], "Balakrishnan Nair", "17, Beach Road, Thiruvananthapuram 695001", "Female"),
        (NAMES[4], "Varghese Thomas", "5, Hill Colony, Coimbatore 641002", "Male"),
        (NAMES[5], "Selvam Murugan", "23, Market Street, Salem 636001", "Female"),
        (NAMES[6], "Chandrasekhar Rao", "61, Park Avenue, Trichy 620001", "Male"),
        (NAMES[7], "Iyer Subramanian", "9, River Bank, Thanjavur 613001", "Female"),
        (NAMES[8], "Mohan Raj", "31, School Street, Vellore 632001", "Male"),
        (NAMES[9], "Rajendran Pillai", "72, Garden Road, Kanchipuram 631501", "Female"),
        (NAMES[10], "Narayanan Kutty", "15, Fort Road, Tirunelveli 627001", "Male"),
        (NAMES[11], "Suresh Babu", "40, Bazaar Street, Erode 638001", "Female"),
    ]

    aadhaar_specs = [
        ("aadhaar-valid-dob", 0, "clean", True, "2008-04-18", None, "18/04/2008"),
        ("aadhaar-valid-year", 1, "rotate", True, "2007", 2007, None),
        ("aadhaar-valid-jpeg", 2, "jpeg", True, "2007-09-07", None, "07/09/2007"),
        ("aadhaar-invalid-checksum", 3, "clean", False, "2007-11-22", None, "22/11/2007"),
    ]
    for offset, (slug, person_index, variant, valid, birth_detail, year, date_text) in enumerate(
        aadhaar_specs
    ):
        name, _father, address, gender = people[person_index]
        number = synthetic_aadhaar(seed + 500 + offset, valid=valid)
        image = _render_aadhaar(
            name,
            number,
            gender=gender,
            address=address,
            date_of_birth=date_text,
            year_of_birth=year,
        )
        add(
            slug,
            "aadhaar",
            image,
            variant,
            {
                "name": name,
                "birth_detail": birth_detail,
                "aadhaar_last4": number[-4:],
                "checksum_valid": valid,
                "gender": gender,
            },
            (
                "Verhoeff-valid synthetic number with a printed date of birth."
                if valid and date_text
                else "Verhoeff-valid synthetic number with only a year of birth."
                if valid
                else "Synthetic number whose last digit fails the Verhoeff checksum."
            ),
        )

    certificate_specs = [
        (
            "income-valid",
            "income_certificate",
            4,
            "clean",
            "Income Certificate",
            "INC/2026/0042",
            "12/04/2026",
            "2026-04-12",
            [("Annual Income", "INR 1,80,000")],
            {"annual_income": 180000},
            "Annual income below the assistance threshold.",
        ),
        (
            "income-jpeg",
            "income_certificate",
            5,
            "jpeg",
            "Income Certificate",
            "INC/2026/0077",
            "19/04/2026",
            "2026-04-19",
            [("Annual Income", "INR 2,40,000")],
            {"annual_income": 240000},
            "Compressed certificate still below the threshold.",
        ),
        (
            "income-above-threshold",
            "income_certificate",
            6,
            "shadow",
            "Income Certificate",
            "INC/2026/0104",
            "02/05/2026",
            "2026-05-02",
            [("Annual Income", "INR 3,20,000")],
            {"annual_income": 320000},
            "Uneven light; income printed above the threshold.",
        ),
        (
            "community-clean",
            "community_certificate",
            7,
            "clean",
            "Community Certificate",
            "COM/2026/0031",
            "10/05/2026",
            "2026-05-10",
            [("Community", "BC"), ("Category", "Backward Class")],
            {"community": "BC"},
            "Community stated as BC.",
        ),
        (
            "community-jpeg",
            "community_certificate",
            8,
            "jpeg",
            "Community Certificate",
            "COM/2026/0058",
            "16/05/2026",
            "2026-05-16",
            [("Community", "MBC"), ("Category", "Most Backward Class")],
            {"community": "MBC"},
            "Compressed certificate stating MBC.",
        ),
        (
            "first-graduate-yes",
            "first_graduate_certificate",
            9,
            "clean",
            "First Graduate Certificate",
            "FG/2026/0018",
            "03/06/2026",
            "2026-06-03",
            [("First Graduate", "YES"), ("Status", "First Graduate")],
            {"first_graduate": "yes"},
            "First graduate in the family.",
        ),
        (
            "first-graduate-no",
            "first_graduate_certificate",
            10,
            "clean",
            "First Graduate Certificate",
            "FG/2026/0025",
            "09/06/2026",
            "2026-06-09",
            [("Status", "Not a first graduate")],
            {"first_graduate": "no"},
            "Certificate records that the applicant is not a first graduate.",
        ),
        (
            "first-graduate-jpeg",
            "first_graduate_certificate",
            11,
            "jpeg",
            "First Graduate Certificate",
            "FG/2026/0039",
            "21/06/2026",
            "2026-06-21",
            [("First Graduate", "YES"), ("Status", "First Graduate")],
            {"first_graduate": "yes"},
            "Compressed first-graduate certificate.",
        ),
    ]
    for (
        slug,
        kind,
        person_index,
        variant,
        title,
        number,
        date_text,
        issue_date,
        rows,
        extra,
        note,
    ) in certificate_specs:
        name, father, address, _gender = people[person_index]
        image = _render_certificate(
            title,
            certificate_number=number,
            name=name,
            father_name=father,
            address=address,
            issue_date=date_text,
            rows=rows,
        )
        expected = {
            "name": name,
            "certificate_number": number,
            "issue_date": issue_date,
            **extra,
        }
        add(slug, kind, image, variant, expected, note)

    return fixtures


def _auth_subjects(first_mark: int = 82) -> list[dict[str, Any]]:
    marks = [first_mark, 74, 68, 91]
    return [
        {
            "subject": subject,
            "marks": mark,
            "max_marks": 100,
            "grade": _grade(mark),
        }
        for subject, mark in zip(BASE_SUBJECTS, marks)
    ]


def _marks_cell_box(row_index: int) -> tuple[int, int, int, int]:
    cell_top = 550 + 58 + row_index * 74
    return 834, cell_top + 8, 982, cell_top + 66


def _replace_mark_digit(sheet: Image.Image, first_mark: int = 96) -> Image.Image:
    """Paint over the first obtained-mark cell and draw a different mark."""

    edited = sheet.copy()
    draw = ImageDraw.Draw(edited)
    left, top, right, bottom = _marks_cell_box(0)
    draw.rectangle([left, top, right, bottom], fill=PAPER)
    draw.text((838, 550 + 58 + 22), str(first_mark), font=_font("mono", 26), fill=INK)
    return edited


def _replace_name(sheet: Image.Image, name: str, *, y_offset: int = 0) -> Image.Image:
    """Paint over the candidate name and redraw a different name."""

    edited = sheet.copy()
    draw = ImageDraw.Draw(edited)
    draw.rectangle([106, 380, 620, 426], fill=PAPER)
    draw.text((110, 386 + y_offset), name, font=_font("sans_bold", 27), fill=INK)
    return edited


def _paste_candidate_photo(
    sheet: Image.Image,
    photo: Image.Image,
    *,
    box: tuple[int, int, int, int] = (900, 1060, 216, 270),
) -> Image.Image:
    composed = sheet.copy()
    x, y, width, height = box
    resized = photo.resize((width, height), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(composed)
    draw.rectangle(
        [x - 6, y - 6, x + width + 6, y + height + 6],
        fill=(255, 255, 255),
        outline=LINE,
        width=2,
    )
    composed.paste(resized, (x, y))
    return composed


def _jpeg_bytes(image: Image.Image, quality: int) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=int(quality))
    return buffer.getvalue()


def _resave_screenshot_bytes(
    image: Image.Image,
    *,
    width: int = 900,
    first_quality: int = 72,
    second_quality: int = 52,
) -> bytes:
    resized = image.convert("RGB").resize(
        (width, max(1, int(round(image.height * width / image.width)))),
        Image.Resampling.LANCZOS,
    )
    with Image.open(io.BytesIO(_jpeg_bytes(resized, first_quality))) as first:
        first.load()
        return _jpeg_bytes(first.convert("RGB"), second_quality)


def _clean_noise_image(image: Image.Image, seed: int, std: float) -> Image.Image:
    rng = np.random.default_rng(seed)
    pixels = np.asarray(image.convert("RGB")).astype(np.float32)
    noise = rng.normal(0.0, float(std), size=pixels.shape).astype(np.float32)
    return Image.fromarray(
        np.clip(pixels + noise, 0, 255).astype(np.uint8), "RGB"
    )


def _phone_capture_bytes(
    image: Image.Image,
    seed: int,
    *,
    quality: int = 82,
    blur: float = 0.7,
    max_width: int = 1150,
    noise_std: float = 3.0,
) -> bytes:
    """Simulate a phone photo of a clean document (tilt, light falloff, blur)."""

    angle = (0.45 + (seed % 5) * 0.25) * (1 if seed % 2 == 0 else -1)
    captured = image.convert("RGB").rotate(
        angle,
        resample=Image.Resampling.BICUBIC,
        expand=True,
        fillcolor=PAPER,
    )
    if captured.width > max_width:
        ratio = max_width / captured.width
        captured = captured.resize(
            (
                max_width,
                max(1, int(round(captured.height * ratio))),
            ),
            Image.Resampling.LANCZOS,
        )
    if blur > 0:
        captured = captured.filter(ImageFilter.GaussianBlur(blur))
    pixels = np.asarray(captured).astype(np.float32)
    width, height = captured.size
    if seed % 2 == 0:
        falloff = np.linspace(0.78, 1.02, width, dtype=np.float32)[None, :, None]
    else:
        falloff = np.linspace(1.02, 0.76, width, dtype=np.float32)[None, :, None]
    vertical = np.linspace(1.0, 0.92, height, dtype=np.float32)[:, None, None]
    rng = np.random.default_rng(seed + 7919)
    noise = rng.normal(0.0, float(noise_std), size=pixels.shape).astype(np.float32)
    pixels = np.clip(pixels * falloff * vertical + noise, 0, 255).astype(np.uint8)
    return _jpeg_bytes(Image.fromarray(pixels, "RGB"), int(quality))


def _authenticity_fixtures(root: Path, seed: int, dataset_name: str) -> list[dict[str, Any]]:
    """Generate tampered and clean authenticity samples with ground truth.

    Each of the six tamper types has five controlled samples (30 total). The
    30 clean samples cover varied sheet layouts and fonts, scan grain, phone
    photos (tilt, uneven lighting, blur), WhatsApp-style recompression and
    slight rotation. Only masked last-four Aadhaar digits are written to
    ground truth. A dedicated ``authenticity/ground_truth.json`` ships beside
    the images and the same list is embedded in ``dataset.json``.
    """

    folder = root / "authenticity"
    folder.mkdir(parents=True, exist_ok=True)
    samples: list[dict[str, Any]] = []
    board = "State Board of Examinations"

    def add(
        slug: str,
        content: Image.Image | bytes,
        *,
        kind: str,
        label: str,
        note: str,
        tamper_type: str | None = None,
        clean_type: str | None = None,
        recompressed: bool = False,
        expected: dict[str, Any] | None = None,
        jpeg: bool = False,
    ) -> None:
        suffix = ".jpg" if jpeg else ".png"
        path = folder / f"{slug}{suffix}"
        if isinstance(content, (bytes, bytearray)):
            path.write_bytes(bytes(content))
        elif jpeg:
            path.write_bytes(_jpeg_bytes(content, 80))
        else:
            content.save(path, format="PNG", optimize=True)
        sample: dict[str, Any] = {
            "id": slug,
            "file": f"authenticity/{path.name}",
            "mime": "image/jpeg" if jpeg else "image/png",
            "kind": kind,
            "label": label,
            "recompressed": bool(recompressed),
            "note": note,
        }
        if tamper_type is not None:
            sample["tamper_type"] = tamper_type
        if clean_type is not None:
            sample["clean_type"] = clean_type
        if expected is not None:
            sample["expected"] = expected
        samples.append(sample)

    photo = _base_portrait()

    # --- Tampered samples: five per edit type ------------------------------
    tamper_names = (
        "VIKRAM CHANDRAN",
        "ANJALI DESHMUKH",
        "SURESH KUMAR",
        "PRIYA NAIR",
        "ARJUN MEHTA",
    )
    for variant in range(5):
        name = NAMES[12 + variant]
        register = f"REG2026T{variant + 1:03d}"
        subjects = _auth_subjects()
        sheet = _render_sheet(name, register, 2026, board, subjects)

        # 1. Edited mark digit: repaint one mark, or copy a donor cell.
        if variant == 1:
            donor = _render_sheet(
                name, register, 2026, board, _auth_subjects(first_mark=95)
            )
            box = _marks_cell_box(0)
            edited = sheet.copy()
            edited.paste(donor.crop(box), box[:2])
            note = "Obtained-mark cell copy-pasted from a differently marked sheet."
        else:
            replaced_mark = (96, 95, 97, 64, 99)[variant]
            edited = _replace_mark_digit(sheet, first_mark=replaced_mark)
            note = f"First obtained mark repainted from 82 to {replaced_mark}."
        add(
            f"tamper-edited-mark-{variant + 1}",
            edited,
            kind="marksheet_12",
            label="tampered",
            tamper_type="edited_mark",
            note=note,
        )

        # 2. Changed name: same-aligned repaint or a shifted baseline.
        name_sheet = _render_sheet(
            name, f"REG2026N{variant + 1:03d}", 2026, board, subjects
        )
        y_offset = (0, 5, 2, 7, 0)[variant]
        edited_name = _replace_name(
            name_sheet, tamper_names[variant], y_offset=y_offset
        )
        add(
            f"tamper-changed-name-{variant + 1}",
            edited_name,
            kind="marksheet_12",
            label="tampered",
            tamper_type="changed_name",
            note=(
                "Candidate name repainted in place."
                if y_offset == 0
                else f"Candidate name repainted with a {y_offset} px baseline shift."
            ),
        )

        # 3. Spliced photo: a different portrait pasted into the sheet.
        photo_sheet = _render_sheet(
            name, f"REG2026P{variant + 1:03d}", 2026, board, subjects
        )
        if variant % 2 == 0:
            with Image.open(
                io.BytesIO(_jpeg_bytes(photo_sheet, 80 + variant * 2))
            ) as opened:
                opened.load()
                background = opened.convert("RGB")
            background_note = f"JPEG q{80 + variant * 2} mark sheet"
        else:
            background = photo_sheet
            background_note = "clean PNG mark sheet"
        spliced_photo = photo
        if variant in (0, 3):
            spliced_photo = ImageOps.mirror(spliced_photo)
        if variant in (1, 2, 4):
            spliced_photo = ImageEnhance.Contrast(spliced_photo).enhance(
                1.2 + variant * 0.08
            ).filter(ImageFilter.SHARPEN)
        if variant == 4:
            spliced_photo = ImageOps.flip(spliced_photo)
        add(
            f"tamper-spliced-photo-{variant + 1}",
            _paste_candidate_photo(background, spliced_photo),
            kind="marksheet_12",
            label="tampered",
            tamper_type="spliced_photo",
            note=(
                "Altered stand-in portrait pasted into the candidate photo box on a "
                f"{background_note}."
            ),
        )

        # 4. Copy-moved region: duplicate a table or header block into blank space.
        copy_sheet = _render_sheet(
            name, f"REG2026M{variant + 1:03d}", 2026, board, subjects
        )
        copy_specs = (
            ((110, 608, 720, 756), (110, 1040)),
            ((110, 110, 860, 330), (380, 1040)),
            ((110, 608, 740, 700), (110, 1120)),
            ((110, 550, 900, 650), (200, 1100)),
            ((120, 760, 640, 900), (430, 1000)),
        )
        block_box, destination = copy_specs[variant]
        block = copy_sheet.crop(block_box)
        copy_sheet.paste(block, destination)
        add(
            f"tamper-copy-move-{variant + 1}",
            copy_sheet,
            kind="marksheet_12",
            label="tampered",
            tamper_type="copy_moved_region",
            note=f"A {block_box[2] - block_box[0]}x{block_box[3] - block_box[1]} px block duplicated into blank lower space.",
        )

        # 5. Re-saved screenshot: altered mark or name, then screenshot-style resave.
        screenshot_source = _render_sheet(
            name, f"REG2026S{variant + 1:03d}", 2026, board, subjects
        )
        if variant % 2 == 0:
            screenshot = _replace_mark_digit(
                screenshot_source, first_mark=(96, 94, 97)[variant // 2]
            )
            altered = "Edited mark"
        else:
            screenshot = _replace_name(screenshot_source, tamper_names[variant])
            altered = "Changed-name"
        width, first_quality, second_quality = (
            (900, 72, 52),
            (900, 72, 52),
            (840, 68, 48),
            (960, 76, 55),
            (880, 70, 50),
        )[variant]
        add(
            f"tamper-resaved-screenshot-{variant + 1}",
            _resave_screenshot_bytes(
                screenshot,
                width=width,
                first_quality=first_quality,
                second_quality=second_quality,
            ),
            kind="marksheet_12",
            label="tampered",
            tamper_type="resaved_screenshot",
            note=(
                f"{altered} screenshot-resized to {width} px and JPEG-saved at "
                f"quality {first_quality}, then re-saved at quality {second_quality}."
            ),
            jpeg=True,
        )

        # 6. Wrong-QR certificate: printed Aadhaar number differs from QR payload.
        printed = synthetic_aadhaar(seed + 900 + variant * 4, valid=True)
        qr_number = synthetic_aadhaar(seed + 901 + variant * 4, valid=True)
        attempts = 0
        while qr_number[-4:] == printed[-4:] or qr_number == printed:
            attempts += 1
            qr_number = synthetic_aadhaar(seed + 930 + variant * 10 + attempts, valid=True)
        card_name = NAMES[16 + variant]
        dob = ("18/04/2008", "07/09/2007", "22/01/2008", "11/11/2007", "03/06/2008")[variant]
        qr_name = card_name if variant in (0, 2) else "OTHER STUDENT"
        payload = _qr_payload_xml(qr_number, qr_name, dob, gender="M")
        card = _render_aadhaar(
            card_name,
            printed,
            gender="Male",
            address="12, Gandhi Street, Chennai 600028",
            date_of_birth=dob,
            qr_payload=payload,
        )
        add(
            f"tamper-wrong-qr-{variant + 1}",
            card,
            kind="aadhaar",
            label="tampered",
            tamper_type="wrong_qr",
            expected={
                "qr_mismatch": True,
                "aadhaar_last4": printed[-4:],
                "qr_last4": qr_number[-4:],
            },
            note=(
                "Printed Aadhaar number differs from the QR payload number."
                if variant == 0
                else "QR payload number and details differ from the printed Aadhaar card."
            ),
        )

    # --- Clean samples ------------------------------------------------------
    clean_sheet = _render_sheet(
        NAMES[18], "REG2026C101", 2026, board, _auth_subjects()
    )
    add(
        "clean-marksheet-scan",
        clean_sheet,
        kind="marksheet_12",
        label="clean",
        clean_type="clean_scan",
        note="Unedited clean mark sheet render.",
    )
    add(
        "clean-marksheet-photo",
        _paste_candidate_photo(
            _render_sheet(NAMES[19], "REG2026C102", 2026, board, _auth_subjects()),
            photo,
        ),
        kind="marksheet_12",
        label="clean",
        clean_type="clean_scan",
        note="Unedited mark sheet with its original stand-in portrait in place.",
    )

    clean_number = synthetic_aadhaar(seed + 940, valid=True)
    clean_qr = _qr_payload_xml(clean_number, NAMES[20], "18/04/2008", gender="M")
    add(
        "clean-aadhaar-qr",
        _render_aadhaar(
            NAMES[20],
            clean_number,
            gender="Male",
            address="12, Gandhi Street, Chennai 600028",
            date_of_birth="18/04/2008",
            qr_payload=clean_qr,
        ),
        kind="aadhaar",
        label="clean",
        clean_type="clean_scan",
        expected={"qr_mismatch": False, "aadhaar_last4": clean_number[-4:]},
        note="Synthetic Aadhaar card with a matching QR payload.",
    )

    clean_cert = _render_certificate(
        "Income Certificate",
        certificate_number="INC/2026/0912",
        name=NAMES[21],
        father_name="Suresh Babu",
        address="40, Bazaar Street, Erode 638001",
        issue_date="12/04/2026",
        rows=[("Annual Income", "INR 1,80,000")],
    )
    add(
        "clean-certificate",
        clean_cert,
        kind="income_certificate",
        label="clean",
        clean_type="clean_scan",
        note="Unedited clean supporting certificate render.",
    )

    # Clean-but-recompressed (WhatsApp-style) samples.
    recompressed_sheet = _render_sheet(
        NAMES[22], "REG2026C201", 2026, board, _auth_subjects()
    )
    resized = recompressed_sheet.resize((1000, 1415), Image.Resampling.LANCZOS)
    add(
        "clean-recompressed-marksheet",
        _jpeg_bytes(resized, 58),
        kind="marksheet_12",
        label="clean",
        clean_type="clean_recompressed",
        recompressed=True,
        note="Clean mark sheet resized to 1000 px and JPEG-compressed at quality 58.",
        jpeg=True,
    )

    recompressed_cert = _render_certificate(
        "Community Certificate",
        certificate_number="COM/2026/0117",
        name=NAMES[23],
        father_name="Mohan Raj",
        address="31, School Street, Vellore 632001",
        issue_date="16/05/2026",
        rows=[("Community", "BC"), ("Category", "Backward Class")],
    )
    resized_cert = recompressed_cert.resize((760, 1075), Image.Resampling.LANCZOS)
    add(
        "clean-recompressed-certificate",
        _jpeg_bytes(resized_cert, 45),
        kind="community_certificate",
        label="clean",
        clean_type="clean_recompressed",
        recompressed=True,
        note="Clean certificate resized to 760 px and JPEG-compressed at quality 45.",
        jpeg=True,
    )

    # Clean slightly rotated scans.
    rotated_sheet, _ = _apply_variant(clean_sheet, "rotate", seed + 41)
    add(
        "clean-rotated-marksheet",
        rotated_sheet,
        kind="marksheet_12",
        label="clean",
        clean_type="clean_rotated",
        note="Clean mark sheet rotated by about one degree; no content edited.",
    )
    rotated_cert, _ = _apply_variant(clean_cert, "rotate", seed + 43)
    add(
        "clean-rotated-certificate",
        rotated_cert,
        kind="income_certificate",
        label="clean",
        clean_type="clean_rotated",
        note="Clean certificate rotated by about one degree; no content edited.",
    )

    # --- More clean scans: varied layouts, fonts and light scan grain -------
    style_cases = (
        ("clean-scan-wide-serif", NAMES[24], "REG2026C103", "wide", "serif", 3.0,
         "Wide mark sheet layout with serif type and light scan grain."),
        ("clean-scan-narrow-sans", NAMES[25], "REG2026C104", "narrow", "sans", 0.0,
         "Narrow mark sheet layout with sans-serif type."),
        ("clean-scan-wide-mono", NAMES[26], "REG2026C105", "wide", "mono", 2.0,
         "Wide mark sheet layout with monospace type and light scan grain."),
        ("clean-scan-compact-mixed", NAMES[27], "REG2026C106", "narrow", "mixed", 4.0,
         "Narrow mark sheet layout with mixed fonts and scan grain."),
        ("clean-scan-light-noise", NAMES[28], "REG2026C107", "default", "serif", 5.0,
         "Default mark sheet layout with serif type and scanner grain."),
    )
    for index, (slug, candidate, register, layout, font_style, grain, note) in enumerate(
        style_cases
    ):
        styled = _render_sheet(
            candidate,
            register,
            2026,
            board,
            _auth_subjects(),
            layout=layout,
            font_style=font_style,
        )
        if grain:
            styled = _clean_noise_image(styled, seed + 300 + index, grain)
        add(
            slug,
            styled,
            kind="marksheet_12",
            label="clean",
            clean_type="clean_scan",
            note=note,
        )

    clean_income = _render_certificate(
        "Income Certificate",
        certificate_number="INC/2026/0913",
        name=NAMES[29],
        father_name="Ramesh Kumar",
        address="18, Temple Street, Salem 636001",
        issue_date="20/04/2026",
        rows=[("Annual Income", "INR 2,40,000")],
    )
    add(
        "clean-scan-income-certificate",
        _clean_noise_image(clean_income, seed + 321, 2.0),
        kind="income_certificate",
        label="clean",
        clean_type="clean_scan",
        note="Clean income certificate with different layout fields and light scan grain.",
    )

    # --- Clean phone photos: tilt, uneven lighting, blur and JPEG -----------
    phone_styles = (
        (NAMES[0], "REG2026C301", "wide", "serif", 84, 0.6, 3.0),
        (NAMES[1], "REG2026C302", "narrow", "sans", 80, 0.8, 3.5),
        (NAMES[2], "REG2026C303", "wide", "mono", 86, 0.55, 2.5),
        (NAMES[3], "REG2026C304", "narrow", "mixed", 78, 0.9, 4.0),
        (NAMES[4], "REG2026C305", "wide", "sans", 82, 0.7, 3.0),
        (NAMES[5], "REG2026C306", "narrow", "serif", 88, 0.65, 2.5),
    )
    for index, (
        candidate,
        register,
        layout,
        font_style,
        quality,
        blur,
        noise_std,
    ) in enumerate(phone_styles):
        base = _render_sheet(
            candidate,
            register,
            2026,
            board,
            _auth_subjects(),
            layout=layout,
            font_style=font_style,
        )
        add(
            f"clean-phone-marksheet-{index + 1}",
            _phone_capture_bytes(
                base,
                seed + 500 + index,
                quality=quality,
                blur=blur,
                noise_std=noise_std,
            ),
            kind="marksheet_12",
            label="clean",
            clean_type="clean_phone",
            note=(
                f"Clean {layout} mark sheet phone photo ({font_style} type) "
                f"with slight tilt, uneven lighting, blur {blur} and JPEG q{quality}."
            ),
            jpeg=True,
        )

    phone_income = _render_certificate(
        "Income Certificate",
        certificate_number="INC/2026/0914",
        name=NAMES[6],
        father_name="Ganesan Pillai",
        address="22, River Road, Trichy 620001",
        issue_date="21/04/2026",
        rows=[("Annual Income", "INR 1,25,000")],
    )
    add(
        "clean-phone-income-certificate",
        _phone_capture_bytes(
            phone_income, seed + 520, quality=81, blur=0.75, noise_std=3.0
        ),
        kind="income_certificate",
        label="clean",
        clean_type="clean_phone",
        note="Clean income certificate phone photo with tilt, uneven light and blur.",
        jpeg=True,
    )
    phone_community = _render_certificate(
        "Community Certificate",
        certificate_number="COM/2026/0118",
        name=NAMES[7],
        father_name="Palanisamy",
        address="9, Lake View, Madurai 625001",
        issue_date="22/04/2026",
        rows=[("Community", "MBC"), ("Category", "Backward Class")],
    )
    add(
        "clean-phone-community-certificate",
        _phone_capture_bytes(
            phone_community, seed + 521, quality=83, blur=0.65, noise_std=2.8
        ),
        kind="community_certificate",
        label="clean",
        clean_type="clean_phone",
        note="Clean community certificate phone photo with tilt, uneven light and blur.",
        jpeg=True,
    )

    # --- More clean WhatsApp-style recompressed samples ---------------------
    recompressed_wide = _render_sheet(
        NAMES[8],
        "REG2026C401",
        2026,
        board,
        _auth_subjects(),
        layout="wide",
        font_style="mixed",
    )
    add(
        "clean-recompressed-marksheet-wide",
        _resave_screenshot_bytes(
            recompressed_wide, width=1000, first_quality=68, second_quality=50
        ),
        kind="marksheet_12",
        label="clean",
        clean_type="clean_recompressed",
        recompressed=True,
        note="Clean wide-layout mark sheet resized to 1000 px and JPEG-compressed twice.",
        jpeg=True,
    )
    add(
        "clean-recompressed-income-certificate",
        _resave_screenshot_bytes(
            clean_income, width=820, first_quality=65, second_quality=46
        ),
        kind="income_certificate",
        label="clean",
        clean_type="clean_recompressed",
        recompressed=True,
        note="Clean income certificate resized to 820 px and recompressed twice.",
        jpeg=True,
    )
    add(
        "clean-recompressed-community-certificate",
        _resave_screenshot_bytes(
            phone_community, width=900, first_quality=70, second_quality=52
        ),
        kind="community_certificate",
        label="clean",
        clean_type="clean_recompressed",
        recompressed=True,
        note="Clean community certificate resized to 900 px and recompressed twice.",
        jpeg=True,
    )
    first_graduate = _render_certificate(
        "First Graduate Certificate",
        certificate_number="FGC/2026/0088",
        name=NAMES[9],
        father_name="Krishnaswamy",
        address="5, College Road, Coimbatore 641001",
        issue_date="23/04/2026",
        rows=[("First Graduate", "YES"), ("Status", "First Graduate")],
    )
    add(
        "clean-recompressed-first-graduate",
        _resave_screenshot_bytes(
            first_graduate, width=780, first_quality=62, second_quality=45
        ),
        kind="first_graduate_certificate",
        label="clean",
        clean_type="clean_recompressed",
        recompressed=True,
        note="Clean first-graduate certificate resized to 780 px and recompressed twice.",
        jpeg=True,
    )

    # --- More clean slightly rotated scans ----------------------------------
    rotated_wide = _render_sheet(
        NAMES[10],
        "REG2026C501",
        2026,
        board,
        _auth_subjects(),
        layout="wide",
        font_style="serif",
    )
    add(
        "clean-rotated-marksheet-wide",
        _apply_variant(rotated_wide, "rotate", seed + 611)[0],
        kind="marksheet_12",
        label="clean",
        clean_type="clean_rotated",
        note="Clean wide serif mark sheet rotated by about one degree.",
    )
    rotated_narrow = _render_sheet(
        NAMES[11],
        "REG2026C502",
        2026,
        board,
        _auth_subjects(),
        layout="narrow",
        font_style="sans",
    )
    add(
        "clean-rotated-marksheet-narrow",
        _apply_variant(rotated_narrow, "rotate", seed + 613)[0],
        kind="marksheet_12",
        label="clean",
        clean_type="clean_rotated",
        note="Clean narrow sans mark sheet rotated by about one degree.",
    )
    add(
        "clean-rotated-income-certificate",
        _apply_variant(clean_income, "rotate", seed + 617)[0],
        kind="income_certificate",
        label="clean",
        clean_type="clean_rotated",
        note="Clean income certificate rotated by about one degree; no content edited.",
    )
    add(
        "clean-rotated-community-certificate",
        _apply_variant(phone_community, "rotate", seed + 619)[0],
        kind="community_certificate",
        label="clean",
        clean_type="clean_rotated",
        note="Clean community certificate rotated by about one degree; no content edited.",
    )

    ground_truth = {
        "dataset": dataset_name,
        "seed": seed,
        "counts": {
            "total": len(samples),
            "tampered": sum(1 for item in samples if item["label"] == "tampered"),
            "clean": sum(1 for item in samples if item["label"] == "clean"),
        },
        "samples": samples,
    }
    (folder / "ground_truth.json").write_text(
        json.dumps(ground_truth, indent=2), encoding="utf-8"
    )
    return samples


def generate_dataset(force: bool = True) -> dict[str, Any]:
    """Write the synthetic corpus and return its ground truth."""

    config = rules()["evaluation"]
    count = int(config["cases"])
    class11_count = int(config.get("class_11_cases", CLASS11_CASES))
    seed = int(config["seed"])
    if count + class11_count > len(NAMES):
        raise ValueError("Not enough fictional names for the requested case count")

    if force and SYNTHETIC_DIR.exists():
        shutil.rmtree(SYNTHETIC_DIR)
    sheets = SYNTHETIC_DIR / "sheets"
    sheets.mkdir(parents=True, exist_ok=True)

    cases: list[dict[str, Any]] = []
    for index in range(count):
        rng = random.Random(seed + index * 37)
        variant = VARIANTS[index % len(VARIANTS)]
        name = NAMES[index]
        register = f"REG2026C{index + 1:03d}"
        exam_year = 2026 if index % 7 else 2025
        board = (
            "State Board of Examinations"
            if index % 2 == 0
            else "Central Board of Secondary Education"
        )

        subject_names = list(BASE_SUBJECTS)
        if index % 3 == 0:
            subject_names.append(OPTIONAL_SUBJECTS[index % len(OPTIONAL_SUBJECTS)])
        rng.shuffle(subject_names)

        subjects = []
        for subject in subject_names:
            marks = rng.randint(58, 98)
            subjects.append(
                {
                    "subject": subject,
                    "marks": marks,
                    "max_marks": 100,
                    "grade": _grade(marks),
                }
            )

        entered, expected = _entered_marks(subjects, index % 5, rng)
        image = _render_sheet(name, register, exam_year, board, subjects)
        rendered, mime = _apply_variant(image, variant, seed + index)
        suffix = ".jpg" if mime == "image/jpeg" else ".png"
        filename = f"case-{index + 1:02d}-{variant}{suffix}"
        if mime == "image/jpeg":
            rendered.save(sheets / filename, format="JPEG", quality=62)
        else:
            rendered.save(sheets / filename, format="PNG", optimize=True)

        cases.append(
            {
                "id": f"case-{index + 1:02d}",
                "kind": "marksheet_12",
                "class_level": 12,
                "variant": variant,
                "sheet": f"sheets/{filename}",
                "mime": mime,
                "applicant_name": name,
                "register_number": register,
                "exam_year": exam_year,
                "board": board,
                "subjects": subjects,
                "entered": entered,
                "expected": expected,
            }
        )

    for offset in range(class11_count):
        index = count + offset
        rng = random.Random(seed + 1000 + offset * 53)
        variant = VARIANTS[(offset + 1) % len(VARIANTS)]
        name = NAMES[index]
        register = f"REG2025F{offset + 1:03d}"
        exam_year = 2025
        board = (
            "State Board of Examinations"
            if offset % 2 == 0
            else "Central Board of Secondary Education"
        )
        subject_names = list(BASE_SUBJECTS)
        if offset % 3 == 0:
            subject_names.append(OPTIONAL_SUBJECTS[offset % len(OPTIONAL_SUBJECTS)])
        rng.shuffle(subject_names)

        subjects = []
        for subject in subject_names:
            marks = rng.randint(58, 98)
            subjects.append(
                {
                    "subject": subject,
                    "marks": marks,
                    "max_marks": 100,
                    "grade": _grade(marks),
                }
            )

        entered, expected = _entered_marks(subjects, offset % 5, rng)
        image = _render_sheet(
            name,
            register,
            exam_year,
            board,
            subjects,
            class_level=11,
        )
        rendered, mime = _apply_variant(image, variant, seed + 700 + offset)
        suffix = ".jpg" if mime == "image/jpeg" else ".png"
        filename = f"case-{index + 1:02d}-class11-{variant}{suffix}"
        if mime == "image/jpeg":
            rendered.save(sheets / filename, format="JPEG", quality=62)
        else:
            rendered.save(sheets / filename, format="PNG", optimize=True)

        cases.append(
            {
                "id": f"case-{index + 1:02d}",
                "kind": "marksheet_11",
                "class_level": 11,
                "variant": variant,
                "sheet": f"sheets/{filename}",
                "mime": mime,
                "applicant_name": name,
                "register_number": register,
                "exam_year": exam_year,
                "board": board,
                "subjects": subjects,
                "entered": entered,
                "expected": expected,
            }
        )

    documents = _document_fixtures(SYNTHETIC_DIR, seed)
    photos = _photo_fixtures(SYNTHETIC_DIR)
    authenticity = _authenticity_fixtures(SYNTHETIC_DIR, seed, config["dataset"])
    dataset = {
        "dataset": config["dataset"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seed": seed,
        "cases": cases,
        "documents": documents,
        "photos": photos,
        "authenticity": authenticity,
        "authenticity_ground_truth": "authenticity/ground_truth.json",
        "counts": {
            "class_12": count,
            "class_11": class11_count,
            "mark_sheets": len(cases),
            "documents": len(documents),
            "photos": len(photos),
        },
    }
    (SYNTHETIC_DIR / "dataset.json").write_text(
        json.dumps(dataset, indent=2), encoding="utf-8"
    )
    return dataset


def load_dataset() -> dict[str, Any] | None:
    path = SYNTHETIC_DIR / "dataset.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def ensure_dataset() -> dict[str, Any]:
    dataset = load_dataset()
    if dataset is None:
        dataset = generate_dataset(force=True)
    return dataset
