from __future__ import annotations

import base64
import io
import json
import zlib
from datetime import datetime, timedelta, timezone

import cv2
import fitz
import numpy as np
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID
from PIL import Image
from sqlalchemy import select

from app.core.config import get_settings, rules
from app.models.document import Document, DocumentQrResult, OcrResult
from app.models.review import AuditLog
from app.ocr.document_fields import extract_aadhaar
from app.ocr.types import OcrPage
from app.services import validation as validation_service
from app.services import official_verification
from app.services.qr_verification import analyze_qr
from app.validators.aadhaar import (
    QR_SIGNATURE_STATUS_TEXTS,
    QR_STATUS_MATCH,
    QR_STATUS_MISMATCH,
    QR_STATUS_NO_QR,
    SIGNATURE_STATUS_NOT_VERIFIABLE,
    SIGNATURE_STATUS_VALID,
    decode_qr,
    decode_qr_result,
    mask_number,
    redact_text,
)
from app.validators.qr import is_allowed_qr_status, parse_qr_payloads
from tests.conftest import TestingSession
from tests.payloads import application_payload
from tests.test_documents_phase2 import (
    fake_mark_sheet,
    finding,
    make_png,
    passing_photo,
    synthetic_aadhaar,
    upload,
)

ALLOWED_STATUSES = {
    QR_STATUS_MATCH,
    QR_STATUS_MISMATCH,
    QR_STATUS_NO_QR,
    SIGNATURE_STATUS_NOT_VERIFIABLE,
    SIGNATURE_STATUS_VALID,
}
ADDRESS = "12, Gandhi Street, Chennai, Tamil Nadu, 600028"


@pytest.fixture(autouse=True)
def _clear_settings_cache(monkeypatch):
    monkeypatch.delenv("QR_SIGNATURE_CERT_PATH", raising=False)
    monkeypatch.delenv("AADHAAR_QR_CERT_PATH", raising=False)
    monkeypatch.delenv("OFFICIAL_VERIFICATION_PROVIDER", raising=False)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def _all_keys(value) -> list[str]:
    if isinstance(value, dict):
        keys: list[str] = []
        for key, item in value.items():
            keys.append(str(key))
            keys.extend(_all_keys(item))
        return keys
    if isinstance(value, list):
        keys = []
        for item in value:
            keys.extend(_all_keys(item))
        return keys
    return []


def _page(text: str = "") -> OcrPage:
    return OcrPage(number=1, width=1240, height=1754, words=[], text=text)


def _xml_payload(
    number: str,
    *,
    name: str = "Test Student",
    dob: str = "18/04/2008",
    gender: str = "M",
    house: str = "12",
    street: str = "Gandhi Street",
    vtc: str = "Chennai",
    dist: str = "Chennai",
    state: str = "Tamil Nadu",
    pc: str = "600028",
) -> str:
    return (
        f'<PrintLetterBarcodeData uid="{number}" name="{name}" '
        f'gender="{gender}" dob="{dob}" house="{house}" street="{street}" '
        f'vtc="{vtc}" dist="{dist}" state="{state}" pc="{pc}"/>'
    )


def _document_fields(number: str) -> dict:
    return {
        "aadhaar_last4": number[-4:],
        "name": "Test Student",
        "date_of_birth": "2008-04-18",
        "year_of_birth": 2008,
        "gender": "Male",
        "address": ADDRESS,
    }


def _qr_image(payload: str) -> Image.Image:
    encoder = cv2.QRCodeEncoder_create()
    matrix = encoder.encode(payload)
    assert matrix is not None and matrix.size > 0
    scale = 8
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


def _qr_png(payload: str) -> bytes:
    buffer = io.BytesIO()
    _qr_image(payload).save(buffer, format="PNG")
    return buffer.getvalue()


def _unreadable_qr_image(payload: str) -> Image.Image:
    encoder = cv2.QRCodeEncoder_create()
    matrix = encoder.encode(payload)
    scale = 8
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
    # Keep the finder patterns intact but scramble the data area.
    height, width = bordered.shape
    y0, y1 = int(height * 0.28), int(height * 0.72)
    x0, x1 = int(width * 0.28), int(width * 0.72)
    rng = np.random.default_rng(20261223)
    bordered[y0:y1, x0:x1] = (
        rng.integers(0, 2, size=(y1 - y0, x1 - x0), dtype=np.uint8) * 255
    )
    return Image.fromarray(cv2.cvtColor(bordered, cv2.COLOR_GRAY2RGB))


def _make_cert(tmp_path, name: str = "qr-cert.pem") -> tuple[str, object, bytes]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic QR Test Certificate")]
    )
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    pem = certificate.public_bytes(serialization.Encoding.PEM)
    path = tmp_path / name
    path.write_bytes(pem)
    return str(path), key, pem


def _signed_json_payload(
    number: str,
    key,
    *,
    tamper: bool = False,
) -> str:
    signed = _xml_payload(number)
    signature = key.sign(signed.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    if tamper:
        signed = signed.replace("Test Student", "Other Student")
    return json.dumps(
        {
            "signed_data": signed,
            "signature": base64.b64encode(signature).decode("ascii"),
            "uid": number,
            "name": "Test Student",
            "dob": "18/04/2008",
            "gender": "M",
        }
    )


def _aadhaar_extraction(
    number: str,
    *,
    qr_payload: str | None = None,
    qr_detected: bool = True,
    address: str = ADDRESS,
):
    text = (
        "GOVERNMENT OF INDIA\nAADHAAR\nName: Test Student\n"
        "Date of Birth: 18/04/2008\nGender: Male\n"
        f"Address: {address}\n"
        f"{number[:4]} {number[4:8]} {number[8:]}"
    )
    page = _page(redact_text(text))
    payloads = [qr_payload] if qr_payload is not None else []
    extraction = extract_aadhaar([page], text, payloads, qr_detected=qr_detected)
    extraction.raw_text = redact_text(extraction.raw_text)
    extraction.engine = "tesseract"
    extraction.warnings = [redact_text(item) for item in extraction.warnings]
    return extraction


# ---------------------------------------------------------------------------
# Decoding and parsing
# ---------------------------------------------------------------------------


def test_decode_qr_result_handles_match_no_qr_and_unreadable():
    number = synthetic_aadhaar()
    payload = _xml_payload(number)
    image = _qr_image(payload)

    result = decode_qr_result([image])
    assert result["detected"] is True
    assert result["payloads"] == [payload]
    assert decode_qr([image]) == [payload]

    blank = Image.new("RGB", (360, 300), "white")
    missing = decode_qr_result([blank])
    assert missing == {"payloads": [], "detected": False}

    unreadable = decode_qr_result([_unreadable_qr_image(payload)])
    assert unreadable["detected"] is True
    assert unreadable["payloads"] == []


def test_parse_qr_payload_formats_keep_only_last_four_digits():
    number = synthetic_aadhaar()
    xml = _xml_payload(number)
    query = (
        f"uid={number}&name=Test%20Student&dob=18/04/2008"
        "&gender=M"
    )
    json_payload = json.dumps(
        {
            "uid": number,
            "name": "Test Student",
            "date_of_birth": "18/04/2008",
            "gender": "M",
        }
    )
    compressed = zlib.compress(xml.encode("utf-8"))
    numeric_payload = str(int.from_bytes(compressed, "big"))

    for payload in (xml, query, json_payload, numeric_payload):
        parsed = parse_qr_payloads([payload])
        fields = parsed["fields"]
        assert fields["aadhaar_last4"] == number[-4:]
        assert fields["name"] == "Test Student"
        assert number not in json.dumps(fields)


# ---------------------------------------------------------------------------
# Per-field comparison and allowed status texts
# ---------------------------------------------------------------------------


def test_synthetic_qr_match_and_mismatch_record_each_field():
    number = synthetic_aadhaar()
    fields = _document_fields(number)

    matched = analyze_qr([_xml_payload(number)], fields, detected=True)
    assert matched["status"] == "match"
    assert matched["status_text"] == QR_STATUS_MATCH
    assert matched["detected"] is True
    assert set(matched["fields"]) == {
        "aadhaar_last4",
        "name",
        "date_of_birth",
        "gender",
        "address",
    }
    assert all(item["match"] is True for item in matched["fields"].values())
    assert matched["signature_status_text"] == SIGNATURE_STATUS_NOT_VERIFIABLE
    assert matched["signature_verified"] is False
    assert matched["official_confirmed"] is False
    assert matched["official_status"] == "not_configured"
    assert number not in json.dumps(matched)

    other = synthetic_aadhaar("11234567890")
    mismatched = analyze_qr(
        [_xml_payload(other, name="Different Student")], fields, detected=True
    )
    assert mismatched["status"] == "mismatch"
    assert mismatched["status_text"] == QR_STATUS_MISMATCH
    assert mismatched["fields"]["aadhaar_last4"]["match"] is False
    assert mismatched["fields"]["aadhaar_last4"]["qr"] == other[-4:]
    assert mismatched["fields"]["aadhaar_last4"]["document"] == number[-4:]
    assert mismatched["fields"]["name"]["match"] is False
    assert mismatched["fields"]["date_of_birth"]["match"] is True
    assert number not in json.dumps(mismatched)
    assert other not in json.dumps(mismatched)


def test_qr_missing_and_unreadable_use_allowed_status_text():
    number = synthetic_aadhaar()
    fields = _document_fields(number)

    missing = analyze_qr([], fields, detected=False)
    assert missing["status"] == "not_detected"
    assert missing["status_text"] == QR_STATUS_NO_QR
    assert missing["detected"] is False
    assert missing["fields"] == {}

    unreadable = analyze_qr([], fields, detected=True)
    assert unreadable["status"] == "unreadable"
    assert unreadable["status_text"] == QR_STATUS_NO_QR
    assert unreadable["detected"] is True

    garbage = analyze_qr(["not a usable qr payload"], fields, detected=True)
    assert garbage["status"] == "unreadable"
    assert garbage["status_text"] == QR_STATUS_NO_QR
    assert garbage["detected"] is True

    assert is_allowed_qr_status(QR_STATUS_MATCH)
    assert is_allowed_qr_status(QR_STATUS_MISMATCH)
    assert is_allowed_qr_status(QR_STATUS_NO_QR)
    assert is_allowed_qr_status(SIGNATURE_STATUS_NOT_VERIFIABLE)
    assert is_allowed_qr_status(SIGNATURE_STATUS_VALID)
    assert not is_allowed_qr_status("Some other status")
    assert all(
        result["status_text"] in ALLOWED_STATUSES
        and result["signature_status_text"] in ALLOWED_STATUSES
        for result in (missing, unreadable, garbage)
    )
    assert all(text in QR_SIGNATURE_STATUS_TEXTS for text in ALLOWED_STATUSES)


def test_extract_aadhaar_retains_sanitized_qr_result_and_no_raw_payload():
    number = synthetic_aadhaar()
    payload = _xml_payload(number)
    extraction = _aadhaar_extraction(number, qr_payload=payload)

    assert extraction.attributes["qr_status"] == "match"
    assert extraction.attributes["qr_last4"] == number[-4:]
    assert extraction.attributes["aadhaar_number"] == mask_number(number)
    assert extraction.warnings == []
    assert extraction.qr_payloads == []
    assert extraction.qr_result["status_text"] == QR_STATUS_MATCH
    assert extraction.qr_result["signature_status_text"] == SIGNATURE_STATUS_NOT_VERIFIABLE
    assert number not in json.dumps(extraction.attributes)
    assert number not in json.dumps(extraction.qr_result)

    unreadable = extract_aadhaar(
        [_page("synthetic aadhaar")], "synthetic aadhaar", [], qr_detected=True
    )
    assert unreadable.attributes["qr_status"] == "unreadable"
    assert unreadable.qr_result["status_text"] == QR_STATUS_NO_QR
    assert "No QR code found" in " ".join(unreadable.warnings)


# ---------------------------------------------------------------------------
# Offline signature adapter and disabled official verification
# ---------------------------------------------------------------------------


def test_signature_is_not_verifiable_when_certificate_is_not_configured(tmp_path):
    number = synthetic_aadhaar()
    fields = _document_fields(number)
    _, key, _ = _make_cert(tmp_path)
    payload = _signed_json_payload(number, key)

    result = analyze_qr([payload], fields, detected=True)
    assert result["signature_status_text"] == SIGNATURE_STATUS_NOT_VERIFIABLE
    assert result["signature_verified"] is False
    assert result["status_text"] == QR_STATUS_MATCH

    missing = str(tmp_path / "absent-cert.pem")
    import os

    os.environ["QR_SIGNATURE_CERT_PATH"] = missing
    get_settings.cache_clear()
    try:
        absent = analyze_qr([payload], fields, detected=True)
    finally:
        os.environ.pop("QR_SIGNATURE_CERT_PATH", None)
        get_settings.cache_clear()
    assert absent["signature_status_text"] == SIGNATURE_STATUS_NOT_VERIFIABLE
    assert absent["signature_verified"] is False


def test_signature_valid_only_with_configured_certificate(tmp_path, monkeypatch):
    number = synthetic_aadhaar()
    fields = _document_fields(number)
    cert_path, key, _ = _make_cert(tmp_path)
    payload = _signed_json_payload(number, key)
    tampered = _signed_json_payload(number, key, tamper=True)

    monkeypatch.setenv("QR_SIGNATURE_CERT_PATH", cert_path)
    get_settings.cache_clear()
    valid = analyze_qr([payload], fields, detected=True)
    assert valid["signature_status_text"] == SIGNATURE_STATUS_VALID
    assert valid["signature_verified"] is True
    assert valid["status_text"] == QR_STATUS_MATCH

    invalid = analyze_qr([tampered], fields, detected=True)
    assert invalid["signature_status_text"] == SIGNATURE_STATUS_NOT_VERIFIABLE
    assert invalid["signature_verified"] is False

    # A different certificate must not validate the signature.
    other_path, _other_key, _ = _make_cert(tmp_path, "other-cert.pem")
    monkeypatch.setenv("QR_SIGNATURE_CERT_PATH", other_path)
    get_settings.cache_clear()
    wrong = analyze_qr([payload], fields, detected=True)
    assert wrong["signature_status_text"] == SIGNATURE_STATUS_NOT_VERIFIABLE
    assert wrong["signature_verified"] is False

    # The documented legacy alias is accepted as well.
    monkeypatch.delenv("QR_SIGNATURE_CERT_PATH", raising=False)
    monkeypatch.setenv("AADHAAR_QR_CERT_PATH", cert_path)
    get_settings.cache_clear()
    alias = analyze_qr([payload], fields, detected=True)
    assert alias["signature_status_text"] == SIGNATURE_STATUS_VALID
    assert alias["signature_verified"] is True


def test_numeric_secure_qr_signature_verification(tmp_path, monkeypatch):
    number = synthetic_aadhaar()
    fields = _document_fields(number)
    cert_path, key, _ = _make_cert(tmp_path)
    compressed = zlib.compress(_xml_payload(number).encode("utf-8"))
    signature = key.sign(compressed, padding.PKCS1v15(), hashes.SHA256())
    numeric_payload = str(int.from_bytes(compressed + signature, "big"))

    monkeypatch.setenv("QR_SIGNATURE_CERT_PATH", cert_path)
    get_settings.cache_clear()
    result = analyze_qr([numeric_payload], fields, detected=True)
    assert result["status_text"] == QR_STATUS_MATCH
    assert result["signature_status_text"] == SIGNATURE_STATUS_VALID
    assert result["signature_verified"] is True


def test_signature_adapter_never_logs_payloads(tmp_path, caplog):
    number = synthetic_aadhaar()
    cert_path, key, _ = _make_cert(tmp_path)
    payload = _signed_json_payload(number, key)
    caplog.set_level("DEBUG")
    import os

    os.environ["QR_SIGNATURE_CERT_PATH"] = cert_path
    get_settings.cache_clear()
    try:
        result = analyze_qr([payload], _document_fields(number), detected=True)
    finally:
        os.environ.pop("QR_SIGNATURE_CERT_PATH", None)
        get_settings.cache_clear()
    assert result["signature_verified"] is True
    assert number not in caplog.text
    assert payload not in caplog.text


def test_official_verification_is_disabled_by_default(monkeypatch):
    assert official_verification.configured_provider() == "none"
    adapter = official_verification.get_official_adapter()
    assert isinstance(adapter, official_verification.DisabledOfficialVerificationAdapter)
    assert adapter.is_configured() is False
    assert adapter.verify(document_fields={}, qr_fields={})["confirmed"] is False

    status = official_verification.official_verification_status(
        document_fields={"aadhaar_last4": "8906"},
        qr_fields={"aadhaar_last4": "8906"},
    )
    assert status == {
        "provider": "none",
        "status": "not_configured",
        "confirmed": False,
    }

    monkeypatch.setenv("OFFICIAL_VERIFICATION_PROVIDER", "unknown-provider")
    get_settings.cache_clear()
    unknown = analyze_qr(
        [_xml_payload(synthetic_aadhaar())],
        _document_fields(synthetic_aadhaar()),
        detected=True,
    )
    assert unknown["official_status"] == "not_configured"
    assert unknown["official_confirmed"] is False

    seen: list[dict] = []

    class NeverConfirmsAdapter(official_verification.OfficialVerificationAdapter):
        name = "synthetic-test"

        def is_configured(self) -> bool:
            return True

        def verify(self, *, document_fields, qr_fields):
            seen.append(document_fields)
            return {"confirmed": False}

    official_verification.register_official_adapter(
        "synthetic-test", NeverConfirmsAdapter
    )
    try:
        monkeypatch.setenv("OFFICIAL_VERIFICATION_PROVIDER", "synthetic-test")
        get_settings.cache_clear()
        number = synthetic_aadhaar()
        result = analyze_qr(
            [_xml_payload(number)],
            {"aadhaar_last4": number[-4:], "aadhaar_number": number, "name": "Test Student"},
            detected=True,
        )
        assert result["official_confirmed"] is False
        assert result["official_status"] == "not_confirmed"
        assert seen and number not in json.dumps(seen)
    finally:
        official_verification._ADAPTER_FACTORIES.pop("synthetic-test", None)


# ---------------------------------------------------------------------------
# Admin-only storage and response filtering
# ---------------------------------------------------------------------------


def _patch_validation_ocr(monkeypatch, aadhaar_extraction):
    def dispatch(data, mime_type, kind=None):
        if kind in (
            None,
            "auto",
            "marksheet",
            "marksheet_10",
            "marksheet_11",
            "marksheet_12",
        ):
            return fake_mark_sheet()
        if kind == "aadhaar":
            return aadhaar_extraction
        raise AssertionError(f"unexpected OCR kind {kind}")

    monkeypatch.setattr(validation_service, "extract_document", dispatch)
    monkeypatch.setattr(
        validation_service,
        "analyze_photo",
        lambda data, mime_type=None: passing_photo(),
    )


def _run_validation(
    client,
    student_headers,
    admin_headers,
    monkeypatch,
    aadhaar_extraction,
    application_address: str = ADDRESS,
) -> tuple[int, dict, dict, int]:
    response = client.post(
        "/api/applications",
        json=application_payload(address=application_address),
        headers=student_headers,
    )
    assert response.status_code == 201, response.text
    application_id = response.json()["id"]
    assert (
        upload(
            client,
            student_headers,
            application_id,
            "marksheet",
            "sheet.png",
            make_png((1240, 1754), pattern="sheet"),
        ).status_code
        == 201
    )
    aadhaar_response = upload(
        client,
        student_headers,
        application_id,
        "aadhaar",
        "aadhaar.png",
        make_png((640, 480), pattern="diagonal"),
    )
    assert aadhaar_response.status_code == 201, aadhaar_response.text
    aadhaar_document_id = aadhaar_response.json()["document"]["id"]
    assert (
        upload(
            client,
            student_headers,
            application_id,
            "photo",
            "portrait.png",
            make_png((360, 480), pattern="portrait"),
        ).status_code
        == 201
    )
    _patch_validation_ocr(monkeypatch, aadhaar_extraction)
    validation_response = client.post(
        f"/api/applications/{application_id}/validate", headers=student_headers
    )
    assert validation_response.status_code == 202, validation_response.text
    student_detail = client.get(
        f"/api/applications/{application_id}", headers=student_headers
    )
    admin_detail = client.get(
        f"/api/applications/{application_id}", headers=admin_headers
    )
    assert student_detail.status_code == 200, student_detail.text
    assert admin_detail.status_code == 200, admin_detail.text
    return (
        application_id,
        student_detail.json(),
        admin_detail.json(),
        aadhaar_document_id,
    )


def test_qr_result_is_stored_admin_only_and_never_leaks(
    client, student_headers, admin_headers, monkeypatch
):
    number = synthetic_aadhaar()
    payload = _xml_payload(number)
    extraction = _aadhaar_extraction(number, qr_payload=payload)
    (
        application_id,
        student_detail,
        admin_detail,
        aadhaar_document_id,
    ) = _run_validation(
        client, student_headers, admin_headers, monkeypatch, extraction
    )

    student_run = student_detail["latest_run"]
    assert student_run["overall"] == "pass"
    assert finding(student_run, "QR code")["result"] == "pass"
    assert finding(student_run, "QR code")["detail"] == QR_STATUS_MATCH
    assert all(item["field"] != "QR verification" for item in student_run["findings"])
    assert "QR verification" not in json.dumps(student_detail)
    assert "Signature not verifiable offline" not in json.dumps(student_detail)
    assert number not in json.dumps(student_detail)

    admin_run = admin_detail["latest_run"]
    admin_qr = finding(admin_run, "QR verification")
    assert admin_qr["meta"]["admin_only"] is True
    assert admin_qr["detail"] == QR_STATUS_MATCH
    assert admin_qr["meta"]["qr_result"]["status_text"] == QR_STATUS_MATCH
    assert (
        admin_qr["meta"]["qr_result"]["signature_status_text"]
        == SIGNATURE_STATUS_NOT_VERIFIABLE
    )
    assert admin_qr["meta"]["qr_result"]["official_confirmed"] is False
    assert admin_qr["meta"]["qr_result"]["official_status"] == "not_configured"
    assert number not in json.dumps(admin_detail)

    session = TestingSession()
    try:
        row = session.scalars(select(DocumentQrResult)).one()
        assert row.document_id == aadhaar_document_id
        assert row.application_id == application_id
        assert row.status == "match"
        assert row.status_text == QR_STATUS_MATCH
        assert row.detected is True
        assert row.fields["aadhaar_last4"] == {
            "qr": number[-4:],
            "document": number[-4:],
            "match": True,
        }
        assert row.qr_last4 == number[-4:]
        assert row.signature_status_text == SIGNATURE_STATUS_NOT_VERIFIABLE
        assert row.signature_verified is False
        assert row.official_status == "not_configured"
        assert row.official_confirmed is False
        assert row.config_version == rules()["aadhaar"]["qr"]["config_version"]
        assert number not in json.dumps(
            {
                "fields": row.fields,
                "status_text": row.status_text,
                "qr_last4": row.qr_last4,
                "signature_status_text": row.signature_status_text,
            }
        )

        ocr = session.scalars(
            select(OcrResult)
            .join(Document, OcrResult.document_id == Document.id)
            .where(Document.kind == "aadhaar")
        ).one()
        assert number not in json.dumps(ocr.fields)
        assert number not in ocr.raw_text
        audit_rows = session.scalars(select(AuditLog)).all()
        assert all(number not in json.dumps(item.detail) for item in audit_rows)
    finally:
        session.close()

    student_extracted = client.get(
        f"/api/documents/{aadhaar_document_id}/extracted",
        headers=student_headers,
    )
    assert student_extracted.status_code == 200, student_extracted.text
    student_body = student_extracted.json()
    assert "qr_result" not in student_body
    assert all("qr" not in key.lower() for key in _all_keys(student_body))
    assert number not in student_extracted.text

    admin_extracted = client.get(
        f"/api/documents/{aadhaar_document_id}/extracted",
        headers=admin_headers,
    )
    assert admin_extracted.status_code == 200, admin_extracted.text
    admin_body = admin_extracted.json()
    assert admin_body["qr_result"]["status_text"] == QR_STATUS_MATCH
    assert (
        admin_body["qr_result"]["signature_status_text"]
        == SIGNATURE_STATUS_NOT_VERIFIABLE
    )
    assert admin_body["qr_result"]["official_confirmed"] is False
    assert number not in admin_extracted.text

    report = client.get(
        f"/api/applications/{application_id}/report.pdf",
        headers=student_headers,
    )
    assert report.status_code == 200, report.text
    document = fitz.open(stream=report.content, filetype="pdf")
    try:
        pdf_text = "\n".join(page.get_text() for page in document)
    finally:
        document.close()
    assert "QR verification" not in pdf_text
    assert "Signature not verifiable offline" not in pdf_text
    assert number not in pdf_text


def test_qr_mismatch_is_stored_and_visible_to_admin_only(
    client, student_headers, admin_headers, monkeypatch
):
    number = synthetic_aadhaar()
    other = synthetic_aadhaar("11234567890")
    payload = _xml_payload(other)
    extraction = _aadhaar_extraction(number, qr_payload=payload)
    (
        _application_id,
        student_detail,
        admin_detail,
        _aadhaar_document_id,
    ) = _run_validation(
        client, student_headers, admin_headers, monkeypatch, extraction
    )

    student_run = student_detail["latest_run"]
    assert student_run["overall"] == "fail"
    assert finding(student_run, "QR code")["result"] == "fail"
    assert finding(student_run, "QR code")["detail"] == QR_STATUS_MISMATCH
    assert all(item["field"] != "QR verification" for item in student_run["findings"])

    admin_qr = finding(admin_detail["latest_run"], "QR verification")
    assert admin_qr["meta"]["admin_only"] is True
    assert admin_qr["detail"] == QR_STATUS_MISMATCH
    assert admin_qr["meta"]["qr_result"]["status_text"] == QR_STATUS_MISMATCH
    assert admin_qr["meta"]["qr_result"]["fields"]["aadhaar_last4"]["match"] is False

    session = TestingSession()
    try:
        row = session.scalars(select(DocumentQrResult)).one()
        assert row.status == "mismatch"
        assert row.status_text == QR_STATUS_MISMATCH
        assert row.fields["aadhaar_last4"]["match"] is False
        assert row.qr_last4 == other[-4:]
        assert number not in json.dumps(row.fields)
        assert other not in json.dumps(row.fields)
    finally:
        session.close()


def test_missing_or_unreadable_qr_does_not_auto_reject_and_stays_admin_only(
    client, student_headers, admin_headers, monkeypatch
):
    number = synthetic_aadhaar()
    extraction = _aadhaar_extraction(number, qr_payload=None, qr_detected=False)
    (
        _application_id,
        student_detail,
        admin_detail,
        _aadhaar_document_id,
    ) = _run_validation(
        client, student_headers, admin_headers, monkeypatch, extraction
    )

    student_run = student_detail["latest_run"]
    assert student_run["overall"] == "review"
    qr_finding = finding(student_run, "QR code")
    assert qr_finding["result"] == "pending"
    assert qr_finding["detail"] == QR_STATUS_NO_QR

    admin_qr = finding(admin_detail["latest_run"], "QR verification")
    assert admin_qr["meta"]["admin_only"] is True
    assert admin_qr["detail"] == QR_STATUS_NO_QR
    assert admin_qr["meta"]["qr_result"]["detected"] is False

    session = TestingSession()
    try:
        row = session.scalars(select(DocumentQrResult)).one()
        assert row.status == "not_detected"
        assert row.status_text == QR_STATUS_NO_QR
        assert row.detected is False
        assert row.signature_status_text == SIGNATURE_STATUS_NOT_VERIFIABLE
        assert row.signature_verified is False
    finally:
        session.close()
