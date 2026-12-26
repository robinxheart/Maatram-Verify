"""Text consistency indicator over numeric mark OCR word boxes."""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from app.validators.authenticity.common import indicator_config, make_result


def _flatten_words(words_or_pages: Any) -> list[Any]:
    if words_or_pages is None:
        return []
    pages = (
        words_or_pages.pages
        if hasattr(words_or_pages, "pages")
        else words_or_pages
    )
    if hasattr(pages, "words"):
        pages = [pages]
    if isinstance(pages, (str, bytes, Mapping)):
        return []
    try:
        iterator: Iterable[Any] = iter(pages)
    except TypeError:
        return []
    words: list[Any] = []
    for item in iterator:
        if hasattr(item, "words"):
            words.extend(list(item.words))
        else:
            words.append(item)
    return words


def _word_geometry(word: Any) -> tuple[int, int, int, int, float, str] | None:
    try:
        left = int(round(float(word.left)))
        top = int(round(float(word.top)))
        width = int(round(float(word.width)))
        height = int(round(float(word.height)))
        confidence = float(getattr(word, "confidence", 100.0))
        text = str(getattr(word, "text", "") or "").strip()
    except (AttributeError, TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return left, top, width, height, confidence, text


def _group_rows(
    words: Sequence[dict[str, Any]], overlap_ratio: float
) -> list[list[dict[str, Any]]]:
    rows: list[list[dict[str, Any]]] = []
    for word in sorted(words, key=lambda item: (item["top"], item["left"])):
        placed = False
        for row in rows:
            row_top = min(item["top"] for item in row)
            row_bottom = max(item["bottom"] for item in row)
            overlap = max(
                0,
                min(word["bottom"], row_bottom)
                - max(word["top"], row_top),
            )
            minimum_height = min(word["height"], row_bottom - row_top)
            if minimum_height > 0 and overlap / minimum_height >= overlap_ratio:
                row.append(word)
                placed = True
                break
        if not placed:
            rows.append([word])
    return rows


def _group_columns(
    words: Sequence[dict[str, Any]], overlap_ratio: float
) -> list[list[dict[str, Any]]]:
    columns: list[dict[str, Any]] = []
    for word in sorted(words, key=lambda item: (item["left"], item["top"])):
        best_column: dict[str, Any] | None = None
        best_overlap = -1.0
        for column in columns:
            left = column["left_sum"] / column["count"]
            right = column["right_sum"] / column["count"]
            width = max(1.0, right - left)
            overlap = max(
                0.0,
                min(word["right"], right) - max(word["left"], left),
            )
            ratio = overlap / max(1.0, min(float(word["width"]), width))
            if ratio >= overlap_ratio and ratio > best_overlap:
                best_column = column
                best_overlap = ratio
        if best_column is None:
            columns.append(
                {
                    "left_sum": float(word["left"]),
                    "right_sum": float(word["right"]),
                    "count": 1,
                    "items": [word],
                }
            )
        else:
            best_column["left_sum"] += word["left"]
            best_column["right_sum"] += word["right"]
            best_column["count"] += 1
            best_column["items"].append(word)
    return [column["items"] for column in columns]


def analyze_text_consistency(
    words_or_pages: Any,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Flag inconsistent numeric mark cells within one OCR table column.

    Headings, labels and other non-numeric words never participate. Only
    numeric mark cells in the configured 0-100 range are grouped into columns
    and compared with a median/MAD scale plus pixel tolerance for OCR box
    noise. Accepts existing OCR word boxes (Word objects, OcrPage objects, an
    Extraction with ``.pages``, or lists of them). It never runs OCR itself.
    """

    cfg = indicator_config("text_consistency", config)
    min_confidence = float(cfg["min_word_confidence"])
    min_size = int(cfg["min_word_size"])
    pattern = re.compile(str(cfg["numeric_pattern"]))
    min_value = float(cfg["numeric_min"])
    max_value = float(cfg["numeric_max"])
    words: list[dict[str, Any]] = []
    for raw_word in _flatten_words(words_or_pages):
        geometry = _word_geometry(raw_word)
        if geometry is None:
            continue
        left, top, width, height, confidence, text = geometry
        if confidence < min_confidence:
            continue
        if width < min_size or height < min_size:
            continue
        if not pattern.match(text):
            continue
        try:
            value = float(text)
        except ValueError:
            continue
        if value < min_value or value > max_value:
            continue
        words.append(
            {
                "left": left,
                "top": top,
                "width": width,
                "height": height,
                "right": left + width,
                "bottom": top + height,
                "center_x": left + width / 2.0,
                "confidence": confidence,
                "text": text,
                "value": value,
            }
        )

    evidence: dict[str, Any] = {
        "words_analyzed": len(words),
        "numeric_cells": len(words),
        "rows": 0,
        "columns": 0,
        "qualified_columns": 0,
        "anomalies": [],
    }
    if len(words) < int(cfg["min_words"]):
        return make_result(
            "text_consistency",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation=(
                "Not enough numeric mark cells in the existing OCR word boxes "
                "to assess text consistency."
            ),
            evidence=evidence,
        )

    rows = _group_rows(words, float(cfg["row_overlap_ratio"]))
    for row_index, row in enumerate(rows):
        for word in row:
            word["row"] = row_index
    columns = _group_columns(words, float(cfg["column_overlap_ratio"]))
    min_column_words = int(cfg["min_column_words"])
    qualified = [
        column for column in columns if len(column) >= min_column_words
    ]
    evidence.update(
        {
            "rows": len(rows),
            "columns": len(columns),
            "qualified_columns": len(qualified),
        }
    )
    if not qualified:
        return make_result(
            "text_consistency",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation=(
                "No numeric mark column has enough cells (minimum "
                f"{min_column_words}) for a reliable text consistency check."
            ),
            evidence=evidence,
        )

    height_threshold = float(cfg["height_ratio_threshold"])
    baseline_threshold = float(cfg["baseline_ratio_threshold"])
    skew_threshold = float(cfg["column_skew_ratio_threshold"])
    height_tolerance_px = float(cfg["height_tolerance_px"])
    height_relative_tolerance = float(cfg["height_relative_tolerance"])
    baseline_tolerance_px = float(cfg["baseline_tolerance_px"])
    skew_tolerance_px = float(cfg["column_skew_tolerance_px"])
    anomalies: list[dict[str, Any]] = []

    for column in qualified:
        heights = np.asarray(
            [word["height"] for word in column], dtype=np.float64
        )
        widths = np.asarray(
            [word["width"] for word in column], dtype=np.float64
        )
        lefts = np.asarray(
            [word["left"] for word in column], dtype=np.float64
        )
        rights = np.asarray(
            [word["right"] for word in column], dtype=np.float64
        )
        centers = np.asarray(
            [word["center_x"] for word in column], dtype=np.float64
        )
        bottoms = np.asarray(
            [word["bottom"] for word in column], dtype=np.float64
        )

        median_height = max(1.0, float(np.median(heights)))
        median_width = max(1.0, float(np.median(widths)))
        median_left = float(np.median(lefts))
        median_right = float(np.median(rights))
        median_center = float(np.median(centers))
        height_mad = float(np.median(np.abs(heights - median_height)))

        # A table column's numeric cells sit on evenly spaced rows. Estimate
        # that row grid robustly (median spacing and median offset) so the
        # top and bottom rows of a clean table are never treated as outliers.
        order = np.argsort(bottoms)
        sorted_bottoms = bottoms[order]
        if len(sorted_bottoms) >= 2:
            spacing = float(np.median(np.diff(sorted_bottoms)))
        else:
            spacing = 0.0
        row_indices = np.arange(len(sorted_bottoms), dtype=np.float64)
        offsets = sorted_bottoms - row_indices * spacing
        grid_offset = float(np.median(offsets))
        expected_bottoms = np.empty_like(bottoms)
        expected_bottoms[order] = grid_offset + row_indices * spacing
        baseline_residuals = bottoms - expected_bottoms
        baseline_mad = float(np.median(np.abs(baseline_residuals)))

        height_scale = max(
            height_tolerance_px,
            1.4826 * height_mad,
            median_height * height_relative_tolerance,
        )
        baseline_scale = max(
            baseline_tolerance_px,
            1.4826 * baseline_mad,
            median_height * baseline_threshold,
        )
        skew_deviations = np.minimum(
            np.minimum(
                np.abs(lefts - median_left),
                np.abs(centers - median_center),
            ),
            np.abs(rights - median_right),
        )
        skew_mad = float(np.median(skew_deviations))
        skew_scale = max(
            skew_tolerance_px,
            1.4826 * skew_mad,
            median_width * skew_threshold,
        )

        for index, word in enumerate(column):
            box = [
                word["left"],
                word["top"],
                word["width"],
                word["height"],
            ]
            height_ratio = max(
                word["height"] / median_height,
                median_height / word["height"],
            )
            if (
                height_ratio > height_threshold
                and abs(float(heights[index]) - median_height) > height_scale
            ):
                anomalies.append(
                    {
                        "kind": "height",
                        "box": box,
                        "ratio": round(height_ratio, 4),
                        "excess": height_ratio / height_threshold - 1.0,
                    }
                )
            skew_deviation = float(skew_deviations[index])
            skew_ratio = skew_deviation / median_width
            if skew_ratio > skew_threshold and skew_deviation > skew_scale:
                anomalies.append(
                    {
                        "kind": "column_skew",
                        "box": box,
                        "ratio": round(skew_ratio, 4),
                        "excess": skew_ratio / skew_threshold - 1.0,
                    }
                )
            bottom_deviation = abs(float(baseline_residuals[index]))
            baseline_ratio = bottom_deviation / median_height
            if (
                baseline_ratio > baseline_threshold
                and bottom_deviation > baseline_scale
            ):
                anomalies.append(
                    {
                        "kind": "baseline",
                        "box": box,
                        "ratio": round(baseline_ratio, 4),
                        "excess": baseline_ratio / baseline_threshold - 1.0,
                    }
                )

    evidence["anomalies"] = anomalies[:20]
    if not anomalies:
        return make_result(
            "text_consistency",
            triggered=False,
            strength=0.0,
            reliable=True,
            explanation=(
                "Numeric mark cells are geometrically consistent within their "
                "table columns."
            ),
            evidence=evidence,
        )

    max_excess = max(float(item["excess"]) for item in anomalies)
    strength = float(
        np.clip(max_excess / float(cfg["strength_scale"]), 0.0, 1.0)
    )
    return make_result(
        "text_consistency",
        triggered=True,
        strength=strength,
        reliable=True,
        explanation=(
            "Numeric mark cells show inconsistent height, baseline or "
            "alignment within a table column, suggesting an edited entry."
        ),
        evidence=evidence,
    )
