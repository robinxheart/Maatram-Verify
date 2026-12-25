from __future__ import annotations

import io
import json
import re

import fitz
import pytest
from PIL import Image, ImageDraw
from sqlalchemy import select

from app.core.config import rules
from app.core.security import reuse_value_hmac
from app.models.document import (
    AadhaarRecord,
    DocumentAuthenticity,
    DocumentReuseHash,
)
from app.ocr.types import Field
from app.services import authenticity as authenticity_service
from app.services import storage
from app.services import validation as validation_service
from app.services.authenticity import score_indicators
from app.validators.pan import pan_holder_type, pan_valid, validate_pan
from tests.conftest import TestingSession
from tests.payloads import application_payload
from tests.test_documents_phase2 import (
    fake_aadhaar,
    fake_mark_sheet,
    make_png,
    passing_photo,
    synthetic_aadhaar,
)

INDICATORS = (
    "metadata",
    "ela",
    "noise_inconsistency",
    "copy_move",
    "text_consistency",
    "photo_manipulation",
)


def _indicator(
    name: str,
    *,
    triggered: bool = False,
    strength: float = 0.0,
    reliable: bool = True,
) -> dict:
    return {
        "name": name,
        "triggered": triggered,
        "strength": strength,
        "reliable": reliable,
        "explanation": "Synthetic test indicator.",
        "evidence": {},
    }


def _mark_sheet(register_number: str = "REG2026A014"):
    extraction = fake_mark_sheet()
    extraction.register_number = Field(
        value=register_number, confidence=94.0, page=1
    )
    return extraction


def _new_application(client, headers, payload: dict | None = None) -> tuple[int, str]:
    response = client.post(
        "/api/applications", json=payload or application_payload(), headers=headers
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return body["id"], body["reference"]


def _upload(
    client, headers, application_id: int, kind: str, filename: str, data: bytes
) -> int:
    response = client.post(
        f"/api/applications/{application_id}/documents",
        headers=headers,
        data={"kind": kind},
        files={"file": (filename, data, "image/png")},
    )
    assert response.status_code == 201, response.text
    return response.json()["document"]["id"]


def _patch_ocr(monkeypatch, *, marksheet, supporting=None) -> None:
    supporting = supporting or {}

    def dispatch(data, mime_type, kind=None):
        if kind in (
            None,
            "auto",
            "marksheet",
            "marksheet_10",
            "marksheet_11",
            "marksheet_12",
        ):
            return marksheet(data) if callable(marksheet) else marksheet
        value = supporting[kind]
        return value(data) if callable(value) else value

    monkeypatch.setattr(validation_service, "extract_document", dispatch)
    monkeypatch.setattr(
        validation_service,
        "analyze_photo",
        lambda data, mime_type=None: passing_photo(),
    )


def _validate(client, headers, application_id: int) -> None:
    response = client.post(
        f"/api/applications/{application_id}/validate", headers=headers
    )
    assert response.status_code == 202, response.text


def _detail(client, headers, application_id: int) -> dict:
    response = client.get(
        f"/api/applications/{application_id}", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _pdf_text(client, headers, application_id: int) -> str:
    response = client.get(
        f"/api/applications/{application_id}/report.pdf", headers=headers
    )
    assert response.status_code == 200, response.text
    document = fitz.open(stream=response.content, filetype="pdf")
    try:
        return "\n".join(page.get_text() for page in document)
    finally:
        document.close()


def test_scoring_bands_follow_config_and_ignore_unreliable_indicators():
    config = rules()["authenticity"]
    weights = {name: float(config[name]["weight"]) for name in INDICATORS}
    max_score = float(config["scoring"]["max_score"])
    low_below = float(config["scoring"]["low_below"])
    high_at_least = float(config["scoring"]["high_at_least"])

    def indicators(triggered, *, unreliable=()):
        return [
            _indicator(
                name,
                triggered=name in triggered,
                strength=1.0 if name in triggered else 0.0,
                reliable=name not in unreliable,
            )
            for name in INDICATORS
        ]

    low = score_indicators(indicators({"metadata"}))
    assert low["score"] == round(weights["metadata"] * max_score)
    assert low["score"] < low_below
    assert low["band"] == "low"
    assert low["config_version"] == config["config_version"]

    medium = score_indicators(
        indicators({"metadata", "ela", "noise_inconsistency"})
    )
    medium_signal = (
        weights["metadata"] + weights["ela"] + weights["noise_inconsistency"]
    )
    assert medium["score"] == round(medium_signal * max_score)
    assert low_below <= medium["score"] < high_at_least
    assert medium["band"] == "medium"

    high = score_indicators(
        indicators({"metadata", "ela", "noise_inconsistency", "copy_move"})
    )
    assert high["score"] == int(round(high_at_least))
    assert high["score"] >= high_at_least
    assert high["band"] == "high"

    ignored = score_indicators(
        indicators(
            {"metadata", "ela", "noise_inconsistency", "copy_move"},
            unreliable={"metadata"},
        )
    )
    reliable_weight = sum(
        weight for name, weight in weights.items() if name != "metadata"
    )
    expected_signal = (
        weights["ela"] + weights["noise_inconsistency"] + weights["copy_move"]
    ) / reliable_weight
    assert ignored["score"] == round(expected_signal * max_score)
    assert ignored["band"] == "medium"
    assert ignored["reliable_weight"] == pytest.approx(reliable_weight)
    assert ignored["indicators"]["metadata"]["ignored"] is True
    assert ignored["indicators"]["metadata"]["contribution"] == 0.0
    assert ignored["indicators"]["ela"]["ignored"] is False

    all_unreliable = score_indicators(
        indicators(
            set(INDICATORS),
            unreliable=set(INDICATORS),
        )
    )
    assert all_unreliable["score"] == 0
    assert all_unreliable["band"] == "low"
    assert all_unreliable["reliable_weight"] == 0.0
    assert all(
        entry["ignored"] for entry in all_unreliable["indicators"].values()
    )


@pytest.mark.parametrize(
    "value, holder",
    [
        ("ABCPE1234F", "P"),
        ("ABCAD1234F", "A"),
        ("  ABCHD1234F  ", "H"),
    ],
)
def test_pan_accepts_configured_holder_types(value: str, holder: str) -> None:
    result = validate_pan(value)
    assert result == {"valid": True, "holder_type": holder, "reason": None}
    assert pan_valid(value) is True
    assert pan_holder_type(value) == holder


def test_pan_accepts_every_configured_holder_type() -> None:
    for code in rules()["pan"]["holder_types"]:
        value = f"ABC{code}E1234F"
        assert pan_valid(value), value


@pytest.mark.parametrize(
    "value, reason",
    [
        ("ABCDE1234F", "holder_type"),  # D is not a configured holder type
        ("ABCZE1234F", "holder_type"),
        ("ABCE1234F", "format"),  # only four leading letters
        ("ABCPE12345", "format"),  # does not end with a letter
        ("abcpe1234f", "format"),  # lowercase is not the prescribed format
        ("ABCPE1234", "format"),
        ("", "format"),
    ],
)
def test_pan_rejects_invalid_format_or_holder_type(
    value: str, reason: str
) -> None:
    result = validate_pan(value)
    assert result["valid"] is False
    assert result["reason"] == reason
    assert pan_valid(value) is False


def test_pan_holder_types_come_from_config() -> None:
    assert pan_valid("ABCDE1234F", {"holder_types": ["D"]}) is True
    assert pan_valid("ABCPE1234F", {"holder_types": ["D"]}) is False


def _near_png_pair() -> tuple[bytes, bytes]:
    original = Image.open(
        io.BytesIO(make_png((640, 480), pattern="blocks"))
    ).convert("RGB")
    adjusted = original.copy()
    draw = ImageDraw.Draw(adjusted)
    draw.rectangle([0, 0, 3, 3], fill=(255, 255, 255))
    buffer = io.BytesIO()
    adjusted.save(buffer, format="PNG")
    near = buffer.getvalue()

    first = io.BytesIO()
    original.save(first, format="PNG")
    base = first.getvalue()
    assert base != near
    limit = int(rules()["validation"]["duplicate_phash_distance"])
    left = storage.phash_bytes(base, "png")[0]
    right = storage.phash_bytes(near, "png")[0]
    assert left and right
    assert 0 <= storage.hamming_hex(left, right) <= limit
    return base, near


def test_cross_application_duplicate_reuse_persistence_and_privacy(
    client, student_headers, other_headers, admin_headers, monkeypatch
):
    number = synthetic_aadhaar()
    sheet_bytes = make_png((1240, 1754), pattern="sheet")
    photo_one = make_png((360, 480), colour=(220, 205, 190), pattern="portrait")
    photo_two = make_png((360, 480), colour=(170, 190, 210), pattern="blocks")
    aadhaar_one = make_png((640, 480), pattern="diagonal")
    aadhaar_two = make_png((640, 480), pattern="sheet")
    register = "REG2026B099"
    payload = application_payload()
    payload["class_12"]["register_number"] = register

    _patch_ocr(
        monkeypatch,
        marksheet=_mark_sheet(register),
        supporting={"aadhaar": fake_aadhaar(number)},
    )

    first_id, first_reference = _new_application(
        client, student_headers, payload=payload
    )
    _upload(
        client, student_headers, first_id, "marksheet", "sheet.png", sheet_bytes
    )
    _upload(client, student_headers, first_id, "photo", "photo.png", photo_one)
    _upload(
        client,
        student_headers,
        first_id,
        "aadhaar",
        "aadhaar.png",
        aadhaar_one,
    )
    _validate(client, student_headers, first_id)

    second_id, _ = _new_application(
        client, other_headers, payload=payload
    )
    second_marksheet_id = _upload(
        client, other_headers, second_id, "marksheet", "sheet.png", sheet_bytes
    )
    _upload(client, other_headers, second_id, "photo", "photo.png", photo_two)
    second_aadhaar_id = _upload(
        client,
        other_headers,
        second_id,
        "aadhaar",
        "aadhaar.png",
        aadhaar_two,
    )
    _validate(client, other_headers, second_id)

    admin = _detail(client, admin_headers, second_id)
    admin_run = admin["latest_run"]
    assert admin_run["status"] == "completed"
    assert admin_run["overall"] in {"pass", "review"}
    assert all(
        item["severity"] != "critical" for item in admin_run["findings"]
    )

    duplicate = next(
        item
        for item in admin_run["findings"]
        if item["field"] == "Duplicate across applications"
        and (item["meta"] or {}).get("document_id") == second_marksheet_id
    )
    assert duplicate["meta"]["match_type"] == "exact"
    assert duplicate["meta"]["admin_only"] is True
    assert duplicate["meta"]["other_application_id"] == first_id
    assert duplicate["meta"]["other_application_reference"] == first_reference
    assert first_reference in duplicate["detail"]

    register_reuse = next(
        item
        for item in admin_run["findings"]
        if item["field"] == "Register number reused across applications"
        and (item["meta"] or {}).get("document_id") == second_marksheet_id
    )
    assert register_reuse["meta"]["reuse_kind"] == "register_number"
    assert register_reuse["meta"]["admin_only"] is True
    assert register_reuse["meta"]["other_application_id"] == first_id

    aadhaar_reuse = next(
        item
        for item in admin_run["findings"]
        if item["field"] == "Aadhaar number reused across applications"
        and (item["meta"] or {}).get("document_id") == second_aadhaar_id
    )
    assert aadhaar_reuse["meta"]["reuse_kind"] == "aadhaar"
    assert aadhaar_reuse["meta"]["admin_only"] is True
    assert aadhaar_reuse["meta"]["other_application_id"] == first_id
    assert number not in json.dumps(aadhaar_reuse)

    auth_summary = admin_run["summary"]["authenticity"]
    assert auth_summary["status"] == "completed"
    assert auth_summary["config_version"] == rules()["authenticity"][
        "config_version"
    ]
    assert any(
        record["match_type"] == "exact"
        and record["document_id"] == second_marksheet_id
        and record["other_application_id"] == first_id
        for record in auth_summary["duplicates"]
    )
    assert any(
        record["reuse_kind"] == "register_number"
        and record["document_id"] == second_marksheet_id
        and record["other_application_id"] == first_id
        for record in auth_summary["reuse"]
    )
    assert any(
        record["reuse_kind"] == "aadhaar"
        and record["document_id"] == second_aadhaar_id
        and record["other_application_id"] == first_id
        for record in auth_summary["reuse"]
    )

    student = _detail(client, other_headers, second_id)
    student_run = student["latest_run"]
    assert student_run["overall"] == admin_run["overall"]
    assert "authenticity" not in student_run["summary"]
    assert all(
        "across applications" not in item["field"]
        for item in student_run["findings"]
    )
    assert all("meta" not in item for item in student_run["findings"])
    assert first_reference not in json.dumps(student)
    assert number not in json.dumps(student)

    admin_text = json.dumps(admin)
    assert number not in admin_text

    student_pdf = _pdf_text(client, other_headers, second_id)
    assert "across applications" not in student_pdf
    assert first_reference not in student_pdf
    admin_pdf = _pdf_text(client, admin_headers, second_id)
    assert "across applications" in admin_pdf
    assert first_reference in admin_pdf

    session = TestingSession()
    try:
        reuse_rows = session.scalars(select(DocumentReuseHash)).all()
        kinds = {row.kind for row in reuse_rows}
        assert kinds == {"aadhaar", "register_number"}
        assert len(reuse_rows) == 4
        for row in reuse_rows:
            assert re.fullmatch(r"[0-9a-f]{64}", row.value_hmac)
            assert number not in row.value_hmac
            assert register not in row.value_hmac
            assert number not in json.dumps(
                {
                    "document_id": row.document_id,
                    "application_id": row.application_id,
                    "kind": row.kind,
                    "value_hmac": row.value_hmac,
                }
            )
        aadhaar_hashes = {
            row.value_hmac for row in reuse_rows if row.kind == "aadhaar"
        }
        assert aadhaar_hashes == {reuse_value_hmac(number, domain="aadhaar")}
        register_hashes = {
            row.value_hmac
            for row in reuse_rows
            if row.kind == "register_number"
        }
        assert register_hashes == {reuse_value_hmac(register, domain="register_number")}

        authenticity_rows = session.scalars(select(DocumentAuthenticity)).all()
        assert len(authenticity_rows) == 6
        for row in authenticity_rows:
            assert 0 <= row.score <= 100
            assert row.band in {"low", "medium", "high"}
            assert row.config_version == rules()["authenticity"][
                "config_version"
            ]
            assert number not in json.dumps(row.indicators, default=str)

        aadhaar_records = session.scalars(select(AadhaarRecord)).all()
        assert aadhaar_records
        assert all(
            number not in (record.number_encrypted or "")
            for record in aadhaar_records
        )
    finally:
        session.close()


def test_near_duplicate_across_applications_is_reported_admin_only(
    client, student_headers, other_headers, admin_headers, monkeypatch
):
    base_bytes, near_bytes = _near_png_pair()
    first_sheet = _mark_sheet("REG2026C001")
    second_sheet = _mark_sheet("REG2026C002")
    first_payload = application_payload()
    first_payload["class_12"]["register_number"] = "REG2026C001"
    second_payload = application_payload()
    second_payload["class_12"]["register_number"] = "REG2026C002"

    def marksheet(data):
        return first_sheet if data == base_bytes else second_sheet

    _patch_ocr(monkeypatch, marksheet=marksheet)
    base_photo = make_png((360, 480), pattern="portrait")

    first_id, first_reference = _new_application(
        client, student_headers, payload=first_payload
    )
    _upload(
        client, student_headers, first_id, "marksheet", "base.png", base_bytes
    )
    _upload(
        client, student_headers, first_id, "photo", "photo.png", base_photo
    )
    _validate(client, student_headers, first_id)

    second_id, _ = _new_application(
        client, other_headers, payload=second_payload
    )
    second_marksheet_id = _upload(
        client, other_headers, second_id, "marksheet", "near.png", near_bytes
    )
    _upload(
        client,
        other_headers,
        second_id,
        "photo",
        "photo.png",
        make_png((360, 480), pattern="blocks"),
    )
    _validate(client, other_headers, second_id)

    limit = int(rules()["validation"]["duplicate_phash_distance"])
    admin = _detail(client, admin_headers, second_id)
    duplicate = next(
        item
        for item in admin["latest_run"]["findings"]
        if item["field"] == "Duplicate across applications"
        and (item["meta"] or {}).get("document_id") == second_marksheet_id
    )
    assert duplicate["meta"]["match_type"] == "near"
    assert 0 <= duplicate["meta"]["phash_distance"] <= limit
    assert duplicate["meta"]["other_application_id"] == first_id
    assert duplicate["meta"]["other_application_reference"] == first_reference
    assert duplicate["meta"]["admin_only"] is True
    assert duplicate["result"] == "pending"
    assert duplicate["severity"] == "info"

    records = admin["latest_run"]["summary"]["authenticity"]["duplicates"]
    assert any(
        record["match_type"] == "near"
        and record["document_id"] == second_marksheet_id
        and record["other_application_id"] == first_id
        for record in records
    )

    student = _detail(client, other_headers, second_id)
    assert all(
        item["field"] != "Duplicate across applications"
        for item in student["latest_run"]["findings"]
    )
    assert "authenticity" not in student["latest_run"]["summary"]


def test_analysis_error_marks_run_partial_without_crashing(
    client, student_headers, admin_headers, monkeypatch
):
    number = synthetic_aadhaar()
    _patch_ocr(
        monkeypatch,
        marksheet=_mark_sheet(),
        supporting={"aadhaar": fake_aadhaar(number)},
    )
    original = authenticity_service.analyze_document
    calls = {"count": 0}

    def flaky_analysis(data, mime_type="", extraction=None):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("synthetic failure with sensitive content")
        return original(data, mime_type, extraction)

    monkeypatch.setattr(
        authenticity_service, "analyze_document", flaky_analysis
    )

    application_id, _ = _new_application(client, student_headers)
    _upload(
        client,
        student_headers,
        application_id,
        "marksheet",
        "sheet.png",
        make_png((1240, 1754), pattern="sheet"),
    )
    _upload(
        client,
        student_headers,
        application_id,
        "photo",
        "photo.png",
        make_png((360, 480), pattern="portrait"),
    )
    _upload(
        client,
        student_headers,
        application_id,
        "aadhaar",
        "aadhaar.png",
        make_png((640, 480), pattern="diagonal"),
    )
    _validate(client, student_headers, application_id)

    admin = _detail(client, admin_headers, application_id)
    run = admin["latest_run"]
    assert run["status"] == "completed"
    assert run["overall"] == "pass"
    summary = run["summary"]["authenticity"]
    assert summary["status"] == "partial"
    statuses = [item["status"] for item in summary["documents"]]
    assert statuses.count("analysis unavailable") == 1
    assert statuses.count("completed") == 2
    unavailable = [
        item
        for item in run["findings"]
        if item["category"] == "authenticity"
    ]
    assert len(unavailable) == 1
    assert unavailable[0]["result"] == "pending"
    assert unavailable[0]["severity"] == "info"
    assert unavailable[0]["meta"]["admin_only"] is True
    assert unavailable[0]["meta"]["status"] == "analysis unavailable"
    assert "analysis unavailable" in unavailable[0]["detail"].lower()
    assert "synthetic failure" not in json.dumps(admin)

    student = _detail(client, student_headers, application_id)
    assert student["latest_run"]["overall"] == "pass"
    assert "authenticity" not in student["latest_run"]["summary"]
    assert all(
        item["category"] != "authenticity"
        for item in student["latest_run"]["findings"]
    )

    session = TestingSession()
    try:
        rows = session.scalars(select(DocumentAuthenticity)).all()
        assert len(rows) == 2
        assert all(row.band in {"low", "medium", "high"} for row in rows)
    finally:
        session.close()


def test_analysis_service_failure_is_fail_safe(
    client, student_headers, admin_headers, monkeypatch
):
    _patch_ocr(monkeypatch, marksheet=_mark_sheet())

    def broken_analysis(*args, **kwargs):
        raise RuntimeError("synthetic analysis failure")

    monkeypatch.setattr(
        authenticity_service, "analyze_application", broken_analysis
    )

    application_id, _ = _new_application(client, student_headers)
    _upload(
        client,
        student_headers,
        application_id,
        "marksheet",
        "sheet.png",
        make_png((1240, 1754), pattern="sheet"),
    )
    _upload(
        client,
        student_headers,
        application_id,
        "photo",
        "photo.png",
        make_png((360, 480), pattern="portrait"),
    )
    _validate(client, student_headers, application_id)

    admin = _detail(client, admin_headers, application_id)
    run = admin["latest_run"]
    assert run["status"] == "completed"
    assert run["overall"] == "pass"
    summary = run["summary"]["authenticity"]
    assert summary["status"] == "analysis unavailable"
    assert summary["config_version"] == rules()["authenticity"][
        "config_version"
    ]
    finding = next(
        item
        for item in run["findings"]
        if item["category"] == "authenticity"
    )
    assert finding["result"] == "pending"
    assert finding["meta"]["admin_only"] is True
    assert finding["meta"]["status"] == "analysis unavailable"
    assert "analysis unavailable" in finding["detail"].lower()
    assert "synthetic analysis failure" not in json.dumps(admin)

    student = _detail(client, student_headers, application_id)
    assert student["latest_run"]["overall"] == "pass"
    assert "authenticity" not in student["latest_run"]["summary"]
    assert all(
        item["category"] != "authenticity"
        for item in student["latest_run"]["findings"]
    )
