from __future__ import annotations

import copy
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw
from sqlalchemy import select

from app.core.config import Settings, rules
from app.models.document import DocumentAuthenticity
from app.models.enums import CanonicalStatus, Result, Severity
from app.services import authenticity as authenticity_service
from app.services import validation as validation_service
from app.services.comparison import Check
from app.validators.authenticity import (
    analyze_copy_move,
    analyze_ela,
    analyze_noise_inconsistency,
    analyze_text_consistency,
    common as authenticity_common,
    copy_move as copy_move_validator,
)
from app.validators.authenticity.common import ImageLimitError, load_rgb
from tests.conftest import TestingSession
from tests.test_authenticity import _bytes, _noise_image, _table_sample
from tests.test_authenticity_phase3b import (
    _detail,
    _mark_sheet,
    _new_application,
    _patch_ocr,
    _upload,
    _validate,
)
from tests.test_documents_phase2 import fake_aadhaar, make_png, synthetic_aadhaar
from tests.test_phase3d_review_routing import (
    _add_document,
    _processing_application,
)
from app.validators.aadhaar import QR_STATUS_MISMATCH


def _patch_documents(monkeypatch) -> None:
    number = synthetic_aadhaar()
    _patch_ocr(
        monkeypatch,
        marksheet=_mark_sheet(),
        supporting={"aadhaar": fake_aadhaar(number)},
    )


def _upload_three(client, headers, application_id: int) -> list[int]:
    return [
        _upload(
            client,
            headers,
            application_id,
            "marksheet",
            "sheet.png",
            make_png((1240, 1754), pattern="sheet"),
        ),
        _upload(
            client,
            headers,
            application_id,
            "photo",
            "photo.png",
            make_png((360, 480), pattern="portrait"),
        ),
        _upload(
            client,
            headers,
            application_id,
            "aadhaar",
            "aadhaar.png",
            make_png((640, 480), pattern="diagonal"),
        ),
    ]


def test_settings_authenticity_enabled_default_and_env_override(monkeypatch):
    monkeypatch.delenv("AUTHENTICITY_ENABLED", raising=False)
    assert Settings(_env_file=None).authenticity_enabled is True

    monkeypatch.setenv("AUTHENTICITY_ENABLED", "false")
    assert Settings(_env_file=None).authenticity_enabled is False


def test_phase3f_safety_valves_and_calibration_live_in_config():
    config = rules()["authenticity"]
    assert config["config_version"] == "3f-2026-12"
    assert int(config["max_pixels"]) == 25_000_000
    assert int(config["time_budget_ms"]) == 30_000
    assert float(rules()["evaluation"]["authenticity_max_clean_routed_rate"]) == 0.10

    assert int(config["copy_move"]["min_cluster_matches"]) == 12
    assert int(config["copy_move"]["min_ransac_inliers"]) == 12
    assert float(config["noise_inconsistency"]["z_threshold"]) == 5.0
    assert float(config["text_consistency"]["min_word_confidence"]) == 50.0
    assert float(config["ela"]["max_flat_pixel_fraction"]) == 0.45
    for name in (
        "metadata",
        "ela",
        "noise_inconsistency",
        "copy_move",
        "text_consistency",
        "photo_manipulation",
    ):
        assert config[name]["calibration_note"].strip()


def test_load_rgb_enforces_pixel_cap(monkeypatch):
    monkeypatch.setattr(authenticity_common, "max_pixels", lambda: 1000)
    image = _noise_image(40, 40, 10, 1)

    with pytest.raises(ImageLimitError):
        load_rgb(image)
    with pytest.raises(ImageLimitError):
        load_rgb(_bytes(image, "PNG"))
    with pytest.raises(ImageLimitError):
        load_rgb(_bytes(image, "JPEG"))

    small = _noise_image(20, 20, 10, 1)
    loaded, meta = load_rgb(_bytes(small, "PNG"))
    assert loaded.size == (20, 20)
    assert meta["format"] == "PNG"


def test_noise_threshold_ignores_moderate_outlier_below_z5():
    stds = [6, 8, 8, 8, 8, 10, 10, 10, 10, 10, 12, 12, 12, 12, 12, 22.5]
    rng = np.random.default_rng(11)
    array = np.empty((400, 400), dtype=np.float32)
    for index, std in enumerate(stds):
        row, col = divmod(index, 4)
        array[row * 100 : (row + 1) * 100, col * 100 : (col + 1) * 100] = (
            128 + rng.normal(0, std, (100, 100))
        )
    channel = np.clip(array, 0, 255).astype(np.uint8)
    image = Image.fromarray(np.stack([channel] * 3, axis=-1), "RGB")
    data = _bytes(image, "PNG")

    result = analyze_noise_inconsistency(data)
    assert result["reliable"] is True
    assert result["triggered"] is False
    assert result["evidence"]["max_ratio"] >= 2.2
    assert result["evidence"]["outlier_tiles"] == []

    old_threshold = analyze_noise_inconsistency(data, {"z_threshold": 3.5})
    assert old_threshold["triggered"] is True
    outlier = old_threshold["evidence"]["outlier_tiles"][0]
    assert 3.5 <= outlier["z"] < 5.0


def test_copy_move_skips_low_entropy_patches():
    flat = np.full((32, 32), 128, dtype=np.uint8)
    rng = np.random.default_rng(7)
    textured = rng.integers(0, 256, size=(32, 32), dtype=np.uint8)
    assert copy_move_validator._patch_entropy(flat, 16, 16, 16) == 0.0
    assert (
        copy_move_validator._patch_entropy(textured, 16, 16, 16)
        >= float(rules()["authenticity"]["copy_move"]["min_patch_entropy"])
    )


def test_copy_move_rejects_eleven_inlier_ransac_cluster(monkeypatch):
    base = _noise_image(480, 360, 35, 5)
    patch = base.crop((30, 30, 170, 150))
    tampered = base.copy()
    tampered.paste(patch, (260, 160))
    data = _bytes(tampered, "PNG")

    original = analyze_copy_move(data)
    assert original["triggered"] is True

    def eleven_inliers(points, destination, **kwargs):
        del points, kwargs
        count = len(destination)
        mask = np.zeros((count, 1), dtype=np.uint8)
        mask[: min(11, count), 0] = 1
        matrix = np.array([[1.0, 0.0, 230.0], [0.0, 1.0, 130.0]], dtype=np.float32)
        return matrix, mask

    monkeypatch.setattr(
        copy_move_validator.cv2, "estimateAffinePartial2D", eleven_inliers
    )
    result = analyze_copy_move(data)
    assert result["reliable"] is True
    assert result["triggered"] is False
    assert result["strength"] == 0.0
    best = result["evidence"]["best_cluster"]
    assert best["ransac_inliers"] == 11
    assert best["cluster_matches"] >= 12
    assert "RANSAC geometry" in best["reason"]


def test_text_consistency_excludes_low_confidence_boxes():
    _, words = _table_sample(big_row=5)
    flagged = analyze_text_consistency(words)
    assert flagged["triggered"] is True
    assert flagged["evidence"]["words_analyzed"] == 6

    mark_index = 5 * 2 + 1
    assert words[mark_index].text == "91"
    words[mark_index].confidence = 30.0
    filtered = analyze_text_consistency(words)
    assert filtered["reliable"] is True
    assert filtered["triggered"] is False
    assert filtered["evidence"]["words_analyzed"] == 5


def test_ela_flat_sheet_is_marked_unreliable():
    image = Image.new("RGB", (480, 360), (248, 248, 245))
    draw = ImageDraw.Draw(image)
    for row in range(12):
        y = 24 + row * 26
        draw.text(
            (24, y),
            "MAATRAM HIGHER SECONDARY SCHOOL   MARK SHEET 2026",
            fill=(15, 15, 15),
        )
        draw.line([(24, y + 20), (440, y + 20)], fill=(30, 30, 30), width=1)
    result = analyze_ela(_bytes(image, "PNG"))
    assert result["triggered"] is False
    assert result["reliable"] is False
    assert result["strength"] == 0.0
    assert result["evidence"]["flat_pixel_fraction"] > 0.45
    assert "flat" in result["explanation"].lower()


def test_review_route_reasons_shared_order_and_routing_parity():
    assert authenticity_service.review_route_reasons() == []
    assert authenticity_service.routes_to_review() is False

    flags = {
        "high_band": True,
        "qr_mismatch": True,
        "duplicate": True,
        "reuse": True,
    }
    reasons = authenticity_service.review_route_reasons(**flags)
    assert reasons == ["high_band", "qr_mismatch", "duplicate", "reuse"]
    assert authenticity_service.routes_to_review(**flags) is True
    assert authenticity_service.review_route_reasons(
        high_band=True, qr_mismatch=False, duplicate=False, reuse=True
    ) == ["high_band", "reuse"]

    class EmptyDb:
        def execute(self, *args, **kwargs):
            return SimpleNamespace(all=lambda: [])

        def scalar(self, *args, **kwargs):
            return None

    run = SimpleNamespace(
        summary={
            "authenticity": {
                "status": "completed",
                "documents": [
                    {"document_id": 1, "band": "high", "score": 70}
                ],
                "duplicates": [
                    {
                        "document_id": 2,
                        "other_application_reference": "APP-OTHER",
                    }
                ],
                "reuse": [
                    {
                        "document_id": 3,
                        "reuse_kind": "aadhaar",
                        "other_application_reference": "APP-OTHER",
                    }
                ],
            }
        }
    )
    qr_check = Check(
        category="qr",
        field="QR code",
        result=Result.pending.value,
        severity=Severity.info.value,
        detail=QR_STATUS_MISMATCH,
    )
    triggers = validation_service._review_triggers(
        EmptyDb(), SimpleNamespace(id=1), run, [qr_check]
    )
    assert triggers["route_reasons"] == reasons
    assert triggers["routed"] is True
    assert triggers["high_band"] is True
    assert triggers["qr_mismatch"] is True
    assert triggers["duplicate"] is True
    assert triggers["reuse"] is True


def test_analyze_application_disabled_returns_disabled_summary(monkeypatch):
    monkeypatch.setattr(
        authenticity_service,
        "get_settings",
        lambda: SimpleNamespace(authenticity_enabled=False),
    )
    checks, summary = authenticity_service.analyze_application(None, None, [])
    assert checks == []
    assert summary == authenticity_service.disabled_summary()
    assert summary["status"] == "disabled"


def test_disabled_authenticity_skips_persisted_high_band_routing(
    client, student_headers, db
):
    application, run = _processing_application(client, student_headers, db)
    document = _add_document(db, application, "persisted-high.png")
    db.add(
        DocumentAuthenticity(
            document_id=document.id,
            score=88,
            band="high",
            indicators={},
            computed_at=authenticity_service.utcnow(),
            config_version=rules()["authenticity"]["config_version"],
        )
    )
    run.summary = {"authenticity": authenticity_service.disabled_summary()}
    db.commit()

    triggers = validation_service._review_triggers(db, application, run, [])
    assert triggers["high_band"] is False
    assert triggers["routed"] is False
    assert triggers["route_reasons"] == []

    validation_service._sync_review(db, application, run, [], [])
    db.commit()
    db.refresh(application)
    assert application.status == CanonicalStatus.pending_admin_review.value
    assert application.review_item is not None
    assert application.review_item.status == "open"


def test_authenticity_disabled_skips_analysis_in_validation(
    client, student_headers, admin_headers, monkeypatch
):
    _patch_documents(monkeypatch)
    monkeypatch.setattr(
        authenticity_service,
        "get_settings",
        lambda: SimpleNamespace(authenticity_enabled=False),
    )

    def must_not_run(*args, **kwargs):
        raise AssertionError("authenticity analysis should be skipped")

    monkeypatch.setattr(authenticity_service, "analyze_document", must_not_run)
    application_id, _ = _new_application(client, student_headers)
    _upload_three(client, student_headers, application_id)
    _validate(client, student_headers, application_id)

    admin = _detail(client, admin_headers, application_id)
    run = admin["latest_run"]
    assert run["status"] == "completed"
    assert run["summary"]["authenticity"]["status"] == "disabled"
    assert all(
        item["category"] != "authenticity" for item in run["findings"]
    )
    assert admin["status"] == CanonicalStatus.pending_admin_review.value

    session = TestingSession()
    try:
        assert session.scalars(select(DocumentAuthenticity)).all() == []
    finally:
        session.close()


def test_time_budget_skips_remaining_documents(
    client, student_headers, admin_headers, monkeypatch
):
    _patch_documents(monkeypatch)
    config = copy.deepcopy(rules())
    config["authenticity"]["time_budget_ms"] = 1000
    monkeypatch.setattr(authenticity_service, "rules", lambda: config)

    ticks = iter([0.0, 0.5, 2.0, 2.1, 2.2])

    class FakeTime:
        @staticmethod
        def monotonic():
            return next(ticks, 2.2)

    monkeypatch.setattr(authenticity_service, "time", FakeTime)
    application_id, _ = _new_application(client, student_headers)
    document_ids = _upload_three(client, student_headers, application_id)
    _validate(client, student_headers, application_id)

    admin = _detail(client, admin_headers, application_id)
    run = admin["latest_run"]
    summary = run["summary"]["authenticity"]
    assert run["status"] == "completed"
    assert summary["status"] == "partial"
    assert [item["document_id"] for item in summary["documents"]] == sorted(
        document_ids
    )
    assert [item["status"] for item in summary["documents"]] == [
        "completed",
        "skipped",
        "skipped",
    ]
    skipped = [
        item
        for item in run["findings"]
        if item["category"] == "authenticity"
        and (item["meta"] or {}).get("status") == "skipped"
    ]
    assert len(skipped) == 1
    assert skipped[0]["result"] == "pending"
    assert skipped[0]["severity"] == "info"
    assert skipped[0]["meta"]["admin_only"] is True
    assert skipped[0]["meta"]["documents_skipped"] == 2

    session = TestingSession()
    try:
        rows = session.scalars(select(DocumentAuthenticity)).all()
        assert len(rows) == 1
    finally:
        session.close()


def test_pixel_cap_marks_documents_unavailable_without_crashing(
    client, student_headers, admin_headers, monkeypatch
):
    _patch_documents(monkeypatch)
    monkeypatch.setattr(authenticity_common, "max_pixels", lambda: 1000)
    application_id, _ = _new_application(client, student_headers)
    _upload_three(client, student_headers, application_id)
    _validate(client, student_headers, application_id)

    admin = _detail(client, admin_headers, application_id)
    run = admin["latest_run"]
    assert run["status"] == "completed"
    summary = run["summary"]["authenticity"]
    assert summary["status"] == "analysis unavailable"
    assert [item["status"] for item in summary["documents"]] == [
        "analysis unavailable",
        "analysis unavailable",
        "analysis unavailable",
    ]
    unavailable = [
        item
        for item in run["findings"]
        if item["category"] == "authenticity"
    ]
    assert len(unavailable) == 3
    for finding in unavailable:
        assert finding["result"] == "pending"
        assert finding["severity"] == "info"
        assert finding["meta"]["admin_only"] is True
        assert finding["meta"]["status"] == "analysis unavailable"
        assert "analysis unavailable" in finding["detail"].lower()
    assert "sensitive" not in str(unavailable).lower()

    session = TestingSession()
    try:
        assert session.scalars(select(DocumentAuthenticity)).all() == []
    finally:
        session.close()
