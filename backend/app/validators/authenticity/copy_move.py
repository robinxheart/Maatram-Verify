"""Copy-move indicator using high-entropy ORB features and RANSAC geometry."""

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


def _patch_entropy(gray: np.ndarray, x: float, y: float, size: int) -> float:
    """Shannon entropy (bits) of the local grayscale patch around a keypoint."""

    height, width = gray.shape[:2]
    half = max(1, int(size) // 2)
    left = max(0, min(max(0, width - 1), int(round(x)) - half))
    top = max(0, min(max(0, height - 1), int(round(y)) - half))
    right = min(width, left + max(1, int(size)))
    bottom = min(height, top + max(1, int(size)))
    patch = gray[top:bottom, left:right]
    if patch.size <= 1:
        return 0.0
    histogram = np.bincount(patch.reshape(-1), minlength=256).astype(np.float64)
    total = float(patch.size)
    probabilities = histogram[histogram > 0] / total
    return float(-(probabilities * np.log2(probabilities)).sum())


def _region_separation(
    source_box: tuple[int, int, int, int],
    destination_box: tuple[int, int, int, int],
) -> float:
    """Shortest gap between two axis-aligned boxes (0 when they overlap)."""

    source_right = source_box[0] + source_box[2]
    source_bottom = source_box[1] + source_box[3]
    destination_right = destination_box[0] + destination_box[2]
    destination_bottom = destination_box[1] + destination_box[3]
    gap_x = max(
        0,
        max(source_box[0], destination_box[0])
        - min(source_right, destination_right),
    )
    gap_y = max(
        0,
        max(source_box[1], destination_box[1])
        - min(source_bottom, destination_bottom),
    )
    return float(np.hypot(gap_x, gap_y))


def analyze_copy_move(
    source: ImageSource,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Find spatially separated duplicated regions with RANSAC-consistent matches."""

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
    keypoints_all, descriptors_all = orb.detectAndCompute(gray, None)
    detected_count = 0 if keypoints_all is None else len(keypoints_all)
    entropy_patch = int(cfg["entropy_patch_size"])
    min_entropy = float(cfg["min_patch_entropy"])
    kept: list[int] = []
    if keypoints_all is not None and descriptors_all is not None:
        for index, keypoint in enumerate(keypoints_all):
            entropy = _patch_entropy(
                gray, float(keypoint.pt[0]), float(keypoint.pt[1]), entropy_patch
            )
            if entropy >= min_entropy:
                kept.append(index)
    keypoints = (
        [keypoints_all[index] for index in kept] if keypoints_all is not None else []
    )
    descriptors = (
        descriptors_all[kept]
        if descriptors_all is not None and kept
        else None
    )
    keypoint_count = len(keypoints)
    descriptor_count = 0 if descriptors is None else int(len(descriptors))
    evidence.update(
        {
            "keypoints_detected": detected_count,
            "keypoints": keypoint_count,
            "descriptors": descriptor_count,
            "low_entropy_skipped": detected_count - keypoint_count,
        }
    )
    if descriptor_count < int(cfg["min_keypoints"]):
        return make_result(
            "copy_move",
            triggered=False,
            strength=0.0,
            reliable=False,
            explanation=(
                "Not enough distinct high-entropy visual features for reliable "
                "copy-move analysis."
            ),
            evidence=evidence,
        )

    height, width = gray.shape[:2]
    min_shift = float(cfg["min_shift_fraction"]) * max(width, height)
    min_separation = (
        float(cfg["min_region_separation_fraction"]) * max(width, height)
    )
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
            explanation="No repeated high-entropy keypoint displacement cluster was found.",
            evidence=evidence,
        )

    min_cluster = int(cfg["min_cluster_matches"])
    min_inliers = int(cfg["min_ransac_inliers"])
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
        if cluster["count"] < min_cluster:
            summary = {
                "matches": cluster["count"],
                "ransac_inliers": 0,
                "shift": [round(cluster["dx"], 2), round(cluster["dy"], 2)],
                "region_valid": False,
                "separation_valid": False,
                "reason": "cluster below minimum size",
            }
            if not best_summary:
                best_summary = summary
            continue

        source_points = [
            [float(item["source"][0]), float(item["source"][1])]
            for item in cluster["matches"]
        ]
        destination_points = [
            [float(item["destination"][0]), float(item["destination"][1])]
            for item in cluster["matches"]
        ]
        source_array = np.asarray(source_points, dtype=np.float32)
        destination_array = np.asarray(destination_points, dtype=np.float32)

        cv2.setRNGSeed(int(cfg["ransac_seed"]))
        try:
            matrix, inlier_mask = cv2.estimateAffinePartial2D(
                source_array,
                destination_array,
                method=cv2.RANSAC,
                ransacReprojThreshold=float(cfg["ransac_reproj_threshold_px"]),
                maxIters=int(cfg["ransac_max_iters"]),
                confidence=float(cfg["ransac_confidence"]),
                refineIters=10,
            )
        except cv2.error:
            matrix, inlier_mask = None, None

        if matrix is None or inlier_mask is None:
            summary = {
                "matches": 0,
                "ransac_inliers": 0,
                "shift": [round(cluster["dx"], 2), round(cluster["dy"], 2)],
                "region_valid": False,
                "separation_valid": False,
                "reason": "RANSAC did not converge",
            }
            if not best_summary:
                best_summary = summary
            continue

        inliers = np.asarray(inlier_mask).reshape(-1).astype(bool)
        inlier_count = int(inliers.sum())
        scale_x = float(np.hypot(matrix[0, 0], matrix[1, 0]))
        scale_y = float(np.hypot(matrix[0, 1], matrix[1, 1]))
        scale = (scale_x + scale_y) / 2.0
        rotation = float(
            np.degrees(np.arctan2(matrix[1, 0], matrix[0, 0]))
        )
        translation_x = float(matrix[0, 2])
        translation_y = float(matrix[1, 2])
        transform_ok = (
            inlier_count >= min_inliers
            and float(cfg["min_scale"]) <= scale <= float(cfg["max_scale"])
            and abs(rotation) <= float(cfg["max_rotation_degrees"])
            and float(np.hypot(translation_x, translation_y)) >= min_shift
        )

        if inlier_count:
            inlier_source = source_array[inliers]
            inlier_destination = destination_array[inliers]
            source_box = _bbox([tuple(point) for point in inlier_source])
            destination_box = _bbox(
                [tuple(point) for point in inlier_destination]
            )
            shift_dx = float(
                np.mean(inlier_destination[:, 0] - inlier_source[:, 0])
            )
            shift_dy = float(
                np.mean(inlier_destination[:, 1] - inlier_source[:, 1])
            )
        else:
            source_box = destination_box = (0, 0, 0, 0)
            shift_dx = cluster["dx"]
            shift_dy = cluster["dy"]

        source_ok, source_area = _region_is_plausible(
            source_box, width, height, cfg
        )
        destination_ok, destination_area = _region_is_plausible(
            destination_box, width, height, cfg
        )
        separation = _region_separation(source_box, destination_box)
        separation_ok = separation >= min_separation
        summary = {
            "matches": inlier_count,
            "cluster_matches": cluster["count"],
            "ransac_inliers": inlier_count,
            "shift": [round(shift_dx, 2), round(shift_dy, 2)],
            "source_box": list(source_box),
            "destination_box": list(destination_box),
            "source_area_fraction": round(source_area, 4),
            "destination_area_fraction": round(destination_area, 4),
            "region_valid": bool(source_ok and destination_ok),
            "separation_px": round(separation, 2),
            "separation_valid": bool(separation_ok),
            "transform": {
                "scale": round(scale, 4),
                "rotation_degrees": round(rotation, 2),
                "tx": round(translation_x, 2),
                "ty": round(translation_y, 2),
            },
        }
        if not transform_ok:
            summary["reason"] = "RANSAC geometry did not meet consistency bounds"
        if not best_summary:
            best_summary = summary
        if (
            transform_ok
            and source_ok
            and destination_ok
            and separation_ok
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
                "Keypoint matches do not form a large enough, geometrically "
                "consistent duplicated region with spatial separation."
            ),
            evidence=evidence,
        )

    count = int(valid_best["matches"])
    strength = float(
        np.clip(
            count / (min_inliers * float(cfg["strength_scale"])),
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
            "High-entropy ORB keypoints form a RANSAC-consistent duplicated "
            "region separated from its source inside the image."
        ),
        evidence=evidence,
    )
