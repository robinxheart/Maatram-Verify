from __future__ import annotations

import re
from functools import lru_cache

from PIL import Image

from app.core.config import rules
from app.services import storage
from app.validators.aadhaar import verhoeff_valid
from scripts import seed


SCENARIOS = {
    "all_valid",
    "mark_mismatch",
    "bad_photo",
    "missing_subject",
    "duplicate_upload",
    "income_above_threshold",
    "income_expired",
    "aadhaar_checksum",
    "community_name_mismatch",
    "class_11_name_mismatch",
    "cross_application_reuse",
}


@lru_cache(maxsize=1)
def _rendered_seed_documents():
    """Render the corpus once and keep each document's fixture filename."""

    docs: list[tuple[int, str, bytes, str]] = []
    for app_no, (spec, details) in enumerate(
        zip(seed.APPLICATIONS, seed.APPLICANTS), start=1
    ):
        data = seed._sheet_bytes(spec, details, app_no)
        filename = f"marksheet-{spec['class_12']['register_number'].lower()}.png"
        docs.append((app_no, "marksheet_12", data, filename))
        for extra in spec.get("extra_sheets", []):
            level = int(extra["class_level"])
            data = seed._sheet_bytes(
                spec,
                details,
                app_no,
                class_level=level,
                name=extra.get("name"),
            )
            register = spec[f"class_{level}"]["register_number"].lower()
            docs.append((app_no, f"marksheet_{level}", data, f"marksheet-{level}-{register}.png"))
        photo = seed._portrait(spec["photo"], app_no)
        docs.append((app_no, "photo", photo, f"photo-{app_no:02d}.png"))
        for item in spec.get("supporting", []):
            kind, data, filename = seed._supporting_document(item, details, app_no)
            docs.append((app_no, kind, data, filename))
        kind, data, filename = seed._aadhaar_document(spec, details, app_no)
        docs.append((app_no, kind, data, filename))
        if spec["scenario"] == "duplicate_upload":
            docs.append((app_no, "photo", photo, f"photo-{app_no:02d}-duplicate.png"))
    return tuple(docs)


def test_seed_covers_every_demo_scenario_once():
    scenarios = [spec["scenario"] for spec in seed.APPLICATIONS]
    assert len(scenarios) == 11
    assert len(set(scenarios)) == 11
    assert set(scenarios) == SCENARIOS


def test_only_the_all_valid_record_is_left_for_the_live_run():
    pending = [
        spec["scenario"] for spec in seed.APPLICATIONS if not spec.get("validate")
    ]
    assert pending == ["all_valid"]
    assert seed.APPLICATIONS[0]["scenario"] == "all_valid"


def test_every_seeded_application_has_its_own_synthetic_identity():
    assert len(seed.APPLICANTS) == len(seed.APPLICATIONS) == 11
    assert len({details["full_name"] for details in seed.APPLICANTS}) == 11
    assert len({details["date_of_birth"] for details in seed.APPLICANTS}) == 11
    assert len({details["phone"] for details in seed.APPLICANTS}) == 11
    assert len({details["address"] for details in seed.APPLICANTS}) == 11
    assert all(
        0 <= spec["student"] < len(seed.STUDENTS) for spec in seed.APPLICATIONS
    )
    assert seed.APPLICANTS[0]["full_name"] == seed.STUDENTS[0]["full_name"]
    assert seed.APPLICANTS[2]["full_name"] == seed.STUDENTS[1]["full_name"]


def test_aadhaar_numbers_are_valid_distinct_and_only_app_11_reuses_app_2():
    numbers = [
        seed._aadhaar_number(spec, app_no)
        for app_no, spec in enumerate(seed.APPLICATIONS, start=1)
    ]
    assert len(numbers) == 11
    assert all(len(number) == 12 and number[0] in "01" for number in numbers)
    valid_flags = [
        verhoeff_valid(number) for number in numbers
    ]
    assert valid_flags == [i != 7 for i in range(11)]
    assert len(set(numbers)) == 10
    assert numbers[10] == numbers[1]


def test_register_numbers_are_distinct_except_the_labelled_cross_application_reuse():
    for level in (10, 11):
        values = [spec[f"class_{level}"]["register_number"] for spec in seed.APPLICATIONS]
        assert len(set(values)) == 11
        assert all(re.fullmatch(r"REG\d{4}A\d{3}", value) for value in values)
    values = [spec["class_12"]["register_number"] for spec in seed.APPLICATIONS]
    assert len(set(values)) == 10
    assert values[10] == values[1]


def test_seed_attaches_the_document_that_each_scenario_needs():
    by_scenario = {spec["scenario"]: spec for spec in seed.APPLICATIONS}

    assert by_scenario["income_above_threshold"]["supporting"] == [
        {"kind": "income_certificate", "profile": "above_threshold"}
    ]
    assert by_scenario["income_expired"]["supporting"] == [
        {"kind": "income_certificate", "profile": "expired"}
    ]
    assert all(
        item["kind"] != "aadhaar"
        for spec in seed.APPLICATIONS
        for item in spec.get("supporting", [])
    )
    assert by_scenario["community_name_mismatch"]["supporting"][0]["kind"] == (
        "community_certificate"
    )
    assert by_scenario["community_name_mismatch"]["supporting"][0]["printed_name"] != (
        seed.APPLICANTS[8]["full_name"]
    )
    class_11 = by_scenario["class_11_name_mismatch"]["extra_sheets"][0]
    assert class_11["class_level"] == 11
    assert class_11["name"] != seed.APPLICANTS[9]["full_name"]
    assert by_scenario["duplicate_upload"]["photo"] == "duplicate"
    assert by_scenario["cross_application_reuse"]["class_12"]["register_number"] == (
        by_scenario["mark_mismatch"]["class_12"]["register_number"]
    )


def test_supporting_document_renderer_returns_png_for_each_seed_profile():
    specs = list(zip(seed.APPLICATIONS, seed.APPLICANTS))
    profiles = [
        (app_no, item, details)
        for app_no, (spec, details) in enumerate(specs, start=1)
        for item in spec.get("supporting", [])
    ]
    assert len(profiles) == 3
    filenames: list[str] = []
    for app_no, item, details in profiles:
        kind, data, filename = seed._supporting_document(item, details, app_no)
        assert kind == item["kind"]
        assert data.startswith(b"\x89PNG\r\n\x1a\n")
        assert filename.endswith(".png")
        if kind == "income_certificate":
            expected_year = 2026 if item["profile"] == "above_threshold" else 2025
            assert filename == f"income-inc-{expected_year}-{app_no:04d}.png"
        else:
            assert filename == f"community-com-2026-{app_no:04d}.png"
        filenames.append(filename)
    assert len(set(filenames)) == 3


def test_aadhaar_renderer_uses_each_applications_number_and_card():
    docs = _rendered_seed_documents()
    cards = [
        (app_no, filename, data)
        for app_no, kind, data, filename in docs
        if kind == "aadhaar"
    ]
    assert [app_no for app_no, _, _ in cards] == list(range(1, 12))
    last4s = [
        seed._aadhaar_number(spec, app_no)[-4:]
        for app_no, spec in enumerate(seed.APPLICATIONS, start=1)
    ]
    assert [filename for _, filename, _ in cards] == [
        f"aadhaar-{last4}.png" for last4 in last4s
    ]
    assert len(set(last4s)) == 10
    assert last4s[10] == last4s[1]
    assert len({data for _, _, data in cards}) == 11


def test_only_the_seeded_duplicate_upload_repeats_document_bytes():
    docs = _rendered_seed_documents()
    assert len(docs) == 38
    groups: dict[str, list[tuple[int, str, str]]] = {}
    for app_no, kind, data, filename in docs:
        groups.setdefault(storage.checksum(data), []).append(
            (app_no, kind, filename)
        )
    repeated = [group for group in groups.values() if len(group) > 1]
    assert repeated == [
        [
            (5, "photo", "photo-05.png"),
            (5, "photo", "photo-05-duplicate.png"),
        ]
    ]


def test_seeded_documents_are_perceptually_distinct_across_applications():
    limit = int(rules()["validation"]["duplicate_phash_distance"])
    hashes: list[tuple[int, str, str, str]] = []
    for app_no, kind, data, filename in _rendered_seed_documents():
        phash, _width, _height = storage.phash_bytes(data, "png")
        assert phash is not None
        hashes.append((app_no, kind, filename, phash))

    clashes: list[tuple[int, tuple, tuple]] = []
    for index, left in enumerate(hashes):
        for right in hashes[index + 1 :]:
            if left[0] == right[0]:
                continue
            distance = storage.hamming_hex(left[3], right[3])
            if distance <= limit:
                clashes.append((distance, left[:3], right[:3]))
    assert clashes == []


def test_class_11_sheet_uses_the_conflicting_name_and_class_register(monkeypatch):
    calls: list[tuple[str, str, int, int, str, str]] = []

    def fake_render(
        name,
        register,
        exam_year,
        board,
        subjects,
        *,
        class_level=12,
        layout="default",
        font_style="default",
    ):
        calls.append((name, register, exam_year, class_level, layout, font_style))
        return Image.new("RGB", (20, 20))

    monkeypatch.setattr(seed, "_render_sheet", fake_render)
    spec = next(
        item for item in seed.APPLICATIONS if item["scenario"] == "class_11_name_mismatch"
    )
    app_no = seed.APPLICATIONS.index(spec) + 1
    details = seed.APPLICANTS[app_no - 1]
    data = seed._sheet_bytes(
        spec,
        details,
        app_no,
        class_level=11,
        name=spec["extra_sheets"][0]["name"],
    )
    assert data.startswith(b"\x89PNG")
    assert calls == [
        (
            "Lakshmi Ramanathan",
            spec["class_11"]["register_number"],
            spec["class_11"]["exam_year"],
            11,
            "default",
            "default",
        )
    ]
