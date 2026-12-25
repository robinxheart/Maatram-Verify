"""Metadata indicator: editing software and creation vs modification dates."""

from __future__ import annotations

import io
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from PIL import Image

from app.validators.authenticity.common import (
    ImageSource,
    indicator_config,
    make_result,
)

_EXIF_SOFTWARE = 305
_EXIF_DATETIME = 306
_EXIF_DATETIME_ORIGINAL = 36867
_EXIF_DATETIME_DIGITIZED = 36868


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        text = value.decode("utf-8", errors="ignore")
    else:
        text = str(value)
    cleaned = text.replace("\x00", "").strip()
    return cleaned or None


def _parse_exif_datetime(value: Any) -> datetime | None:
    text = _as_text(value)
    if not text:
        return None
    match = re.match(
        r"^(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})", text
    )
    if not match:
        return None
    try:
        return datetime(*(int(part) for part in match.groups()))
    except ValueError:
        return None


def _parse_pdf_datetime(value: Any) -> datetime | None:
    text = _as_text(value)
    if not text:
        return None
    candidate = text[2:] if text.startswith("D:") else text
    match = re.match(
        r"^(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?",
        candidate,
    )
    if not match:
        return None
    defaults = (0, 1, 1, 0, 0, 0)
    parts = [
        int(part) if part else default
        for part, default in zip(match.groups(), defaults)
    ]
    try:
        return datetime(*parts)
    except ValueError:
        return None


def _collect_raster(
    image: Image.Image,
) -> tuple[list[str], list[str], dict[str, Any]]:
    values: list[str] = []
    dates: dict[str, Any] = {}
    exif_data: dict[int, Any] = {}
    try:
        exif = image.getexif()
        if exif:
            exif_data.update(dict(exif.items()))
            try:
                nested = exif.get_ifd(0x8769)
                if nested:
                    exif_data.update(dict(nested.items()))
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass

    info = getattr(image, "info", {}) or {}
    recognized_keys: list[str] = ["exif"] if exif_data else []
    for key, value in info.items():
        lowered = str(key).lower()
        if lowered in {"software", "creator", "producer", "date", "datetime"}:
            text = _as_text(value)
            if text:
                recognized_keys.append(str(key))
                values.append(text)
        elif lowered in {"xmp", "xml", "comment"}:
            text = _as_text(value)
            if text:
                recognized_keys.append(str(key))
                values.append(text)

    if exif_data:
        values.extend(
            text
            for tag in (305, 315, 33432)
            if (text := _as_text(exif_data.get(tag)))
        )
        created = _parse_exif_datetime(
            exif_data.get(_EXIF_DATETIME_ORIGINAL)
        ) or _parse_exif_datetime(exif_data.get(_EXIF_DATETIME_DIGITIZED))
        if created is not None:
            dates["creation"] = created.isoformat()
        modified = _parse_exif_datetime(exif_data.get(_EXIF_DATETIME))
        if modified is not None:
            dates["modification"] = modified.isoformat()

    return values, recognized_keys, dates


def _collect_pdf(data: bytes) -> tuple[list[str], list[str], dict[str, Any]]:
    import fitz

    values: list[str] = []
    keys: list[str] = []
    dates: dict[str, Any] = {}
    pdf = fitz.open(stream=data, filetype="pdf")
    try:
        metadata = pdf.metadata or {}
        for key, value in metadata.items():
            if key == "format" or value is None:
                continue
            text = _as_text(value)
            if not text:
                continue
            keys.append(str(key))
            if key in {"creationDate", "modDate", "creation_date", "mod_date"}:
                parsed = _parse_pdf_datetime(text)
                if parsed is not None:
                    if key in {"creationDate", "creation_date"}:
                        dates["creation"] = parsed.isoformat()
                    else:
                        dates["modification"] = parsed.isoformat()
            else:
                values.append(text)
        try:
            xmp = _as_text(pdf.get_xml_metadata())
            if xmp:
                values.append(xmp)
                keys.append("xmp")
        except Exception:  # noqa: BLE001
            pass
    finally:
        pdf.close()
    return values, keys, dates


def _extract_metadata(
    source: ImageSource,
) -> tuple[list[str], bool, dict[str, Any]]:
    if isinstance(source, Image.Image):
        values, keys, dates = _collect_raster(source)
        return values, bool(values or keys or dates), dates
    if isinstance(source, (str, Path)):
        data = Path(source).read_bytes()
    elif isinstance(source, (bytes, bytearray, memoryview)):
        data = bytes(source)
    else:
        raise TypeError("Unsupported image source; pass a PIL image, bytes or path.")

    if data.startswith(b"%PDF-"):
        values, keys, dates = _collect_pdf(data)
        return values, bool(values or keys or dates), dates
    with Image.open(io.BytesIO(data)) as opened:
        values, keys, dates = _collect_raster(opened)
        return values, bool(values or keys or dates), dates


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def analyze_metadata(
    source: ImageSource,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Check EXIF/PDF metadata for editing software or date mismatch."""

    cfg = indicator_config("metadata", config)
    values, metadata_present, dates = _extract_metadata(source)
    combined = "\n".join(values).lower()
    software_matches = [
        str(name)
        for name in cfg["editing_software"]
        if str(name).strip() and str(name).lower() in combined
    ]

    creation = _parse_iso(dates.get("creation"))
    modification = _parse_iso(dates.get("modification"))
    gap_hours: float | None = None
    date_mismatch = False
    if creation is not None and modification is not None:
        gap_hours = round(
            abs((modification - creation).total_seconds()) / 3600.0, 3
        )
        date_mismatch = gap_hours > float(cfg["creation_modification_gap_hours"])

    evidence: dict[str, Any] = {
        "metadata_present": metadata_present,
        "software_matches": software_matches,
        "creation_date": dates.get("creation"),
        "modification_date": dates.get("modification"),
        "date_gap_hours": gap_hours,
        "date_mismatch": date_mismatch,
    }

    if not metadata_present:
        return make_result(
            "metadata",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation=(
                "No EXIF or PDF metadata was found; stripped metadata alone "
                "is not treated as suspicious."
            ),
            evidence=evidence,
        )

    triggered = bool(software_matches or date_mismatch)
    if software_matches:
        strength = float(cfg["software_strength"])
        reasons = ["editing software named in metadata"]
    else:
        strength = 0.0
        reasons = []
    if date_mismatch:
        strength = max(strength, float(cfg["date_mismatch_strength"]))
        reasons.append(
            "creation and modification dates are "
            f"{gap_hours} hours apart"
        )

    if triggered:
        explanation = "Metadata indicates possible editing: " + "; ".join(reasons) + "."
        strength = min(1.0, strength)
    else:
        explanation = "Metadata shows no configured editing software or date mismatch."

    return make_result(
        "metadata",
        triggered=triggered,
        strength=strength,
        reliable=True,
        explanation=explanation,
        evidence=evidence,
    )
