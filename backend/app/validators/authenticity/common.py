"""Shared helpers for the deterministic authenticity indicators."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Mapping

import cv2
import numpy as np
from PIL import Image, ImageOps

from app.core.config import rules

RESULT_KEYS = (
    "name",
    "triggered",
    "strength",
    "reliable",
    "explanation",
    "evidence",
)

ImageSource = Image.Image | bytes | bytearray | memoryview | str | Path


class ImageLimitError(ValueError):
    """Raised when a source exceeds the configured analysis pixel cap."""


def make_result(
    name: str,
    *,
    triggered: bool,
    strength: float,
    reliable: bool,
    explanation: str,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    """Return the fixed indicator shape, never accusing from an unreliable read."""

    reliable = bool(reliable)
    triggered = bool(triggered) and reliable
    value = 0.0 if not triggered else float(np.clip(strength, 0.0, 1.0))
    return {
        "name": name,
        "triggered": triggered,
        "strength": round(value, 4),
        "reliable": reliable,
        "explanation": explanation,
        "evidence": evidence,
    }


def indicator_config(
    section: str, override: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    config = dict(rules()["authenticity"][section])
    if override:
        config.update(override)
    return config


def quality_config(override: Mapping[str, Any] | None = None) -> dict[str, Any]:
    config = dict(rules()["authenticity"]["quality"])
    if override:
        nested = override.get("quality")
        if isinstance(nested, Mapping):
            config.update(nested)
        for key in list(config):
            if key in override:
                config[key] = override[key]
    return config


def max_dimension() -> int:
    return int(rules()["authenticity"]["max_dimension"])


def max_pixels() -> int:
    return int(rules()["authenticity"]["max_pixels"])


def _check_pixel_limit(width: int, height: int) -> None:
    limit = max_pixels()
    pixels = int(width) * int(height)
    if limit > 0 and pixels > limit:
        raise ImageLimitError(
            f"image has {pixels} pixels, above the configured analysis "
            f"limit of {limit}"
        )


def _jpeg_quant_mean(quantization: Mapping[int, Any] | None) -> float | None:
    if not quantization:
        return None
    table = quantization.get(0)
    if table is None:
        table = next(iter(quantization.values()), None)
    if table is None:
        return None
    array = np.asarray(table, dtype=np.float32).reshape(-1)
    if array.size == 0:
        return None
    return round(float(array.mean()), 3)


def _pdf_first_page(data: bytes, limit: int) -> Image.Image:
    import fitz

    pdf = fitz.open(stream=data, filetype="pdf")
    try:
        if pdf.page_count < 1:
            raise ValueError("The PDF has no pages.")
        page = pdf.load_page(0)
        longest = max(float(page.rect.width), float(page.rect.height), 1.0)
        scale = min(1.0, limit / longest)
        pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        return Image.frombytes(
            "RGB", (pixmap.width, pixmap.height), pixmap.samples
        )
    finally:
        pdf.close()


def _decode_image(data: bytes) -> tuple[Image.Image, dict[str, Any]]:
    if data.startswith(b"%PDF-"):
        image = _pdf_first_page(data, max_dimension())
        return image, {
            "format": "PDF",
            "original_size": image.size,
            "jpeg_luma_quant_mean": None,
        }
    with Image.open(io.BytesIO(data)) as opened:
        image_format = str(opened.format or "").upper()
        _check_pixel_limit(opened.width, opened.height)
        quantization = opened.quantization if image_format == "JPEG" else None
        quant_mean = _jpeg_quant_mean(quantization)
        opened.load()
        image = ImageOps.exif_transpose(opened).convert("RGB")
    return image, {
        "format": image_format,
        "original_size": image.size,
        "jpeg_luma_quant_mean": quant_mean,
    }


def load_rgb(source: ImageSource) -> tuple[Image.Image, dict[str, Any]]:
    """Decode one page and downscale it so the long side is at most max_dimension."""

    if isinstance(source, Image.Image):
        image_format = str(getattr(source, "format", "") or "").upper()
        _check_pixel_limit(source.width, source.height)
        quantization = getattr(source, "quantization", None)
        meta = {
            "format": image_format,
            "original_size": source.size,
            "jpeg_luma_quant_mean": (
                _jpeg_quant_mean(quantization) if image_format == "JPEG" else None
            ),
        }
        image = ImageOps.exif_transpose(source).convert("RGB")
    elif isinstance(source, (str, Path)):
        image, meta = _decode_image(Path(source).read_bytes())
    elif isinstance(source, (bytes, bytearray, memoryview)):
        image, meta = _decode_image(bytes(source))
    else:
        raise TypeError("Unsupported image source; pass a PIL image, bytes or path.")

    _check_pixel_limit(image.width, image.height)
    limit = max_dimension()
    if max(image.size) > limit:
        ratio = limit / max(image.size)
        target = (
            max(1, int(round(image.width * ratio))),
            max(1, int(round(image.height * ratio))),
        )
        image = image.resize(target, Image.Resampling.LANCZOS)
    meta["analysis_size"] = image.size
    return image, meta


def blockiness_score(gray: np.ndarray, block_size: int) -> float:
    """Boundary-vs-interior gradient ratio; elevated by JPEG block artifacts."""

    image = np.asarray(gray, dtype=np.float32)
    if image.shape[0] <= block_size or image.shape[1] <= block_size:
        return 1.0
    dx = np.abs(np.diff(image, axis=1))
    dy = np.abs(np.diff(image, axis=0))

    x_mask = np.zeros(dx.shape[1], dtype=bool)
    x_mask[block_size - 1 :: block_size] = True
    y_mask = np.zeros(dy.shape[0], dtype=bool)
    y_mask[block_size - 1 :: block_size] = True

    boundary_values = np.concatenate(
        (dx[:, x_mask].reshape(-1), dy[y_mask, :].reshape(-1))
    )
    interior_values = np.concatenate(
        (dx[:, ~x_mask].reshape(-1), dy[~y_mask, :].reshape(-1))
    )
    if boundary_values.size == 0 or interior_values.size == 0:
        return 1.0
    boundary = float(boundary_values.mean())
    interior = float(interior_values.mean())
    return round(boundary / (interior + 1e-6), 4)


def assess_quality(
    gray: np.ndarray,
    source_meta: Mapping[str, Any],
    image_quality: Mapping[str, Any],
) -> dict[str, Any]:
    """Shared low-quality / heavy-recompression reliability gate."""

    height, width = gray.shape[:2]
    gray_float = gray.astype(np.float32)
    sharpness = float(cv2.Laplacian(gray_float, cv2.CV_32F).var())
    contrast = float(gray_float.std())
    blockiness = blockiness_score(gray, int(image_quality["blockiness_block"]))
    quant_mean = source_meta.get("jpeg_luma_quant_mean")

    reasons: list[str] = []
    if min(height, width) < int(image_quality["min_dimension"]):
        reasons.append("image is too small for a reliable pixel analysis")
    if sharpness < float(image_quality["min_sharpness"]):
        reasons.append("image is too blurred or low quality for a reliable analysis")
    if contrast < float(image_quality["min_contrast"]):
        reasons.append("image is too flat or low quality for a reliable analysis")
    if quant_mean is not None and float(quant_mean) > float(
        image_quality["max_reliable_jpeg_luma_quant_mean"]
    ):
        reasons.append("image looks heavily JPEG recompressed")
    if blockiness > float(image_quality["max_blockiness"]):
        reasons.append("image shows strong recompression block artifacts")

    metrics = {
        "width": int(width),
        "height": int(height),
        "format": source_meta.get("format") or None,
        "sharpness": round(sharpness, 3),
        "contrast": round(contrast, 3),
        "blockiness": blockiness,
        "jpeg_luma_quant_mean": quant_mean,
    }
    return {"reliable": not reasons, "reasons": reasons, "metrics": metrics}


def jpeg_recompression_error(gray: np.ndarray, quality: int) -> np.ndarray:
    """Absolute pixel error after re-encoding the grayscale image as JPEG."""

    original = np.asarray(gray, dtype=np.uint8)
    image = Image.fromarray(original)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=int(quality))
    buffer.seek(0)
    with Image.open(buffer) as decoded:
        recompressed = np.asarray(decoded.convert("L"), dtype=np.float32)
    return np.abs(original.astype(np.float32) - recompressed)
