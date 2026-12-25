"""Photo manipulation indicator: face-region ELA and sharpness mismatch."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Mapping

import cv2
import numpy as np
from PIL import Image

from app.core.config import rules
from app.validators.authenticity.common import (
    ImageSource,
    assess_quality,
    indicator_config,
    jpeg_recompression_error,
    load_rgb,
    make_result,
    quality_config,
)

FaceBox = tuple[int, int, int, int]
FaceDetector = Callable[[Image.Image, dict[str, Any]], Sequence[FaceBox] | None]


def _clip_box(
    box: Sequence[float], width: int, height: int
) -> FaceBox | None:
    try:
        x, y, box_width, box_height = (float(value) for value in box[:4])
    except (TypeError, ValueError):
        return None
    left = max(0, int(round(x)))
    top = max(0, int(round(y)))
    right = min(width, int(round(x + box_width)))
    bottom = min(height, int(round(y + box_height)))
    if right <= left or bottom <= top:
        return None
    return left, top, right - left, bottom - top


def _expand_box(
    box: FaceBox, ratio: float, width: int, height: int
) -> tuple[int, int, int, int]:
    left, top, box_width, box_height = box
    margin_x = int(round(box_width * ratio))
    margin_y = int(round(box_height * ratio))
    x0 = max(0, left - margin_x)
    y0 = max(0, top - margin_y)
    x1 = min(width, left + box_width + margin_x)
    y1 = min(height, top + box_height + margin_y)
    return x0, y0, x1, y1


def _default_detector(
    image: Image.Image, photo_config: dict[str, Any]
) -> Sequence[FaceBox] | None:
    from app.validators.photo import detect_faces

    return detect_faces(image, photo_config)


def _mismatch_component(ratio: float, threshold: float) -> float:
    if threshold <= 1.0:
        return 0.0
    return max(0.0, (ratio - 1.0) / (threshold - 1.0))


def analyze_photo_manipulation(
    source: ImageSource,
    *,
    face_box: Sequence[float] | None = None,
    face_detector: FaceDetector | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare ELA error and sharpness around a face with the rest of a photo."""

    cfg = indicator_config("photo_manipulation", config)
    image, source_meta = load_rgb(source)
    rgb = np.asarray(image)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    assessment = assess_quality(gray, source_meta, quality_config(config))
    evidence: dict[str, Any] = {"quality": assessment["metrics"]}

    if not assessment["reliable"]:
        return make_result(
            "photo_manipulation",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation=(
                "Photo manipulation analysis skipped because the image is too "
                "low quality or heavily recompressed: "
                + "; ".join(assessment["reasons"])
                + "."
            ),
            evidence=evidence,
        )

    height, width = gray.shape[:2]
    if face_box is not None:
        raw_boxes: Sequence[Sequence[float]] | None = [face_box]
    else:
        detector = face_detector or _default_detector
        raw_boxes = detector(image, dict(rules().get("photo", {})))
    if raw_boxes is None:
        return make_result(
            "photo_manipulation",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation="Face detector is unavailable, so face-region analysis cannot be trusted.",
            evidence=evidence,
        )

    boxes = [
        clipped
        for raw in raw_boxes
        if (clipped := _clip_box(raw, width, height)) is not None
    ]
    if not boxes:
        return make_result(
            "photo_manipulation",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation="No usable face region was detected for analysis.",
            evidence=evidence,
        )

    face = max(boxes, key=lambda box: box[2] * box[3])
    face_x, face_y, face_width, face_height = face
    total_pixels = width * height
    face_area_fraction = (face_width * face_height) / float(total_pixels)
    min_face_dimension = int(cfg["min_face_dimension"])
    evidence["detected_face_box"] = list(face)
    evidence["face_area_fraction"] = round(face_area_fraction, 4)
    if (
        face_width < min_face_dimension
        or face_height < min_face_dimension
        or face_area_fraction < float(cfg["min_face_area_fraction"])
    ):
        return make_result(
            "photo_manipulation",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation="The detected face is too small for reliable ELA and sharpness comparison.",
            evidence=evidence,
        )

    x0, y0, x1, y1 = _expand_box(
        face, float(cfg["face_margin_ratio"]), width, height
    )
    face_pixels = (x1 - x0) * (y1 - y0)
    rest_pixels = total_pixels - face_pixels
    if face_pixels <= 0 or rest_pixels < int(cfg["min_rest_pixels"]):
        return make_result(
            "photo_manipulation",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation="Not enough pixels outside the face region for comparison.",
            evidence=evidence,
        )

    error = jpeg_recompression_error(gray, int(cfg["jpeg_quality"]))
    error_total = float(error.sum())
    face_error_sum = float(error[y0:y1, x0:x1].sum())
    face_ela = face_error_sum / face_pixels
    rest_ela = (error_total - face_error_sum) / rest_pixels

    gray_float = gray.astype(np.float32)
    laplacian = cv2.Laplacian(gray_float, cv2.CV_32F)
    laplacian_sq = (laplacian * laplacian).astype(np.float64)
    sharp_total = float(laplacian_sq.sum())
    face_sharp_sum = float(laplacian_sq[y0:y1, x0:x1].sum())
    face_sharpness = face_sharp_sum / face_pixels
    rest_sharpness = (sharp_total - face_sharp_sum) / rest_pixels

    ela_floor = float(cfg["ela_noise_floor"])
    sharp_floor = float(cfg["sharpness_floor"])
    ela_ratio = max(face_ela, rest_ela) / max(
        min(face_ela, rest_ela), ela_floor
    )
    sharpness_ratio = max(face_sharpness, rest_sharpness) / max(
        min(face_sharpness, rest_sharpness), sharp_floor
    )
    ela_component = _mismatch_component(
        ela_ratio, float(cfg["ela_ratio_threshold"])
    )
    sharpness_component = _mismatch_component(
        sharpness_ratio, float(cfg["sharpness_ratio_threshold"])
    )
    score = (
        float(cfg["ela_weight"]) * ela_component
        + float(cfg["sharpness_weight"]) * sharpness_component
    )
    trigger_score = float(cfg["trigger_score"])
    normalized = score / trigger_score if trigger_score > 0 else 0.0
    triggered = normalized >= 1.0
    strength = float(
        np.clip(
            normalized / float(cfg["strength_scale"]), 0.0, 1.0
        )
    )
    evidence.update(
        {
            "analysis_face_box": [x0, y0, x1 - x0, y1 - y0],
            "face_pixels": face_pixels,
            "rest_pixels": rest_pixels,
            "face_ela": round(face_ela, 4),
            "rest_ela": round(rest_ela, 4),
            "ela_ratio": round(ela_ratio, 4),
            "face_sharpness": round(face_sharpness, 4),
            "rest_sharpness": round(rest_sharpness, 4),
            "sharpness_ratio": round(sharpness_ratio, 4),
            "ela_component": round(ela_component, 4),
            "sharpness_component": round(sharpness_component, 4),
            "manipulation_score": round(score, 4),
        }
    )

    if not triggered:
        return make_result(
            "photo_manipulation",
            triggered=False,
            strength=0.0,
            reliable=True,
            explanation=(
                "Face-region ELA and sharpness are consistent with the rest "
                "of the photo."
            ),
            evidence=evidence,
        )

    return make_result(
        "photo_manipulation",
        triggered=True,
        strength=strength,
        reliable=True,
        explanation=(
            "Face region differs from the rest of the photo in ELA error "
            "level and/or sharpness, suggesting possible manipulation."
        ),
        evidence=evidence,
    )
