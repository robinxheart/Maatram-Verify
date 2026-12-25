"""Copy-move indicator using ORB keypoint matching inside one image."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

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


def _bbox(points: Sequence[tuple[float, float]]) -> tuple[int, int, int, int]:
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    left = int(round(min(xs)))
    top = int(round(min(ys)))
    right = int(round(max(xs)))
    bottom = int(round(max(ys)))
    return left, top, max(0, right - left), max(0, bottom - top)


def _region_is_plausible(
    box: tuple[int, int, int, int],
    width: int,
    height: int,
    cfg: Mapping[str, Any],
) -> tuple[bool, float]:
    box_width, box_height = box[2], box[3]
    min_side = float(cfg["min_region_side_fraction"])
    if box_width < min_side * width or box_height < min_side * height:
        return False, 0.0
    area_fraction = (box_width * box_height) / float(width * height)
    if area_fraction < float(cfg["min_region_area_fraction"]):
        return False, area_fraction
    if area_fraction > float(cfg["max_region_area_fraction"]):
        return False, area_fraction
    return True, area_fraction


def analyze_copy_move(
    source: ImageSource,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Find duplicated image regions from consistent ORB displacement vectors."""

    cfg = indicator_config("copy_move", config)
    image, source_meta = load_rgb(source)
    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
    assessment = assess_quality(gray, source_meta, quality_config(config))
    evidence: dict[str, Any] = {"quality": assessment["metrics"]}

    if not assessment["reliable"]:
        return make_result(
            "copy_move",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation=(
                "Copy-move analysis skipped because the image is too low "
                "quality or heavily recompressed: "
                + "; ".join(assessment["reasons"])
                + "."
            ),
            evidence=evidence,
        )

    orb = cv2.ORB_create(nfeatures=int(cfg["orb_features"]))
    keypoints, descriptors = orb.detectAndCompute(gray, None)
    keypoint_count = len(keypoints)
    descriptor_count = 0 if descriptors is None else int(len(descriptors))
    evidence.update(
        {"keypoints": keypoint_count, "descriptors": descriptor_count}
    )
    if (
        keypoints is None
        or descriptors is None
        or descriptor_count < int(cfg["min_keypoints"])
    ):
        return make_result(
            "copy_move",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation="Not enough distinct visual features for reliable copy-move analysis.",
            evidence=evidence,
        )

    height, width = gray.shape[:2]
    min_shift = float(cfg["min_shift_fraction"]) * max(width, height)
    max_hamming = float(cfg["max_hamming_distance"])
    ratio_test = float(cfg["ratio_test"])
    neighbours = min(max(2, int(cfg["knn_candidates"])), descriptor_count)
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
    knn = matcher.knnMatch(descriptors, descriptors, k=neighbours)

    matches: list[dict[str, Any]] = []
    for query_index, candidates in enumerate(knn):
        query_point = keypoints[query_index].pt
        valid: list[tuple[float, int, float, float]] = []
        for candidate in candidates:
            train_index = int(candidate.trainIdx)
            if train_index == query_index:
                continue
            train_point = keypoints[train_index].pt
            dx = float(train_point[0] - query_point[0])
            dy = float(train_point[1] - query_point[1])
            if float(np.hypot(dx, dy)) < min_shift:
                continue
            valid.append((float(candidate.distance), train_index, dx, dy))
        if len(valid) < 2:
            continue
        valid.sort(key=lambda item: item[0])
        best, second = valid[0], valid[1]
        if best[0] > max_hamming:
            continue
        if best[0] > ratio_test * second[0]:
            continue
        matches.append(
            {
                "source": query_point,
                "destination": keypoints[best[1]].pt,
                "dx": best[2],
                "dy": best[3],
                "distance": best[0],
            }
        )

    evidence["ratio_matches"] = len(matches)
    tolerance = float(cfg["translation_tolerance_px"])
    clusters: list[dict[str, Any]] = []
    for match in sorted(matches, key=lambda item: (item["distance"], item["dx"])):
        placed = False
        for cluster in clusters:
            if (
                abs(match["dx"] - cluster["dx"]) <= tolerance
                and abs(match["dy"] - cluster["dy"]) <= tolerance
            ):
                count = cluster["count"] + 1
                cluster["dx"] += (match["dx"] - cluster["dx"]) / count
                cluster["dy"] += (match["dy"] - cluster["dy"]) / count
                cluster["count"] = count
                cluster["matches"].append(match)
                placed = True
                break
        if not placed:
            clusters.append(
                {
                    "dx": match["dx"],
                    "dy": match["dy"],
                    "count": 1,
                    "matches": [match],
                }
            )

    evidence["candidate_clusters"] = len(clusters)
    if not clusters:
        return make_result(
            "copy_move",
            triggered=False,
            strength=0.0,
            reliable=True,
            explanation="No repeated keypoint displacement cluster was found.",
            evidence=evidence,
        )

    min_cluster = int(cfg["min_cluster_matches"])
    clusters.sort(
        key=lambda cluster: (
            cluster["count"],
            -sum(item["distance"] for item in cluster["matches"]) / cluster["count"],
        ),
        reverse=True,
    )
    valid_best: dict[str, Any] | None = None
    best_summary: dict[str, Any] = {}
    for cluster in clusters:
        source_points = [item["source"] for item in cluster["matches"]]
        destination_points = [
            item["destination"] for item in cluster["matches"]
        ]
        source_box = _bbox(source_points)
        destination_box = _bbox(destination_points)
        source_ok, source_area = _region_is_plausible(
            source_box, width, height, cfg
        )
        destination_ok, destination_area = _region_is_plausible(
            destination_box, width, height, cfg
        )
        summary = {
            "matches": cluster["count"],
            "shift": [round(cluster["dx"], 2), round(cluster["dy"], 2)],
            "source_box": list(source_box),
            "destination_box": list(destination_box),
            "source_area_fraction": round(source_area, 4),
            "destination_area_fraction": round(destination_area, 4),
            "region_valid": bool(source_ok and destination_ok),
        }
        best_summary = summary
        if (
            cluster["count"] >= min_cluster
            and source_ok
            and destination_ok
        ):
            valid_best = summary
            break

    evidence["best_cluster"] = best_summary
    if valid_best is None:
        return make_result(
            "copy_move",
            triggered=False,
            strength=0.0,
            reliable=True,
            explanation=(
                "Keypoint matches do not form a large enough duplicated "
                "image region."
            ),
            evidence=evidence,
        )

    count = int(valid_best["matches"])
    strength = float(
        np.clip(
            count / (min_cluster * float(cfg["strength_scale"])),
            0.0,
            1.0,
        )
    )
    evidence["best_cluster"] = valid_best
    return make_result(
        "copy_move",
        triggered=True,
        strength=strength,
        reliable=True,
        explanation=(
            "ORB keypoint matches reveal a duplicated region displaced by a "
            "consistent translation inside the image."
        ),
        evidence=evidence,
    )
