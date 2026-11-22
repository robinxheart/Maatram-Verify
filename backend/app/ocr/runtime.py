from __future__ import annotations

import logging
import os
import shutil
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.ocr.types import OcrUnavailable

logger = logging.getLogger("maatram.ocr")


@dataclass(frozen=True, slots=True)
class TesseractInfo:
    command: str
    version: str
    traineddata: bool
    languages: tuple[str, ...] = ()
    tessdata_prefix: str | None = None


def _candidate_commands() -> list[Path]:
    """Path candidates, most explicit first. The per-user install is last so a
    system-wide install still wins when one exists."""

    settings = get_settings()
    candidates: list[Path] = []

    if settings.tesseract_cmd:
        candidates.append(Path(settings.tesseract_cmd))
    if os.environ.get("TESSERACT_CMD"):
        candidates.append(Path(os.environ["TESSERACT_CMD"]))

    on_path = shutil.which("tesseract")
    if on_path:
        candidates.append(Path(on_path))

    executable = "tesseract.exe" if os.name == "nt" else "tesseract"
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        candidates.append(Path(local_appdata) / "Programs" / "Tesseract-OCR" / executable)

    for key in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(key)
        if base:
            candidates.append(Path(base) / "Tesseract-OCR" / executable)

    return candidates


def _configure_tessdata_prefix() -> str | None:
    """Use TESSDATA_PREFIX from the environment or backend/.env when present.

    Exporting it makes the setting visible to pytesseract's tesseract
    subprocess even when the value came from .env rather than the process
    environment.
    """

    prefix = get_settings().tessdata_prefix or os.environ.get("TESSDATA_PREFIX")
    if prefix:
        os.environ["TESSDATA_PREFIX"] = prefix
        return prefix
    return None


def _resolve() -> TesseractInfo:
    import pytesseract

    prefix = _configure_tessdata_prefix()
    errors: list[str] = []
    for candidate in _candidate_commands():
        if not candidate or not candidate.is_file():
            continue
        pytesseract.pytesseract.tesseract_cmd = str(candidate)
        try:
            version = pytesseract.get_tesseract_version()
        except Exception as exc:  # noqa: BLE001 - a broken install should fall through
            errors.append(f"{candidate}: {exc}")
            continue
        try:
            languages = tuple(pytesseract.get_languages(config=""))
        except Exception as exc:  # noqa: BLE001 - the binary works; language data may not
            logger.warning("Could not list Tesseract languages at %s: %s", candidate, exc)
            languages = ()
        return TesseractInfo(
            command=str(candidate),
            version=str(version.public) if hasattr(version, "public") else str(version),
            traineddata="eng" in languages,
            languages=languages,
            tessdata_prefix=prefix,
        )

    detail = "; ".join(errors[:2])
    suffix = f" ({detail})" if detail else ""
    raise OcrUnavailable(
        "Tesseract is not available. Install it or set TESSERACT_CMD to the executable"
        f"{suffix}."
    )


@lru_cache(maxsize=1)
def tesseract_info() -> TesseractInfo:
    return _resolve()


@lru_cache(maxsize=1)
def log_tesseract_startup() -> None:
    """Log the detected Tesseract and its language inventory once per process."""

    try:
        info = tesseract_info()
    except OcrUnavailable as exc:
        logger.error("Tesseract startup check failed: %s", exc)
        return

    languages = ", ".join(info.languages) if info.languages else "none"
    logger.info(
        "Tesseract %s at %s (TESSDATA_PREFIX=%s); languages: %s",
        info.version,
        info.command,
        info.tessdata_prefix or "unset",
        languages,
    )
    if not info.traineddata:
        logger.error(
            "Tesseract has no English training data. Available languages: %s. "
            "Install the eng language pack.",
            languages,
        )


def ensure_available() -> TesseractInfo:
    info = tesseract_info()
    if not info.traineddata:
        raise OcrUnavailable(
            f"Tesseract at {info.command} has no English training data. "
            "Install the eng language pack."
        )
    return info


def tesseract_status() -> dict:
    try:
        info = tesseract_info()
    except OcrUnavailable as exc:
        return {
            "status": "unavailable",
            "available": False,
            "version": None,
            "languages": [],
            "error": str(exc),
        }

    error = None
    if info.traineddata:
        status = "ok"
    else:
        status = "missing_english_data"
        error = (
            f"Tesseract at {info.command} has no English training data. "
            "Install the eng language pack."
        )
    return {
        "status": status,
        "available": info.traineddata,
        "command": info.command,
        "version": info.version,
        "tessdata_prefix": info.tessdata_prefix,
        "traineddata": info.traineddata,
        "languages": list(info.languages),
        "error": error,
    }
