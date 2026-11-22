from __future__ import annotations

from app.ocr.runtime import TesseractInfo
from app.ocr.types import OcrUnavailable

PREFIX = "/usr/share/tesseract-ocr/5/tessdata"


def _info(languages: tuple[str, ...]) -> TesseractInfo:
    return TesseractInfo(
        command="/usr/bin/tesseract",
        version="5.3.2",
        traineddata="eng" in languages,
        languages=languages,
        tessdata_prefix=PREFIX,
    )


def test_health_reports_tesseract_version_and_languages(client, monkeypatch):
    monkeypatch.setattr(
        "app.ocr.runtime.tesseract_info", lambda: _info(("eng", "osd"))
    )

    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    tesseract = body["ocr"]["tesseract"]
    assert tesseract["status"] == "ok"
    assert tesseract["version"] == "5.3.2"
    assert tesseract["languages"] == ["eng", "osd"]
    assert tesseract["tessdata_prefix"] == PREFIX
    assert tesseract["error"] is None


def test_health_exposes_missing_english_language_pack(client, monkeypatch):
    monkeypatch.setattr("app.ocr.runtime.tesseract_info", lambda: _info(("osd",)))

    body = client.get("/health").json()

    assert body["status"] == "degraded"
    tesseract = body["ocr"]["tesseract"]
    assert tesseract["status"] == "missing_english_data"
    assert tesseract["available"] is False
    assert tesseract["version"] == "5.3.2"
    assert tesseract["languages"] == ["osd"]
    assert "no English training data" in tesseract["error"]


def test_health_exposes_unavailable_tesseract(client, monkeypatch):
    def unavailable() -> TesseractInfo:
        raise OcrUnavailable("Tesseract is not available.")

    monkeypatch.setattr("app.ocr.runtime.tesseract_info", unavailable)

    body = client.get("/health").json()

    assert body["status"] == "degraded"
    tesseract = body["ocr"]["tesseract"]
    assert tesseract["status"] == "unavailable"
    assert tesseract["available"] is False
    assert tesseract["version"] is None
    assert tesseract["languages"] == []
    assert "not available" in tesseract["error"]
