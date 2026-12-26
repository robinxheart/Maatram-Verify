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
    """Find a localized region with a different JPEG recompression error level.

    Blocks touching strong text/line edges are ignored, remaining blocks are
    compared against the document's own median/MAD baseline, and flat,
    synthetic-looking or heavily recompressed inputs are marked unreliable.
    """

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

    cropped_height = rows * block_size
    cropped_width = cols * block_size
    blocks = error[:cropped_height, :cropped_width].reshape(
        rows, block_size, cols, block_size
    )
    block_errors = blocks.mean(axis=(1, 3)).reshape(-1).astype(np.float64)
    gray_cropped = gray[:cropped_height, :cropped_width].astype(np.float32)
    gray_blocks = gray_cropped.reshape(rows, block_size, cols, block_size)
    block_std = gray_blocks.std(axis=(1, 3)).reshape(-1)

    edges = cv2.Canny(
        gray,
        float(cfg["edge_canny_low"]),
        float(cfg["edge_canny_high"]),
    )
    dilate_px = int(cfg["edge_dilate_px"])
    if dilate_px > 0:
        kernel_size = 2 * dilate_px + 1
        kernel = np.ones((kernel_size, kernel_size), dtype=np.uint8)
        edges = cv2.dilate(edges, kernel, iterations=1)
    edge_fractions = (
        edges[:cropped_height, :cropped_width]
        .reshape(rows, block_size, cols, block_size)
        .mean(axis=(1, 3))
        .reshape(-1)
        / 255.0
    )
    edge_mask = edge_fractions > float(cfg["max_edge_block_fraction"])
    non_edge = ~edge_mask
    non_edge_count = int(non_edge.sum())
    total_blocks = int(block_errors.size)
    edge_blocks_ignored = total_blocks - non_edge_count

    texture_floor = float(cfg["texture_block_std_floor"])
    textured_non_edge = int(((block_std >= texture_floor) & non_edge).sum())
    textured_fraction = (
        float(textured_non_edge) / float(non_edge_count) if non_edge_count else 0.0
    )

    flat_tolerance = int(cfg["flat_median_tolerance"])
    median_intensity = float(np.median(gray))
    flat_pixel_fraction = float(
        np.mean(np.abs(gray.astype(np.float32) - median_intensity) <= flat_tolerance)
    )

    evidence.update(
        {
            "block_size": block_size,
            "blocks": total_blocks,
            "blocks_analyzed": non_edge_count,
            "edge_blocks_ignored": edge_blocks_ignored,
            "textured_block_fraction": round(textured_fraction, 4),
            "flat_pixel_fraction": round(flat_pixel_fraction, 4),
        }
    )

    unreliable_reasons: list[str] = []
    if non_edge_count < int(cfg["min_non_edge_blocks"]):
        unreliable_reasons.append(
            "too few non-edge blocks remain after masking text and lines"
        )
    if flat_pixel_fraction > float(cfg["max_flat_pixel_fraction"]):
        unreliable_reasons.append(
            "image is mostly flat paper-like pixels (synthetic-looking render)"
        )
    if textured_fraction < float(cfg["min_textured_block_fraction"]):
        unreliable_reasons.append(
            "too little non-edge photographic texture for a reliable ELA"
        )

    if unreliable_reasons:
        return make_result(
            "ela",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation=(
                "ELA marked unreliable because the image is flat, "
                "synthetic-looking or lacks usable texture: "
                + "; ".join(unreliable_reasons)
                + "."
            ),
            evidence=evidence,
        )

    baseline_errors = block_errors[non_edge]
    median_error = float(np.median(baseline_errors))
    mad = float(np.median(np.abs(baseline_errors - median_error)))
    evidence.update(
        {
            "median_block_error": round(median_error, 4),
            "mad": round(mad, 4),
        }
    )
    if mad < float(cfg["min_baseline_mad"]):
        evidence["baseline_too_uniform"] = True
        return make_result(
            "ela",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation=(
                "ELA marked unreliable because the recompression error "
                "baseline is too uniform (flat or synthetic-looking image)."
            ),
            evidence=evidence,
        )

    scale = max(float(cfg["mad_floor"]), 1.4826 * mad)
    deviation = np.abs(baseline_errors - median_error)
    z_scores = deviation / scale
    min_z = float(cfg["min_region_z"])
    outliers = (deviation >= float(cfg["min_block_deviation"])) & (
        z_scores >= min_z
    )
    outlier_count = int(outliers.sum())
    outlier_fraction = outlier_count / max(1, non_edge_count)
    max_z = float(z_scores[outliers].max()) if outlier_count else 0.0

    localized = outlier_count >= int(cfg["min_outlier_blocks"]) and (
        outlier_fraction <= float(cfg["max_outlier_fraction"])
    )
    evidence.update(
        {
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
            "ELA found localized non-edge recompression error blocks that "
            "differ from the document's own baseline."
        ),
        evidence=evidence,
    )
