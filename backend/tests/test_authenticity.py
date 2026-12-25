from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.core.config import rules
from app.ocr.types import Extraction, OcrPage, Word
from app.validators.authenticity import (
    RESULT_KEYS,
    analyze_copy_move,
    analyze_ela,
    analyze_metadata,
    analyze_noise_inconsistency,
    analyze_photo_manipulation,
    analyze_text_consistency,
)


def _noise_image(
    width: int,
    height: int,
    std: float,
    seed: int,
    *,
    mean: int = 128,
) -> Image.Image:
    rng = np.random.default_rng(seed)
    channel = np.clip(
        mean + rng.normal(0, std, (height, width)), 0, 255
    ).astype(np.uint8)
    array = np.stack([channel] * 3, axis=-1)
    return Image.fromarray(array, "RGB")


def _bytes(image: Image.Image, format: str = "PNG", **kwargs) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=format, **kwargs)
    return buffer.getvalue()


def _jpeg(image: Image.Image, quality: int = 85, **kwargs) -> bytes:
    return _bytes(image, "JPEG", quality=quality, **kwargs)


def _decode(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as opened:
        return opened.convert("RGB")


def _assert_shape(result: dict, name: str) -> None:
    assert list(result) == list(RESULT_KEYS)
    assert result["name"] == name
    assert isinstance(result["triggered"], bool)
    assert isinstance(result["reliable"], bool)
    assert 0.0 <= result["strength"] <= 1.0
    assert isinstance(result["explanation"], str) and result["explanation"]
    assert isinstance(result["evidence"], dict)
    if not result["reliable"] or not result["triggered"]:
        assert result["strength"] == 0.0


def _clean_metadata_exif(
    *,
    software: str | None = None,
    created: str | None = None,
    modified: str | None = None,
    camera: bool = True,
) -> Image.Exif:
    exif = Image.Exif()
    if camera:
        exif[271] = "SyntheticCam"  # Make
        exif[272] = "Synthetic Model"  # Model
    if software:
        exif[305] = software
    if created:
        exif[36867] = created
    if modified:
        exif[306] = modified
    return exif


def test_authenticity_weights_come_from_rules() -> None:
    config = rules()["authenticity"]
    weights = [
        config[name]["weight"]
        for name in (
            "metadata",
            "ela",
            "noise_inconsistency",
            "copy_move",
            "text_consistency",
            "photo_manipulation",
        )
    ]
    assert all(0.0 < weight <= 1.0 for weight in weights)
    assert abs(sum(weights) - 1.0) < 1e-6


def test_metadata_flags_editing_software_and_date_mismatch() -> None:
    image = _noise_image(240, 240, 10, 1)
    exif = _clean_metadata_exif(
        software="Adobe Photoshop 25.0 (Synthetic)",
        created="2026:01:01 10:00:00",
        modified="2026:01:03 10:00:00",
    )
    result = analyze_metadata(_jpeg(image, quality=85, exif=exif))
    _assert_shape(result, "metadata")
    assert result["triggered"] is True
    assert result["reliable"] is True
    assert result["strength"] > 0.0
    evidence = result["evidence"]
    assert evidence["metadata_present"] is True
    assert evidence["software_matches"] == ["Photoshop"]
    assert evidence["date_mismatch"] is True
    assert evidence["date_gap_hours"] > 24.0


def test_metadata_missing_on_recompressed_image_is_not_suspicious() -> None:
    image = _noise_image(240, 240, 10, 2)
    for data in (_jpeg(image, quality=85), _bytes(image, "PNG")):
        result = analyze_metadata(data)
        _assert_shape(result, "metadata")
        assert result["triggered"] is False
        assert result["reliable"] is False
        assert result["strength"] == 0.0
        assert result["evidence"]["metadata_present"] is False
        assert "stripped metadata" in result["explanation"]


def test_metadata_clean_recompressed_exif_does_not_trigger() -> None:
    image = _noise_image(240, 240, 10, 3)
    exif = _clean_metadata_exif(
        created="2026:02:01 09:00:00",
        modified="2026:02:01 09:00:00",
    )
    data = _jpeg(image, quality=85, exif=exif)
    result = analyze_metadata(data)
    _assert_shape(result, "metadata")
    assert result["triggered"] is False
    assert result["reliable"] is True
    assert result["strength"] == 0.0
    assert result["evidence"]["software_matches"] == []
    assert result["evidence"]["date_mismatch"] is False


def test_metadata_reads_pdf_metadata() -> None:
    import fitz

    pdf = fitz.open()
    try:
        page = pdf.new_page()
        page.insert_text((72, 72), "Synthetic marksheet")
        pdf.set_metadata(
            {
                "creator": "GIMP 2.10 (Synthetic)",
                "producer": "GIMP",
                "creationDate": "D:20260101100000",
                "modDate": "D:20260104100000",
            }
        )
        data = pdf.tobytes()
    finally:
        pdf.close()

    result = analyze_metadata(data)
    _assert_shape(result, "metadata")
    assert result["triggered"] is True
    assert result["reliable"] is True
    assert result["evidence"]["metadata_present"] is True
    assert "GIMP" in result["evidence"]["software_matches"]
    assert result["evidence"]["date_mismatch"] is True


def test_ela_flags_pasted_low_quality_patch() -> None:
    base = _noise_image(400, 400, 10, 2)
    source = _noise_image(400, 400, 10, 7)
    compressed = _decode(_jpeg(source, quality=10))
    patch = compressed.crop((30, 30, 140, 140))
    tampered = base.copy()
    tampered.paste(patch, (30, 30))
    result = analyze_ela(_bytes(tampered, "PNG"))
    _assert_shape(result, "ela")
    assert result["triggered"] is True
    assert result["reliable"] is True
    assert result["strength"] > 0.0
    assert result["evidence"]["outlier_blocks"] >= 2
    assert result["evidence"]["outlier_fraction"] <= 0.5


def test_ela_clean_and_recompressed_do_not_trigger() -> None:
    clean = _noise_image(400, 400, 10, 2)
    for data in (_bytes(clean, "PNG"), _jpeg(clean, quality=85)):
        result = analyze_ela(data)
        _assert_shape(result, "ela")
        assert result["triggered"] is False
        assert result["reliable"] is True
        assert result["strength"] == 0.0

    heavy = analyze_ela(_jpeg(clean, quality=20))
    _assert_shape(heavy, "ela")
    assert heavy["triggered"] is False
    assert heavy["reliable"] is False
    assert heavy["strength"] == 0.0


def test_noise_inconsistency_flags_pasted_patch() -> None:
    base = _noise_image(400, 400, 10, 3)
    patch = _noise_image(72, 72, 45, 4)
    tampered = base.copy()
    tampered.paste(patch, (20, 20))
    result = analyze_noise_inconsistency(_bytes(tampered, "PNG"))
    _assert_shape(result, "noise_inconsistency")
    assert result["triggered"] is True
    assert result["reliable"] is True
    assert result["strength"] > 0.0
    assert result["evidence"]["outlier_tiles"]
    assert result["evidence"]["outlier_fraction"] <= 0.5


def test_noise_inconsistency_clean_and_recompressed_do_not_trigger() -> None:
    clean = _noise_image(400, 400, 10, 3)
    for data in (_bytes(clean, "PNG"), _jpeg(clean, quality=85)):
        result = analyze_noise_inconsistency(data)
        _assert_shape(result, "noise_inconsistency")
        assert result["triggered"] is False
        assert result["reliable"] is True
        assert result["strength"] == 0.0


def test_copy_move_flags_duplicated_region() -> None:
    base = _noise_image(480, 360, 35, 5)
    patch = base.crop((30, 30, 170, 150))
    tampered = base.copy()
    tampered.paste(patch, (260, 160))
    result = analyze_copy_move(_bytes(tampered, "PNG"))
    _assert_shape(result, "copy_move")
    assert result["triggered"] is True
    assert result["reliable"] is True
    assert result["strength"] > 0.0
    cluster = result["evidence"]["best_cluster"]
    assert cluster["matches"] >= 10
    assert cluster["region_valid"] is True


def test_copy_move_clean_and_recompressed_do_not_trigger() -> None:
    clean = _noise_image(480, 360, 35, 5)
    for data in (_bytes(clean, "PNG"), _jpeg(clean, quality=85)):
        result = analyze_copy_move(data)
        _assert_shape(result, "copy_move")
        assert result["triggered"] is False
        assert result["reliable"] is True
        assert result["strength"] == 0.0


_SUBJECTS = [
    "Physics",
    "Chemistry",
    "Mathematics",
    "Biology",
    "English",
    "History",
]
_MARKS = ["92", "87", "90", "78", "85", "91"]


def _table_sample(
    *,
    big_row: int | None = None,
    jitter: bool = False,
    shift_mark_row: int | None = None,
) -> tuple[Image.Image, list[Word]]:
    normal_font = ImageFont.load_default(size=24)
    big_font = ImageFont.load_default(size=40)
    canvas = Image.new("RGB", (800, 520), "white")
    draw = ImageDraw.Draw(canvas)
    words: list[Word] = []
    for row, (subject, mark) in enumerate(zip(_SUBJECTS, _MARKS)):
        y = 40 + row * 60
        cells = [
            (60, subject, normal_font, False),
            (420, mark, big_font if row == big_row else normal_font, True),
        ]
        for x, text, font, is_mark in cells:
            bbox = draw.textbbox((x, y), text, font=font)
            draw.text((x, y), text, font=font, fill="black")
            left, top, right, bottom = bbox
            width = right - left
            height = bottom - top
            if jitter:
                left += 1 if len(words) % 2 else -1
                top += 1 if len(words) % 3 else 0
            if is_mark and shift_mark_row == row:
                left -= 12
                top += 14
            words.append(
                Word(
                    text=text,
                    confidence=95.0,
                    left=left,
                    top=top,
                    width=width,
                    height=height,
                    line=row,
                )
            )
    return canvas, words


def test_text_consistency_flags_changed_font_size_in_column() -> None:
    canvas, words = _table_sample(big_row=2)
    assert canvas.getbbox() is not None
    result = analyze_text_consistency(words)
    _assert_shape(result, "text_consistency")
    assert result["triggered"] is True
    assert result["reliable"] is True
    assert result["strength"] > 0.0
    kinds = {item["kind"] for item in result["evidence"]["anomalies"]}
    assert "height" in kinds

    extraction = Extraction(
        pages=[OcrPage(number=1, width=800, height=520, words=words, text="")]
    )
    wrapped = analyze_text_consistency(extraction)
    _assert_shape(wrapped, "text_consistency")
    assert wrapped["triggered"] is True


def test_text_consistency_flags_shifted_mark_geometry() -> None:
    _, words = _table_sample(shift_mark_row=3)
    result = analyze_text_consistency(words)
    _assert_shape(result, "text_consistency")
    assert result["triggered"] is True
    assert result["reliable"] is True
    kinds = {item["kind"] for item in result["evidence"]["anomalies"]}
    assert "baseline" in kinds
    assert "column_skew" in kinds


def test_text_consistency_clean_and_recompressed_do_not_trigger() -> None:
    canvas, clean_words = _table_sample()
    clean = analyze_text_consistency(clean_words)
    _assert_shape(clean, "text_consistency")
    assert clean["triggered"] is False
    assert clean["reliable"] is True

    recompressed = _jpeg(canvas, quality=85)
    assert recompressed.startswith(b"\xff\xd8")
    _, jittered_words = _table_sample(jitter=True)
    jittered = analyze_text_consistency(jittered_words)
    _assert_shape(jittered, "text_consistency")
    assert jittered["triggered"] is False
    assert jittered["reliable"] is True


def test_text_consistency_without_enough_boxes_is_unreliable() -> None:
    words = [Word(text="90", confidence=95.0, left=10, top=10, width=24, height=16)]
    result = analyze_text_consistency(words)
    _assert_shape(result, "text_consistency")
    assert result["triggered"] is False
    assert result["reliable"] is False
    assert result["strength"] == 0.0


def _photo_samples() -> tuple[Image.Image, Image.Image, tuple[int, int, int, int]]:
    clean = _noise_image(400, 400, 9, 6)
    smooth = Image.new("RGB", (150, 150))
    draw = ImageDraw.Draw(smooth)
    for y in range(150):
        value = 110 + (y * 40) // 150
        draw.line([(0, y), (150, y)], fill=(value, value, value))
    tampered = clean.copy()
    tampered.paste(smooth, (120, 120))
    return clean, tampered, (120, 120, 150, 150)


def test_photo_manipulation_flags_pasted_face_region() -> None:
    _, tampered, face_box = _photo_samples()
    result = analyze_photo_manipulation(
        _bytes(tampered, "PNG"),
        face_detector=lambda image, config: [face_box],
    )
    _assert_shape(result, "photo_manipulation")
    assert result["triggered"] is True
    assert result["reliable"] is True
    assert result["strength"] > 0.0
    assert result["evidence"]["ela_ratio"] > 1.0
    assert result["evidence"]["sharpness_ratio"] > 1.0
    assert result["evidence"]["manipulation_score"] > 0.0


def test_photo_manipulation_clean_and_recompressed_do_not_trigger() -> None:
    clean, _, face_box = _photo_samples()
    for data in (_bytes(clean, "PNG"), _jpeg(clean, quality=85)):
        result = analyze_photo_manipulation(data, face_box=face_box)
        _assert_shape(result, "photo_manipulation")
        assert result["triggered"] is False
        assert result["reliable"] is True
        assert result["strength"] == 0.0

    heavy = analyze_photo_manipulation(
        _jpeg(clean, quality=20), face_box=face_box
    )
    _assert_shape(heavy, "photo_manipulation")
    assert heavy["triggered"] is False
    assert heavy["reliable"] is False
    assert heavy["strength"] == 0.0


def test_photo_manipulation_missing_face_is_unreliable() -> None:
    clean, _, _ = _photo_samples()
    result = analyze_photo_manipulation(
        _bytes(clean, "PNG"),
        face_detector=lambda image, config: [],
    )
    _assert_shape(result, "photo_manipulation")
    assert result["triggered"] is False
    assert result["reliable"] is False
    assert result["strength"] == 0.0

