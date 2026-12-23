from __future__ import annotations

import io
import json

import fitz
from PIL import Image, ImageDraw
from sqlalchemy import select

from app.core.security import encrypt_text
from app.models.access_log import DocumentAccessLog
from app.models.document import AadhaarRecord, ExtractedMark, OcrResult
from app.ocr.types import OcrPage, OcrUnavailable, Word
from app.services import preview as preview_service
from app.services.preview import (
    AadhaarMatch,
    find_aadhaar_candidates,
    mask_rectangles,
    scale_words,
    select_aadhaar_candidate,
)
from tests.conftest import TestingSession
from tests.payloads import application_payload

SENSITIVE_KEY_TOKENS = (
    "confidence",
    "checksum",
    "qr",
    "classification",
    "authenticity",
    "fraud",
    "engine",
    "meta",
)


def _word(
    text: str,
    *,
    confidence: float = 96.0,
    left: int = 0,
    top: int = 0,
    width: int = 40,
    height: int = 30,
) -> Word:
    return Word(
        text=text,
        confidence=confidence,
        left=left,
        top=top,
        width=width,
        height=height,
    )


def _png_bytes(
    size: tuple[int, int] = (600, 400),
    colour: tuple[int, int, int] = (242, 240, 234),
    *,
    stripes: bool = False,
) -> bytes:
    image = Image.new("RGB", size, colour)
    if stripes:
        draw = ImageDraw.Draw(image)
        for index in range(0, max(size), 41):
            draw.line([(index, 0), (index, size[1])], fill=(205, 198, 182), width=2)
        for index in range(0, max(size), 67):
            draw.line([(0, index), (size[0], index)], fill=(198, 190, 174), width=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    data = buffer.getvalue()
    if len(data) < 1024:
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", compress_level=0)
        data = buffer.getvalue()
    return data


def _create_application(client, headers) -> int:
    response = client.post(
        "/api/applications", json=application_payload(), headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _upload(
    client,
    headers,
    application_id: int,
    data: bytes,
    *,
    name: str = "doc.png",
    kind: str = "marksheet",
) -> int:
    response = client.post(
        f"/api/applications/{application_id}/documents",
        headers=headers,
        data={"kind": kind},
        files={"file": (name, data, "image/png")},
    )
    assert response.status_code == 201, response.text
    return response.json()["document"]["id"]


def _access_rows() -> list[DocumentAccessLog]:
    session = TestingSession()
    try:
        return list(
            session.scalars(
                select(DocumentAccessLog).order_by(DocumentAccessLog.id)
            )
        )
    finally:
        session.close()


def _all_keys(value) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            keys.add(str(key).lower())
            keys.update(_all_keys(item))
    elif isinstance(value, list):
        for item in value:
            keys.update(_all_keys(item))
    return keys


class _FakePreviewEngine:
    name = "fake"

    def __init__(self, words_factory, *, page_scale: tuple[int, int] = (1, 1), error=None):
        self.words_factory = words_factory
        self.page_scale = page_scale
        self.error = error
        self.calls = 0

    def extract(self, images):
        self.calls += 1
        if self.error is not None:
            raise self.error
        image = images[0]
        words = (
            self.words_factory(image)
            if callable(self.words_factory)
            else list(self.words_factory)
        )
        scale_x, scale_y = self.page_scale
        page = OcrPage(
            number=1,
            width=image.width * scale_x,
            height=image.height * scale_y,
            words=words,
            text="",
        )
        return [page]


# ---------------------------------------------------------------------------
# Pure preview helpers
# ---------------------------------------------------------------------------


def test_find_aadhaar_candidates_requires_confident_same_line_tokens():
    words = [
        _word("1234", left=100, top=300, width=80, height=40),
        _word("5678", left=190, top=301, width=80, height=40),
        _word("9012", left=280, top=300, width=80, height=40),
    ]
    candidates = find_aadhaar_candidates(
        words, min_confidence=55, max_gap_factor=1.5
    )
    assert len(candidates) == 1
    assert candidates[0].digits == "123456789012"
    assert [word.text for word in candidates[0].words] == ["1234", "5678", "9012"]

    # A single token already containing 12 digits is also a candidate.
    single = find_aadhaar_candidates(
        [_word("123456789012", left=50, top=50, width=220, height=40)],
        min_confidence=55,
        max_gap_factor=1.5,
    )
    assert [candidate.digits for candidate in single] == ["123456789012"]

    # Low confidence breaks the run.
    low = [
        _word("1234", left=100, top=300, width=80, height=40),
        _word("5678", confidence=40, left=190, top=300, width=80, height=40),
        _word("9012", left=280, top=300, width=80, height=40),
    ]
    assert (
        find_aadhaar_candidates(low, min_confidence=55, max_gap_factor=1.5)
        == []
    )

    # A gap wider than the configured factor breaks the run.
    split = [
        _word("1234", left=100, top=300, width=80, height=40),
        _word("5678", left=300, top=300, width=80, height=40),
        _word("9012", left=390, top=300, width=80, height=40),
    ]
    assert (
        find_aadhaar_candidates(split, min_confidence=55, max_gap_factor=1.5)
        == []
    )

    # Non-numeric text between tokens is not skipped.
    interrupted = [
        _word("1234", left=100, top=300, width=80, height=40),
        _word("VID", left=190, top=300, width=60, height=40),
        _word("5678", left=260, top=300, width=80, height=40),
        _word("9012", left=350, top=300, width=80, height=40),
    ]
    assert (
        find_aadhaar_candidates(
            interrupted, min_confidence=55, max_gap_factor=1.5
        )
        == []
    )


def test_select_aadhaar_candidate_rejects_ambiguity_and_last4_mismatch():
    candidate = AadhaarMatch(
        digits="123456789012",
        words=(
            _word("1234", left=100, top=300, width=80, height=40),
            _word("5678", left=190, top=300, width=80, height=40),
            _word("9012", left=280, top=300, width=80, height=40),
        ),
    )
    assert select_aadhaar_candidate([candidate]) == candidate
    assert select_aadhaar_candidate([candidate], "9012") == candidate
    assert select_aadhaar_candidate([candidate], "0000") is None
    assert select_aadhaar_candidate([]) is None
    assert select_aadhaar_candidate([candidate, candidate], "9012") is None


def test_mask_rectangles_cover_first_eight_digits_only():
    candidate = AadhaarMatch(
        digits="123456789012",
        words=(
            _word("1234", left=100, top=300, width=80, height=40),
            _word("5678", left=190, top=300, width=80, height=40),
            _word("9012", left=280, top=300, width=80, height=40),
        ),
    )
    rectangles = mask_rectangles(
        candidate, image_width=640, image_height=400, padding=4
    )
    assert len(rectangles) == 2
    for x1, y1, x2, y2 in rectangles:
        assert 0 <= x1 < x2 <= 640
        assert 0 <= y1 < y2 <= 400
        # Never cover the visible last four digits starting at x=280.
        assert x2 <= 280
    assert any(x1 <= 140 <= x2 and y1 <= 320 <= y2 for x1, y1, x2, y2 in rectangles)
    assert any(x1 <= 230 <= x2 and y1 <= 320 <= y2 for x1, y1, x2, y2 in rectangles)

    # A single 12-digit token masks the left 8/12 of its width.
    single = AadhaarMatch(
        digits="123456789012",
        words=(_word("123456789012", left=100, top=300, width=240, height=40),),
    )
    rects = mask_rectangles(
        single, image_width=640, image_height=400, padding=4
    )
    assert len(rects) == 1
    x1, y1, x2, y2 = rects[0]
    assert x1 == 96
    assert y1 == 296
    assert y2 == 344
    assert x2 == 260
    assert x2 <= 260  # last four digits begin at x=100 + 240 * (8/12)


def test_scale_words_maps_prepared_page_coordinates_to_preview():
    words = [_word("1234", left=10, top=20, width=30, height=40)]
    scaled = scale_words(
        words,
        source_width=100,
        source_height=100,
        target_width=200,
        target_height=50,
    )
    assert scaled[0].left == 20
    assert scaled[0].top == 10
    assert scaled[0].width == 60
    assert scaled[0].height == 20
    assert (
        scale_words(
            words,
            source_width=0,
            source_height=100,
            target_width=200,
            target_height=50,
        )
        == []
    )


# ---------------------------------------------------------------------------
# Preview service
# ---------------------------------------------------------------------------


def test_preview_downscales_and_reencodes_image_as_jpeg():
    original = _png_bytes((2400, 1200), stripes=True)
    result = preview_service.render_preview(original, "image/png", kind="marksheet")

    assert result.hidden is False
    assert result.media_type == "image/jpeg"
    assert result.content != original
    assert result.content.startswith(b"\xff\xd8\xff")
    assert not result.content.startswith(b"\x89PNG")
    with Image.open(io.BytesIO(result.content)) as preview:
        assert preview.format == "JPEG"
        assert max(preview.size) == 1280
        assert preview.size == (1280, 640)


def test_preview_renders_only_the_first_pdf_page():
    pdf = fitz.open()
    first = pdf.new_page(width=595, height=842)
    first.draw_rect(first.rect, color=None, fill=(0.85, 0.1, 0.1))
    first.insert_text((72, 120), "FIRST PAGE", fontsize=30)
    second = pdf.new_page(width=595, height=842)
    second.draw_rect(second.rect, color=None, fill=(0.1, 0.2, 0.85))
    second.insert_text((72, 120), "SECOND PAGE", fontsize=30)
    original = pdf.tobytes()
    pdf.close()

    result = preview_service.render_preview(
        original, "application/pdf", kind="marksheet_12"
    )

    assert result.hidden is False
    assert result.media_type == "image/jpeg"
    assert result.content != original
    assert not result.content.startswith(b"%PDF-")
    with Image.open(io.BytesIO(result.content)) as preview:
        assert preview.format == "JPEG"
        assert max(preview.size) <= 1280
        red, green, blue = preview.convert("RGB").getpixel(
            (preview.width // 2, preview.height // 2)
        )
        assert red > 150 and red > blue + 60


def test_preview_masks_aadhaar_digits_using_scaled_ocr_boxes(monkeypatch):
    original = _png_bytes((640, 400))
    preview_tokens = [
        ("1234", 260, 320),
        ("5678", 308, 320),
        ("9012", 356, 320),
    ]

    def words_factory(image):
        scale = 2  # prepared OCR page is twice the preview size
        return [
            _word(
                text,
                confidence=97,
                left=left * scale,
                top=top * scale,
                width=42 * scale,
                height=30 * scale,
            )
            for text, left, top in preview_tokens
        ]

    engine = _FakePreviewEngine(words_factory, page_scale=(2, 2))
    monkeypatch.setattr(preview_service, "get_engine", lambda: engine)

    result = preview_service.render_preview(
        original,
        "image/png",
        kind="aadhaar",
        expected_aadhaar_last4="9012",
    )

    assert engine.calls == 1
    assert result.hidden is False
    assert result.media_type == "image/jpeg"
    with Image.open(io.BytesIO(result.content)) as preview:
        rgb = preview.convert("RGB")
        for _, left, top in preview_tokens[:2]:
            masked = rgb.getpixel((left + 21, top + 15))
            assert max(masked) < 90
        visible = rgb.getpixel((preview_tokens[2][1] + 21, preview_tokens[2][2] + 15))
        assert min(visible) > 190


def test_preview_hides_aadhaar_when_ocr_is_unavailable(monkeypatch):
    original = _png_bytes((640, 400))
    engine = _FakePreviewEngine([], error=OcrUnavailable("missing"))
    monkeypatch.setattr(preview_service, "get_engine", lambda: engine)

    result = preview_service.render_preview(
        original, "image/png", kind="aadhaar", expected_aadhaar_last4="9012"
    )

    assert result.hidden is True
    assert result.media_type == "image/svg+xml"
    assert preview_service.PREVIEW_HIDDEN_TEXT.encode() in result.content
    assert result.content != original
    assert original[:8] not in result.content


def test_preview_hides_aadhaar_when_region_is_ambiguous_or_mismatched(monkeypatch):
    original = _png_bytes((640, 400))
    words = [
        _word("1234", left=100, top=320, width=42, height=30),
        _word("5678", left=148, top=320, width=42, height=30),
        _word("9012", left=196, top=320, width=42, height=30),
    ]
    engine = _FakePreviewEngine(words)
    monkeypatch.setattr(preview_service, "get_engine", lambda: engine)

    mismatch = preview_service.render_preview(
        original, "image/png", kind="aadhaar", expected_aadhaar_last4="0000"
    )
    assert mismatch.hidden is True
    assert mismatch.media_type == "image/svg+xml"

    # A second distinct 12-digit run makes the preview ambiguous.
    two_runs = words + [
        _word("1111", left=300, top=320, width=42, height=30),
        _word("2222", left=348, top=320, width=42, height=30),
        _word("3333", left=396, top=320, width=42, height=30),
    ]
    monkeypatch.setattr(
        preview_service, "get_engine", lambda: _FakePreviewEngine(two_runs)
    )
    ambiguous = preview_service.render_preview(
        original, "image/png", kind="aadhaar", expected_aadhaar_last4="9012"
    )
    assert ambiguous.hidden is True
    assert ambiguous.media_type == "image/svg+xml"


def test_preview_does_not_run_ocr_for_non_aadhaar(monkeypatch):
    original = _png_bytes((640, 400))

    def explode():
        raise AssertionError("OCR should not run for non-Aadhaar previews")

    monkeypatch.setattr(preview_service, "get_engine", explode)
    result = preview_service.render_preview(original, "image/png", kind="marksheet")
    assert result.hidden is False
    assert result.media_type == "image/jpeg"


# ---------------------------------------------------------------------------
# Endpoint access matrix and logging
# ---------------------------------------------------------------------------


def test_preview_access_matrix_headers_and_logging(
    client, student, other_student, admin, student_headers, other_headers, admin_headers
):
    application_id = _create_application(client, student_headers)
    original = _png_bytes((800, 500), stripes=True)
    document_id = _upload(
        client, student_headers, application_id, original, name="sheet.png"
    )

    own = client.get(
        f"/api/documents/{document_id}/preview", headers=student_headers
    )
    assert own.status_code == 200
    assert own.headers["content-type"].startswith("image/jpeg")
    assert own.headers["cache-control"] == "no-store"
    assert own.headers["content-disposition"] == "inline"
    assert "x-preview-hidden" not in own.headers
    assert own.content != original
    assert own.content.startswith(b"\xff\xd8\xff")
    assert not own.content.startswith(b"\x89PNG")

    admin_response = client.get(
        f"/api/documents/{document_id}/preview", headers=admin_headers
    )
    assert admin_response.status_code == 200

    other = client.get(
        f"/api/documents/{document_id}/preview", headers=other_headers
    )
    assert other.status_code == 403

    anonymous = client.get(f"/api/documents/{document_id}/preview")
    assert anonymous.status_code == 401
    assert anonymous.headers["www-authenticate"] == "Bearer"

    rows = _access_rows()
    assert [row.action for row in rows] == ["preview", "preview", "denied", "denied"]
    assert rows[0].user_id == student["id"]
    assert rows[0].user_role == "student"
    assert rows[1].user_id == admin["id"]
    assert rows[1].user_role == "admin"
    assert rows[2].user_id == other_student["id"]
    assert rows[2].user_role == "student"
    assert rows[2].action == "denied"
    assert rows[3].user_id is None
    assert rows[3].user_role == "anonymous"
    assert rows[3].action == "denied"
    for row in rows:
        assert row.document_id == document_id
        assert row.application_id == application_id
        assert row.filename == "sheet.png"


def test_aadhaar_preview_endpoint_masks_and_logs(
    client, student_headers, monkeypatch
):
    application_id = _create_application(client, student_headers)
    original = _png_bytes((640, 400))
    document_id = _upload(
        client, student_headers, application_id, original, name="aadhaar.png", kind="aadhaar"
    )
    preview_tokens = [
        ("1234", 260, 320),
        ("5678", 308, 320),
        ("9012", 356, 320),
    ]
    engine = _FakePreviewEngine(
        [
            _word(
                text,
                confidence=97,
                left=left,
                top=top,
                width=42,
                height=30,
            )
            for text, left, top in preview_tokens
        ]
    )
    monkeypatch.setattr(preview_service, "get_engine", lambda: engine)

    response = client.get(
        f"/api/documents/{document_id}/preview", headers=student_headers
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/jpeg")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"] == "inline"
    assert "x-preview-hidden" not in response.headers
    with Image.open(io.BytesIO(response.content)) as preview:
        rgb = preview.convert("RGB")
        assert max(rgb.getpixel((260 + 21, 320 + 15))) < 90
        assert min(rgb.getpixel((356 + 21, 320 + 15))) > 190
    rows = _access_rows()
    assert [(row.action, row.user_role) for row in rows] == [("preview", "student")]


def test_aadhaar_preview_endpoint_returns_hidden_svg_when_not_confident(
    client, student_headers, monkeypatch
):
    application_id = _create_application(client, student_headers)
    original = _png_bytes((640, 400))
    document_id = _upload(
        client, student_headers, application_id, original, name="aadhaar.png", kind="aadhaar"
    )
    session = TestingSession()
    try:
        session.add(
            AadhaarRecord(
                document_id=document_id,
                application_id=application_id,
                number_encrypted=encrypt_text("123456789012"),
                last4="0000",
                checksum_valid=True,
                qr_status="not_detected",
            )
        )
        session.commit()
    finally:
        session.close()

    engine = _FakePreviewEngine(
        [
            _word("1234", left=100, top=320, width=42, height=30),
            _word("5678", left=148, top=320, width=42, height=30),
            _word("9012", left=196, top=320, width=42, height=30),
        ]
    )
    monkeypatch.setattr(preview_service, "get_engine", lambda: engine)
    response = client.get(
        f"/api/documents/{document_id}/preview", headers=student_headers
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"] == "inline"
    assert response.headers["x-preview-hidden"] == "true"
    assert "Preview hidden for privacy." in response.text
    assert response.content != original
    assert not response.content.startswith(b"\xff\xd8\xff")
    assert _access_rows()[-1].action == "preview"


def _seed_marksheet_extraction(document_id: int, application_id: int) -> None:
    session = TestingSession()
    try:
        session.add(
            OcrResult(
                document_id=document_id,
                engine="tesseract",
                status="completed",
                raw_text="RAW SECRET 1234 5678 9012",
                fields={
                    "kind": "marksheet_12",
                    "classification": {"kind": "marksheet_12", "score": 9},
                    "name": "Test Student",
                    "register_number": "REG123",
                    "exam_year": 2026,
                    "attributes": {
                        "aadhaar_number": "1234 5678 9012",
                        "name": "Test Student",
                        "address": "1234 5678 9012 Main Street",
                        "certificate_number_confidence": 77.7,
                        "issue_date_confidence": 70.0,
                        "checksum_valid": True,
                        "qr_status": "match",
                        "qr_last4": "9012",
                        "classification": "internal",
                        "authenticity_score": 0.9,
                        "fraud_flag": False,
                        "engine": "tesseract",
                        "meta": {"internal": True},
                        "nested": {
                            "confidence": 88,
                            "safe": "value 1234 5678 9012",
                        },
                        "list_values": [{"confidence": 50, "keep": "yes"}],
                    },
                    "warnings": ["INTERNAL WARNING DO NOT SHOW"],
                },
                confidence={"name": 91.2, "register_number": 88.5},
                page_count=1,
            )
        )
        session.add(
            ExtractedMark(
                document_id=document_id,
                application_id=application_id,
                subject_raw="Mathematics",
                subject_norm="Mathematics",
                marks_obtained=90,
                max_marks=100,
                grade="A",
                confidence=87.5,
                page=1,
                bbox={"x": 1, "y": 2},
            )
        )
        session.commit()
    finally:
        session.close()


def test_extracted_is_role_aware_and_redacts_internal_fields(
    client,
    student,
    other_student,
    admin,
    student_headers,
    other_headers,
    admin_headers,
):
    application_id = _create_application(client, student_headers)
    document_id = _upload(
        client, student_headers, application_id, _png_bytes(), name="marks.png"
    )
    _seed_marksheet_extraction(document_id, application_id)

    student_view = client.get(
        f"/api/documents/{document_id}/extracted", headers=student_headers
    )
    assert student_view.status_code == 200
    body = student_view.json()
    for key in ("engine", "ocr_status", "confidence", "warnings"):
        assert key not in body
    assert body["document_id"] == document_id
    assert body["kind"] == "marksheet_12"
    assert body["masked_aadhaar"] is None
    values = body["values"]
    assert values["name"] == "Test Student"
    assert values["register_number"] == "REG123"
    assert values["exam_year"] == 2026
    assert "1234 5678 9012" not in student_view.text
    assert "XXXX XXXX 9012" in values["address"]
    assert "INTERNAL WARNING" not in student_view.text
    assert "RAW SECRET" not in student_view.text
    keys = _all_keys(body)
    for token in SENSITIVE_KEY_TOKENS:
        assert not any(token in key for key in keys), (token, keys)
    assert len(body["marks"]) == 1
    mark = body["marks"][0]
    assert mark["subject"] == "Mathematics"
    assert mark["marks_obtained"] == 90
    assert mark["max_marks"] == 100
    assert "confidence" not in mark
    assert "bbox" not in mark

    admin_view = client.get(
        f"/api/documents/{document_id}/extracted", headers=admin_headers
    )
    assert admin_view.status_code == 200
    admin_body = admin_view.json()
    assert admin_body["engine"] == "tesseract"
    assert admin_body["ocr_status"] == "completed"
    assert admin_body["confidence"]["name"] == 91.2
    assert admin_body["warnings"] == ["INTERNAL WARNING DO NOT SHOW"]
    assert admin_body["marks"][0]["confidence"] == 87.5
    assert admin_body["marks"][0]["bbox"] == {"x": 1, "y": 2}
    assert "1234 5678 9012" not in admin_view.text
    values_keys = _all_keys(admin_body["values"])
    for token in ("confidence", "checksum", "qr", "classification", "authenticity", "fraud", "engine", "meta"):
        assert not any(token in key for key in values_keys)

    other = client.get(
        f"/api/documents/{document_id}/extracted", headers=other_headers
    )
    assert other.status_code == 403
    anonymous = client.get(f"/api/documents/{document_id}/extracted")
    assert anonymous.status_code == 401

    rows = _access_rows()
    assert [row.action for row in rows] == ["view", "view", "denied", "denied"]
    assert rows[0].user_id == student["id"]
    assert rows[1].user_id == admin["id"]
    assert rows[2].user_id == other_student["id"]
    assert rows[2].action == "denied"
    assert rows[3].user_role == "anonymous"
    assert rows[3].action == "denied"
    for row in rows:
        assert row.document_id == document_id
        assert row.application_id == application_id


def test_extracted_masks_aadhaar_number_for_student(client, student_headers):
    application_id = _create_application(client, student_headers)
    document_id = _upload(
        client,
        student_headers,
        application_id,
        _png_bytes(),
        name="aadhaar.png",
        kind="aadhaar",
    )
    number = "123456789012"
    session = TestingSession()
    try:
        session.add(
            AadhaarRecord(
                document_id=document_id,
                application_id=application_id,
                number_encrypted=encrypt_text(number),
                last4="9012",
                checksum_valid=True,
                qr_status="match",
                qr_last4="9012",
            )
        )
        session.add(
            OcrResult(
                document_id=document_id,
                engine="tesseract",
                status="completed",
                raw_text=f"raw {number}",
                fields={
                    "kind": "aadhaar",
                    "name": "Test Student",
                    "attributes": {
                        "aadhaar_number": f"{number[:4]} {number[4:8]} {number[8:]}",
                        "name": "Test Student",
                        "father_name": f"Aadhaar {number}",
                        "qr_status": "match",
                        "checksum_valid": True,
                        "birth_detail": "2008-04-18",
                    },
                    "warnings": ["internal"],
                },
                confidence={"name": 90.0},
                page_count=1,
            )
        )
        session.commit()
    finally:
        session.close()

    response = client.get(
        f"/api/documents/{document_id}/extracted", headers=student_headers
    )
    assert response.status_code == 200
    body = response.json()
    assert body["masked_aadhaar"] == "XXXX XXXX 9012"
    assert body["values"]["aadhaar_number"] == "XXXX XXXX 9012"
    assert "XXXX XXXX 9012" in body["values"]["father_name"]
    assert number not in response.text
    assert "1234 5678 9012" not in response.text
    assert "qr_status" not in body["values"]
    assert "checksum_valid" not in body["values"]
    assert "confidence" not in json.dumps(body)


def test_file_endpoint_is_admin_only_and_logs_view_and_download(
    client,
    student,
    other_student,
    admin,
    student_headers,
    other_headers,
    admin_headers,
):
    application_id = _create_application(client, student_headers)
    original = _png_bytes((360, 480))
    document_id = _upload(
        client, student_headers, application_id, original, name="sheet.png"
    )

    own = client.get(f"/api/documents/{document_id}/file", headers=student_headers)
    assert own.status_code == 403
    assert own.json()["detail"] == "Admin access required."

    other = client.get(f"/api/documents/{document_id}/file", headers=other_headers)
    assert other.status_code == 403

    anonymous = client.get(f"/api/documents/{document_id}/file?download=1")
    assert anonymous.status_code == 401

    viewed = client.get(f"/api/documents/{document_id}/file", headers=admin_headers)
    assert viewed.status_code == 200
    assert viewed.content == original
    assert viewed.headers["cache-control"] == "private, no-store"
    assert viewed.headers["content-disposition"].startswith("inline;")

    downloaded = client.get(
        f"/api/documents/{document_id}/file?download=1", headers=admin_headers
    )
    assert downloaded.status_code == 200
    assert downloaded.content == original
    assert downloaded.headers["cache-control"] == "private, no-store"
    assert downloaded.headers["content-disposition"].startswith("attachment;")

    rows = _access_rows()
    assert [row.action for row in rows] == [
        "denied",
        "denied",
        "denied",
        "view",
        "download",
    ]
    assert rows[0].user_id == student["id"]
    assert rows[0].user_role == "student"
    assert rows[1].user_id == other_student["id"]
    assert rows[2].user_id is None
    assert rows[2].user_role == "anonymous"
    assert rows[3].user_id == admin["id"]
    assert rows[3].user_role == "admin"
    assert rows[4].user_id == admin["id"]
    assert rows[4].user_role == "admin"
    for row in rows:
        assert row.document_id == document_id
        assert row.application_id == application_id
        assert row.filename == "sheet.png"
