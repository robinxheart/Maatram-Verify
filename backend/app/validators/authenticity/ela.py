"""Error Level Analysis indicator using JPEG recompression block statistics."""

from __future__ import annotations

from typing import Any, Mapping

import cv2
import numpy as np

from app.validators.authenticity.common import (
    ImageSource,
    assess_quality,
    indicator_config,
    jpeg_recompression_error,
    load_rgb,
    make_result,
    quality_config,
)


def analyze_ela(
    source: ImageSource,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Find a localized region with a different JPEG recompression error level."""

    cfg = indicator_config("ela", config)
    image, source_meta = load_rgb(source)
    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
    assessment = assess_quality(gray, source_meta, quality_config(config))
    evidence: dict[str, Any] = {"quality": assessment["metrics"]}

    if not assessment["reliable"]:
        return make_result(
            "ela",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation=(
                "ELA skipped because the image is too low quality or heavily "
                "recompressed: " + "; ".join(assessment["reasons"]) + "."
            ),
            evidence=evidence,
        )

    block_size = int(cfg["block_size"])
    error = jpeg_recompression_error(gray, int(cfg["jpeg_quality"]))
    height, width = error.shape
    rows = height // block_size
    cols = width // block_size
    if rows == 0 or cols == 0:
        return make_result(
            "ela",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation="ELA skipped because the image is smaller than one block.",
            evidence=evidence,
        )

    blocks = error[: rows * block_size, : cols * block_size].reshape(
        rows, block_size, cols, block_size
    )
    block_errors = blocks.mean(axis=(1, 3)).reshape(-1).astype(np.float64)
    median_error = float(np.median(block_errors))
    mad = float(np.median(np.abs(block_errors - median_error)))
    scale = max(float(cfg["mad_floor"]), 1.4826 * mad)
    deviation = np.abs(block_errors - median_error)
    z_scores = deviation / scale
    min_z = float(cfg["min_region_z"])
    outliers = (deviation >= float(cfg["min_block_deviation"])) & (
        z_scores >= min_z
    )
    outlier_count = int(outliers.sum())
    outlier_fraction = outlier_count / max(1, block_errors.size)
    max_z = float(z_scores[outliers].max()) if outlier_count else 0.0

    localized = outlier_count >= int(cfg["min_outlier_blocks"]) and (
        outlier_fraction <= float(cfg["max_outlier_fraction"])
    )
    evidence.update(
        {
            "block_size": block_size,
            "blocks": int(block_errors.size),
            "median_block_error": round(median_error, 4),
            "mad": round(mad, 4),
            "outlier_blocks": outlier_count,
            "outlier_fraction": round(outlier_fraction, 4),
            "max_z": round(max_z, 4),
        }
    )
    if not localized:
        if outlier_count and outlier_fraction > float(
            cfg["max_outlier_fraction"]
        ):
            explanation = (
                "ELA found diffuse error variation rather than a localized "
                "edited region."
            )
        else:
            explanation = "ELA found no localized region with unusual recompression error."
        return make_result(
            "ela",
            triggered=False,
            strength=0.0,
            reliable=True,
            explanation=explanation,
            evidence=evidence,
        )

    excess = max_z / min_z - 1.0
    strength = float(
        np.clip(excess / float(cfg["strength_scale"]), 0.0, 1.0)
    )
    return make_result(
        "ela",
        triggered=True,
        strength=strength,
        reliable=True,
        explanation=(
            "ELA found localized recompression error blocks that differ from "
            "the rest of the image."
        ),
        evidence=evidence,
    )
