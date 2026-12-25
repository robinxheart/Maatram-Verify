"""Noise consistency indicator across image tiles."""

from __future__ import annotations

from typing import Any, Mapping

import cv2
import numpy as np

from app.validators.authenticity.common import (
    ImageSource,
    assess_quality,
    indicator_config,
    load_rgb,
    make_result,
    quality_config,
)


def _tile_bounds(size: int, parts: int, index: int) -> tuple[int, int]:
    return (index * size) // parts, ((index + 1) * size) // parts


def analyze_noise_inconsistency(
    source: ImageSource,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare high-frequency noise statistics across image tiles."""

    cfg = indicator_config("noise_inconsistency", config)
    image, source_meta = load_rgb(source)
    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
    assessment = assess_quality(gray, source_meta, quality_config(config))
    evidence: dict[str, Any] = {"quality": assessment["metrics"]}

    if not assessment["reliable"]:
        return make_result(
            "noise_inconsistency",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation=(
                "Noise consistency skipped because the image is too low "
                "quality or heavily recompressed: "
                + "; ".join(assessment["reasons"])
                + "."
            ),
            evidence=evidence,
        )

    height, width = gray.shape[:2]
    rows = int(cfg["grid_rows"])
    cols = int(cfg["grid_cols"])
    if rows < 1 or cols < 1:
        return make_result(
            "noise_inconsistency",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation="Noise consistency skipped because the grid is empty.",
            evidence=evidence,
        )

    gray_float = gray.astype(np.float32)
    blurred = cv2.GaussianBlur(gray_float, (0, 0), float(cfg["blur_sigma"]))
    residual = gray_float - blurred
    tiles: list[dict[str, Any]] = []
    min_contrast = float(cfg["min_tile_contrast"])
    for row in range(rows):
        y0, y1 = _tile_bounds(height, rows, row)
        for col in range(cols):
            x0, x1 = _tile_bounds(width, cols, col)
            if y1 <= y0 or x1 <= x0:
                continue
            tile_gray = gray_float[y0:y1, x0:x1]
            contrast = float(tile_gray.std())
            if contrast < min_contrast:
                continue
            tiles.append(
                {
                    "row": row,
                    "col": col,
                    "box": [x0, y0, x1 - x0, y1 - y0],
                    "noise": float(residual[y0:y1, x0:x1].std()),
                    "contrast": contrast,
                }
            )

    if len(tiles) < int(cfg["min_valid_tiles"]):
        evidence["valid_tiles"] = len(tiles)
        return make_result(
            "noise_inconsistency",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation=(
                "Not enough textured tiles to compare noise reliably."
            ),
            evidence=evidence,
        )

    noises = np.asarray([tile["noise"] for tile in tiles], dtype=np.float64)
    median_noise = float(np.median(noises))
    min_signal = float(cfg["min_noise_signal"])
    if median_noise < min_signal:
        evidence.update(
            {
                "valid_tiles": len(tiles),
                "median_tile_noise": round(median_noise, 4),
            }
        )
        return make_result(
            "noise_inconsistency",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation="Too little noise signal to compare regions reliably.",
            evidence=evidence,
        )

    mad = float(np.median(np.abs(noises - median_noise)))
    scale = max(float(cfg["mad_floor"]), 1.4826 * mad)
    safe_median = max(median_noise, min_signal)
    outlier_tiles: list[dict[str, Any]] = []
    max_ratio = 0.0
    for tile in tiles:
        noise = float(tile["noise"])
        safe_noise = max(noise, 1e-6)
        ratio = max(safe_noise / safe_median, safe_median / safe_noise)
        z_score = abs(noise - median_noise) / scale
        if ratio > max_ratio:
            max_ratio = ratio
        if ratio >= float(cfg["mismatch_ratio"]) and z_score >= float(
            cfg["z_threshold"]
        ):
            outlier_tiles.append(
                {
                    "box": tile["box"],
                    "noise": round(noise, 4),
                    "ratio": round(ratio, 4),
                    "z": round(z_score, 4),
                }
            )

    outlier_fraction = len(outlier_tiles) / len(tiles)
    localized = len(outlier_tiles) >= int(cfg["min_outlier_tiles"]) and (
        outlier_fraction <= float(cfg["max_outlier_fraction"])
    )
    evidence.update(
        {
            "valid_tiles": len(tiles),
            "median_tile_noise": round(median_noise, 4),
            "mad": round(mad, 4),
            "outlier_tiles": outlier_tiles,
            "outlier_fraction": round(outlier_fraction, 4),
            "max_ratio": round(max_ratio, 4),
        }
    )
    if not localized:
        return make_result(
            "noise_inconsistency",
            triggered=False,
            strength=0.0,
            reliable=True,
            explanation=(
                "Tile noise levels are broadly consistent, with no localized "
                "noise mismatch."
            ),
            evidence=evidence,
        )

    max_outlier_ratio = max(float(tile["ratio"]) for tile in outlier_tiles)
    excess = max_outlier_ratio / float(cfg["mismatch_ratio"]) - 1.0
    strength = float(
        np.clip(excess / float(cfg["strength_scale"]), 0.0, 1.0)
    )
    return make_result(
        "noise_inconsistency",
        triggered=True,
        strength=strength,
        reliable=True,
        explanation=(
            "One or more tiles have noise statistics that differ from the "
            "rest of the image."
        ),
        evidence=evidence,
    )
