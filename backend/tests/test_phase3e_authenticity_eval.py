from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import rules
from app.ocr.extract import extract_document
from app.services import authenticity, evaluation, synthetic

AUTH_TAMPER_COUNTS = {
    "edited_mark": 5,
    "changed_name": 5,
    "spliced_photo": 5,
    "copy_moved_region": 5,
    "resaved_screenshot": 5,
    "wrong_qr": 5,
}
AUTH_CLEAN_COUNTS = {
    "clean_scan": 10,
    "clean_phone": 8,
    "clean_recompressed": 6,
    "clean_rotated": 6,
}


def _indicator_names() -> list[str]:
    config = rules()["authenticity"]
    return [
        name
        for name, section in config.items()
        if isinstance(section, dict) and "weight" in section
    ]


def _digests(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


@pytest.fixture(scope="module")
def authenticity_fixture(tmp_path_factory):
    root = tmp_path_factory.mktemp("authenticity")
    seed = int(rules()["evaluation"]["seed"])
    samples = synthetic._authenticity_fixtures(root, seed, "synthetic-v2")
    return root, samples, seed


def test_authenticity_fixture_has_expected_tampered_and_clean_samples(
    authenticity_fixture,
):
    root, samples, seed = authenticity_fixture

    assert len(samples) == 60
    tampered = [sample for sample in samples if sample["label"] == "tampered"]
    clean = [sample for sample in samples if sample["label"] == "clean"]
    assert len(tampered) == 30
    assert len(clean) == 30
    assert Counter(sample["tamper_type"] for sample in tampered) == AUTH_TAMPER_COUNTS
    assert Counter(sample["clean_type"] for sample in clean) == AUTH_CLEAN_COUNTS
    assert {sample["kind"] for sample in samples} == {
        "marksheet_12",
        "aadhaar",
        "income_certificate",
        "community_certificate",
        "first_graduate_certificate",
    }

    recompressed = [sample for sample in clean if sample["recompressed"]]
    assert len(recompressed) == 6
    assert {sample["clean_type"] for sample in recompressed} == {
        "clean_recompressed"
    }
    phone = [sample for sample in clean if sample["clean_type"] == "clean_phone"]
    assert len(phone) == 8
    assert {sample["mime"] for sample in phone} == {"image/jpeg"}
    assert {sample["id"] for sample in clean if sample["clean_type"] == "clean_rotated"} == {
        "clean-rotated-marksheet",
        "clean-rotated-certificate",
        "clean-rotated-marksheet-wide",
        "clean-rotated-marksheet-narrow",
        "clean-rotated-income-certificate",
        "clean-rotated-community-certificate",
    }

    for sample in samples:
        path = root / sample["file"]
        assert path.exists()
        assert path.stat().st_size > 1024
        if sample["mime"] == "image/jpeg":
            assert path.suffix == ".jpg"
            assert (
                sample.get("clean_type") in {"clean_recompressed", "clean_phone"}
                or sample.get("tamper_type") == "resaved_screenshot"
            )
        else:
            assert path.suffix == ".png"
            assert sample["mime"] == "image/png"

        expected = sample.get("expected")
        if expected is not None:
            assert "aadhaar_number" not in expected
            assert re.fullmatch(r"\d{4}", expected["aadhaar_last4"])
            if "qr_last4" in expected:
                assert re.fullmatch(r"\d{4}", expected["qr_last4"])
                assert expected["qr_last4"] != expected["aadhaar_last4"]
            assert isinstance(expected["qr_mismatch"], bool)

    wrong_qr = [
        sample for sample in tampered if sample["tamper_type"] == "wrong_qr"
    ]
    assert all(sample["expected"]["qr_mismatch"] is True for sample in wrong_qr)
    clean_aadhaar = [
        sample for sample in clean if sample["kind"] == "aadhaar"
    ]
    assert len(clean_aadhaar) == 1
    assert clean_aadhaar[0]["id"] == "clean-aadhaar-qr"
    assert clean_aadhaar[0]["expected"]["qr_mismatch"] is False

    ground_truth_path = root / "authenticity" / "ground_truth.json"
    assert ground_truth_path.exists()
    ground_truth_text = ground_truth_path.read_text(encoding="utf-8")
    ground_truth = json.loads(ground_truth_text)
    assert ground_truth["dataset"] == "synthetic-v2"
    assert ground_truth["seed"] == seed
    assert ground_truth["counts"] == {"total": 60, "tampered": 30, "clean": 30}
    assert ground_truth["samples"] == samples
    assert not re.search(r"(?<!\d)\d{12}(?!\d)", ground_truth_text)
    assert "aadhaar_number" not in ground_truth_text


def test_authenticity_fixture_is_deterministic(authenticity_fixture, tmp_path):
    root, samples, seed = authenticity_fixture
    second_root = tmp_path / "second"
    second_root.mkdir()
    second_samples = synthetic._authenticity_fixtures(second_root, seed, "synthetic-v2")

    assert second_samples == samples
    assert _digests(root) == _digests(second_root)


def test_wrong_qr_and_clean_aadhaar_qr_statuses(authenticity_fixture):
    root, samples, _ = authenticity_fixture
    by_id = {sample["id"]: sample for sample in samples}

    for index in range(1, 6):
        sample = by_id[f"tamper-wrong-qr-{index}"]
        extraction = extract_document(
            (root / sample["file"]).read_bytes(),
            sample["mime"],
            kind=sample["kind"],
        )
        assert extraction.qr_result is not None
        assert extraction.qr_result["status"] == "mismatch"

    clean = by_id["clean-aadhaar-qr"]
    extraction = extract_document(
        (root / clean["file"]).read_bytes(), clean["mime"], kind=clean["kind"]
    )
    assert extraction.qr_result is not None
    assert extraction.qr_result["status"] == "match"


def _fake_analysis(
    *,
    triggered: set[str] | None = None,
    unreliable: set[str] | None = None,
    score: int = 42,
    band: str = "low",
) -> dict[str, object]:
    triggered = triggered or set()
    unreliable = unreliable or set()
    return {
        "score": score,
        "band": band,
        "indicators": {
            name: {
                "triggered": name in triggered and name not in unreliable,
                "reliable": name not in unreliable,
            }
            for name in _indicator_names()
        },
    }


def test_score_authenticity_reports_detection_false_positives_and_weak_spots(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(evaluation, "SYNTHETIC_DIR", tmp_path)
    files = {
        "t1": b"tampered-1",
        "t2": b"tampered-2",
        "c1": b"clean-1",
        "c2": b"clean-2",
    }
    for name, data in files.items():
        (tmp_path / f"{name}.png").write_bytes(data)

    dataset = {
        "dataset": "test-authenticity",
        "authenticity": [
            {
                "id": "tamper-1",
                "file": "t1.png",
                "mime": "image/png",
                "kind": "marksheet_12",
                "label": "tampered",
                "tamper_type": "edited_mark",
            },
            {
                "id": "tamper-2",
                "file": "t2.png",
                "mime": "image/png",
                "kind": "aadhaar",
                "label": "tampered",
                "tamper_type": "wrong_qr",
            },
            {
                "id": "clean-1",
                "file": "c1.png",
                "mime": "image/png",
                "kind": "marksheet_12",
                "label": "clean",
                "clean_type": "clean_recompressed",
                "recompressed": True,
            },
            {
                "id": "clean-2",
                "file": "c2.png",
                "mime": "image/png",
                "kind": "aadhaar",
                "label": "clean",
                "clean_type": "clean_scan",
            },
        ],
    }

    qr_statuses = {
        b"tampered-1": None,
        b"tampered-2": "mismatch",
        b"clean-1": None,
        b"clean-2": "match",
    }

    def fake_extract(data: bytes, mime: str, kind: str | None = None):
        status = qr_statuses[data]
        return SimpleNamespace(
            qr_result={"status": status} if status is not None else None
        )

    analyses = {
        b"tampered-1": _fake_analysis(
            triggered={"metadata", "ela"},
            unreliable={"noise_inconsistency"},
            score=78,
            band="high",
        ),
        b"tampered-2": _fake_analysis(),
        b"clean-1": _fake_analysis(triggered={"ela"}),
        b"clean-2": _fake_analysis(),
    }

    def fake_analyze(data: bytes, mime: str, extraction=None):
        return analyses[data]

    monkeypatch.setattr(evaluation, "extract_document", fake_extract)
    monkeypatch.setattr(authenticity, "analyze_document", fake_analyze)

    result = evaluation._score_authenticity(dataset)
    assert result is not None

    assert result["samples"] == 4
    assert result["tampered"] == {
        "total": 2,
        "detected": 2,
        "routed": 2,
        "detection_rate": 1.0,
        "high_band_detected": 1,
        "indicator_detected": 1,
        "qr_mismatch_detected": 1,
    }
    assert result["clean"] == {
        "total": 2,
        "false_positives": 0,
        "routed": 0,
        "false_positive_rate": 0.0,
        "recompressed": {
            "total": 1,
            "false_positives": 0,
            "routed": 0,
            "false_positive_rate": 0.0,
        },
    }
    assert result["clean_routed_target"] == pytest.approx(0.10)
    assert result["clean_routed_target_met"] is True

    tamper_rows = {row["tamper_type"]: row for row in result["by_tamper"]}
    assert tamper_rows["edited_mark"]["label"] == "Edited mark digit"
    assert tamper_rows["edited_mark"]["routed"] == 1
    assert tamper_rows["edited_mark"]["detected"] == 1
    assert tamper_rows["edited_mark"]["high_band_detected"] == 1
    assert tamper_rows["edited_mark"]["indicator_detected"] == 1
    assert tamper_rows["wrong_qr"]["routed"] == 1
    assert tamper_rows["wrong_qr"]["qr_mismatch_detected"] == 1
    clean_rows = {row["clean_type"]: row for row in result["by_clean"]}
    assert clean_rows["clean_recompressed"]["false_positives"] == 0
    assert clean_rows["clean_recompressed"]["routed"] == 0
    assert clean_rows["clean_recompressed"]["indicator_flagged"] == 1
    assert clean_rows["clean_scan"]["false_positives"] == 0
    assert clean_rows["clean_scan"]["indicator_flagged"] == 0

    indicators = {row["name"]: row for row in result["indicators"]}
    metadata = indicators["metadata"]
    assert metadata["tampered_triggered"] == 1
    assert metadata["tampered_hit_rate"] == 0.5
    assert metadata["clean_triggered"] == 0
    assert metadata["unreliable_count"] == 0
    assert metadata["inactive"] is False
    assert metadata["status"] == "active"
    ela = indicators["ela"]
    assert ela["tampered_triggered"] == 1
    assert ela["clean_triggered"] == 1
    assert ela["clean_false_positive_rate"] == 0.5
    assert ela["status"] == "active"
    noise = indicators["noise_inconsistency"]
    assert noise["tampered_reliable"] == 1
    assert noise["tampered_triggered"] == 0
    assert noise["unreliable_count"] == 1
    assert noise["unreliable_share"] == 0.25
    assert noise["inactive"] is True
    assert noise["status"] == "inactive in the synthetic benchmark"
    assert noise["inactive_reason"]
    assert noise["note"]

    evaluations = len(_indicator_names()) * 4
    assert result["unreliable_share"] == round(1 / evaluations, 4)

    weak_kinds = {(spot["kind"], spot["label"]) for spot in result["weak_spots"]}
    assert ("indicator_inactive", "Noise consistency") in weak_kinds
    assert ("indicator_inactive", "Copy-move region") in weak_kinds
    assert ("indicator_inactive", "Text consistency") in weak_kinds
    assert ("indicator_inactive", "Photo manipulation") in weak_kinds
    assert ("unreliable_indicator", "Noise consistency") in weak_kinds
    assert ("clean_indicator_flagged", "Clean recompressed") in weak_kinds
    assert not any(spot["kind"] == "missed_tamper" for spot in result["weak_spots"])
    assert not any(spot["kind"] == "clean_false_positive" for spot in result["weak_spots"])

    cases = {case["id"]: case for case in result["cases"]}
    assert cases["tamper-1"]["detected"] is True
    assert cases["tamper-1"]["routed"] is True
    assert cases["tamper-1"]["route_reasons"] == ["high_band"]
    assert cases["tamper-1"]["duplicate"] is False
    assert cases["tamper-1"]["indicator_flagged"] is True
    assert cases["tamper-1"]["score"] == 78
    assert cases["tamper-1"]["band"] == "high"
    assert cases["tamper-1"]["triggered"] == ["metadata", "ela"]
    assert cases["tamper-1"]["unreliable"] == ["noise_inconsistency"]
    assert cases["tamper-2"]["detected"] is True
    assert cases["tamper-2"]["routed"] is True
    assert cases["tamper-2"]["route_reasons"] == ["qr_mismatch"]
    assert cases["tamper-2"]["indicator_flagged"] is False
    assert cases["tamper-2"]["triggered"] == []
    assert cases["tamper-2"]["qr_status"] == "mismatch"
    assert cases["clean-1"]["false_positive"] is False
    assert cases["clean-1"]["routed"] is False
    assert cases["clean-1"]["route_reasons"] == []
    assert cases["clean-1"]["indicator_flagged"] is True
    assert cases["clean-1"]["recompressed"] is True
    assert cases["clean-2"]["false_positive"] is False
    assert cases["clean-2"]["routed"] is False
    assert result["errors"] == []

    markdown = "\n".join(evaluation._authenticity_markdown(result))
    assert "## Authenticity and QR signals" in markdown
    assert "### Per-sample results" in markdown
    assert "inactive in the synthetic benchmark" in markdown
    assert "Weak spots (reported, not tuned away)" in markdown
    assert "Honest limitation" in markdown
    assert "Clean recompressed" in markdown
    assert "25.0%" in markdown
    assert "clean-1" in markdown


def test_score_authenticity_handles_missing_samples():
    assert evaluation._score_authenticity({}) is None
    assert evaluation._score_authenticity({"authenticity": []}) is None


def test_evaluate_dataset_only_adds_authenticity_when_samples_exist(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(evaluation, "SYNTHETIC_DIR", tmp_path)
    (tmp_path / "clean.png").write_bytes(b"clean-sample")

    def fake_extract(data: bytes, mime: str, kind: str | None = None):
        return SimpleNamespace(qr_result={"status": "match"})

    def fake_analyze(data: bytes, mime: str, extraction=None):
        return _fake_analysis(score=12, band="low")

    monkeypatch.setattr(evaluation, "extract_document", fake_extract)
    monkeypatch.setattr(authenticity, "analyze_document", fake_analyze)

    base = {
        "dataset": "test-eval",
        "cases": [],
        "documents": [],
        "photos": [],
    }
    summary, markdown = evaluation.evaluate_dataset(base)
    assert "authenticity" not in summary
    assert "## Authenticity and QR signals" not in markdown

    with_auth = {
        **base,
        "authenticity": [
            {
                "id": "clean-sample",
                "file": "clean.png",
                "mime": "image/png",
                "kind": "marksheet_12",
                "label": "clean",
                "clean_type": "clean_scan",
            }
        ],
    }
    summary, markdown = evaluation.evaluate_dataset(with_auth)
    assert summary["authenticity"]["samples"] == 1
    assert summary["authenticity"]["clean"]["false_positive_rate"] == 0.0
    assert summary["authenticity"]["tampered"]["detection_rate"] == 0.0
    assert summary["authenticity"]["clean_routed_target_met"] is True
    assert "## Authenticity and QR signals" in markdown
    assert "Honest limitation" in markdown
