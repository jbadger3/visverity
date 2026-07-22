from __future__ import annotations

from typing import Any

import numpy as np
from pycocotools import mask as coco_mask

from visverity.annotation.shared.annotation_identity import (
    _annotation_id_value,
    annotation_visibility_key,
)
from visverity.annotation.shared.annotation_modalities import (
    _annotation_display_modality,
    _annotation_type,
)


# Annotation transform code

def annotation_category_id(payload: dict[str, Any]) -> int | None:
    raw_value = payload.get("category_id")
    if isinstance(raw_value, bool):
        return None
    if isinstance(raw_value, int):
        return raw_value
    if isinstance(raw_value, float):
        return int(raw_value)
    if isinstance(raw_value, str):
        stripped = raw_value.strip()
        if stripped.isdigit():
            return int(stripped)
    return None


def annotation_bbox(payload: dict[str, Any]) -> tuple[float, float, float, float] | None:
    bbox = payload.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        return None
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in bbox):
        return None
    x, y, w, h = (float(value) for value in bbox)
    return (x, y, w, h)


def annotation_segmentation_center(payload: dict[str, Any]) -> tuple[float, float] | None:
    """Return the centroid of the first segmentation polygon."""
    seg = payload.get("segmentation")
    if not isinstance(seg, list) or not seg:
        return None
    poly = seg[0]
    if not isinstance(poly, list) or len(poly) < 2:
        return None
    xs = [float(poly[i]) for i in range(0, len(poly) - 1, 2) if isinstance(poly[i], (int, float))]
    ys = [float(poly[i]) for i in range(1, len(poly), 2) if isinstance(poly[i], (int, float))]
    if not xs or not ys:
        return None
    return (sum(xs) / len(xs), sum(ys) / len(ys))


def annotation_segmentation_polygons(payload: dict[str, Any]) -> list[list[tuple[float, float]]]:
    seg = payload.get("segmentation")
    if not isinstance(seg, list) or not seg:
        return []

    polygons: list[list[tuple[float, float]]] = []
    for polygon in seg:
        if not isinstance(polygon, list) or len(polygon) < 6:
            continue
        points: list[tuple[float, float]] = []
        for index in range(0, len(polygon) - 1, 2):
            x = polygon[index]
            y = polygon[index + 1]
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                points.append((float(x), float(y)))
        if len(points) >= 3:
            polygons.append(points)
    return polygons


def annotation_segmentation_mask_anchor(payload: dict[str, Any]) -> tuple[float, float] | None:
    seg = payload.get("segmentation")
    if not isinstance(seg, dict):
        return None
    try:
        bbox = coco_mask.toBbox(seg) # type: ignore
    except Exception:
        return None
    if bbox is None or len(bbox) != 4:
        return None
    return (float(bbox[0]) + float(bbox[2]) / 2.0, float(bbox[1]) + float(bbox[3]) / 2.0)


def annotation_segmentation_mask_array(payload: dict[str, Any]) -> np.ndarray | None:
    seg = payload.get("segmentation")
    if not isinstance(seg, dict):
        return None
    try:
        mask_array = coco_mask.decode(seg) # type: ignore
    except Exception:
        return None

    if mask_array is None:
        return None
    if mask_array.ndim == 3:
        mask_array = mask_array[:, :, 0]
    if mask_array.ndim != 2:
        return None
    return np.array(mask_array, dtype=np.uint8, copy=True)


def annotation_segmentation_cropped_mask(
    payload: dict[str, Any],
) -> tuple[np.ndarray, tuple[float, float]] | None:
    full_mask = annotation_segmentation_mask_array(payload)
    if full_mask is None:
        return None

    ys, xs = np.nonzero(full_mask)
    if ys.size == 0 or xs.size == 0:
        return None

    min_y = int(ys.min())
    max_y = int(ys.max())
    min_x = int(xs.min())
    max_x = int(xs.max())
    cropped = np.array(full_mask[min_y : max_y + 1, min_x : max_x + 1], dtype=np.uint8, copy=True)
    return (cropped, (float(min_x), float(min_y)))


def mask_array_to_coco_rle(mask_array: np.ndarray) -> dict[str, Any]:
    mask_uint8 = np.array(mask_array > 0, dtype=np.uint8, order="F", copy=True)
    encoded = coco_mask.encode(mask_uint8)
    counts = encoded.get("counts")
    if isinstance(counts, bytes):
        encoded["counts"] = counts.decode("utf-8")
    return {
        "size": list(encoded.get("size", [int(mask_uint8.shape[0]), int(mask_uint8.shape[1])])),
        "counts": encoded.get("counts"),
    }


def annotation_mask_pixel_anchor(mask_array: np.ndarray | None) -> tuple[float, float] | None:
    """Return an anchor guaranteed to lie on a foreground mask pixel when possible."""
    if not isinstance(mask_array, np.ndarray) or mask_array.ndim != 2:
        return None

    ys, xs = np.nonzero(mask_array)
    if ys.size == 0 or xs.size == 0:
        return None

    centroid_x = float(np.mean(xs))
    centroid_y = float(np.mean(ys))
    distances = (xs.astype(np.float64) - centroid_x) ** 2 + (ys.astype(np.float64) - centroid_y) ** 2
    nearest_index = int(np.argmin(distances))
    return (float(xs[nearest_index]), float(ys[nearest_index]))


def annotation_keypoints_anchor(payload: dict[str, Any]) -> tuple[float, float] | None:
    """Return the position of the first visible keypoint."""
    kps = payload.get("keypoints")
    if not isinstance(kps, list) or len(kps) < 3:
        return None
    for i in range(0, len(kps) - 2, 3):
        x, y, v = kps[i], kps[i + 1], kps[i + 2]
        if isinstance(v, (int, float)) and int(v) > 0:
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                return (float(x), float(y))
    return None


# Annotation projection

def build_annotation_render_entry(
    annotation: dict[str, Any],
    index: int,
) -> dict[str, Any]:
    segmentation = annotation.get("segmentation") if isinstance(annotation.get("segmentation"), dict) else None
    cropped_mask = annotation_segmentation_cropped_mask(annotation)
    mask_array = cropped_mask[0] if isinstance(cropped_mask, tuple) else None
    mask_origin = cropped_mask[1] if isinstance(cropped_mask, tuple) else None
    mask_pixel_anchor_local = annotation_mask_pixel_anchor(mask_array)
    mask_pixel_anchor = None
    if (
        isinstance(mask_pixel_anchor_local, tuple)
        and isinstance(mask_origin, tuple)
        and len(mask_origin) == 2
    ):
        mask_pixel_anchor = (
            float(mask_pixel_anchor_local[0]) + float(mask_origin[0]),
            float(mask_pixel_anchor_local[1]) + float(mask_origin[1]),
        )
    annotation_key = annotation_visibility_key(annotation, index)
    return {
        "annotation": annotation,
        "annotation_key": annotation_key,
        "annotation_id": _annotation_id_value(annotation, index),
        "category_id": annotation_category_id(annotation),
        "annotation_type": _annotation_type(annotation),
        "primary_modality": _annotation_display_modality(annotation),
        "bbox": annotation_bbox(annotation),
        "polygons": annotation_segmentation_polygons(annotation),
        "polygon_anchor": annotation_segmentation_center(annotation),
        "segmentation": segmentation,
        "mask_array": mask_array,
        "mask_origin": mask_origin,
        "mask_anchor": annotation_segmentation_mask_anchor(annotation),
        "mask_pixel_anchor": mask_pixel_anchor,
        "keypoint_anchor": annotation_keypoints_anchor(annotation),
    }


def build_annotation_render_cache_from_annotations(
    annotations: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    entries: list[dict[str, Any]] = []
    entry_by_key: dict[str, int] = {}
    for index, annotation in enumerate(annotations, start=1):
        if not isinstance(annotation, dict):
            continue
        entry = build_annotation_render_entry(annotation, index)
        entries.append(entry)
        entry_by_key[entry["annotation_key"]] = len(entries) - 1

    return entries, entry_by_key


# Annotation geometry

def polygon_area(points: list[tuple[float, float]]) -> float:
    if len(points) < 3:
        return 0.0
    area2 = 0.0
    for index, (x0, y0) in enumerate(points):
        x1, y1 = points[(index + 1) % len(points)]
        area2 += (float(x0) * float(y1)) - (float(x1) * float(y0))
    return abs(area2) * 0.5


def polygon_bbox(polygons: list[list[tuple[float, float]]]) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for polygon in polygons:
        for x, y in polygon:
            xs.append(float(x))
            ys.append(float(y))
    if not xs or not ys:
        return None
    min_x = min(xs)
    min_y = min(ys)
    max_x = max(xs)
    max_y = max(ys)
    return (min_x, min_y, max(0.0, max_x - min_x), max(0.0, max_y - min_y))
