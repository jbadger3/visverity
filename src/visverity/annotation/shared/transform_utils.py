from __future__ import annotations

from typing import Any

import numpy as np
from pycocotools import mask as coco_mask

from visverity.annotation.types import (
    Annotation,
    BBox,
    BBoxAnnotation,
    KeypointsAnnotation,
    KeypointVisibility,
    MaskAnnotation,
    Point,
    PolygonAnnotation,
    RLEMask,
)
from visverity.annotation.shared.annotation_identity import (
    _annotation_id_value,
    annotation_visibility_key,
)
from visverity.annotation.shared.annotation_modalities import (
    _annotation_display_modality,
    _annotation_type,
)


# Annotation transform code


def annotation_class_id(annotation: Annotation) -> int | None:
    class_id = getattr(annotation, "class_id", None)
    return (
        class_id
        if isinstance(class_id, int) and not isinstance(class_id, bool)
        else None
    )


def annotation_bbox(annotation: Annotation) -> BBox | None:
    if isinstance(
        annotation,
        (BBoxAnnotation, MaskAnnotation, PolygonAnnotation, KeypointsAnnotation),
    ):
        return annotation.bbox
    return None


def annotation_segmentation_center(annotation: Annotation) -> Point | None:
    """Return the centroid of the first segmentation polygon."""
    if not isinstance(annotation, PolygonAnnotation) or not annotation.segmentation:
        return None
    polygon = annotation.segmentation[0]
    if not polygon:
        return None
    return (
        sum(point[0] for point in polygon) / len(polygon),
        sum(point[1] for point in polygon) / len(polygon),
    )


def annotation_segmentation_polygons(annotation: Annotation) -> list[list[Point]]:
    if not isinstance(annotation, PolygonAnnotation):
        return []
    return [list(polygon) for polygon in annotation.segmentation]


def _rle_mask_payload(segmentation: RLEMask) -> dict[str, Any]:
    return {"size": list(segmentation.size), "counts": segmentation.counts}


def annotation_segmentation_mask_anchor(annotation: Annotation) -> Point | None:
    if not isinstance(annotation, MaskAnnotation):
        return None
    try:
        bbox = coco_mask.toBbox(_rle_mask_payload(annotation.segmentation))  # type: ignore
    except Exception:
        return None
    if bbox is None or len(bbox) != 4:
        return None
    return (
        float(bbox[0]) + float(bbox[2]) / 2.0,
        float(bbox[1]) + float(bbox[3]) / 2.0,
    )


def annotation_segmentation_mask_array(annotation: Annotation) -> np.ndarray | None:
    if not isinstance(annotation, MaskAnnotation):
        return None
    try:
        mask_array = coco_mask.decode(_rle_mask_payload(annotation.segmentation))  # type: ignore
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
    annotation: Annotation,
) -> tuple[np.ndarray, tuple[float, float]] | None:
    full_mask = annotation_segmentation_mask_array(annotation)
    if full_mask is None:
        return None

    ys, xs = np.nonzero(full_mask)
    if ys.size == 0 or xs.size == 0:
        return None

    min_y = int(ys.min())
    max_y = int(ys.max())
    min_x = int(xs.min())
    max_x = int(xs.max())
    cropped = np.array(
        full_mask[min_y : max_y + 1, min_x : max_x + 1], dtype=np.uint8, copy=True
    )
    return (cropped, (float(min_x), float(min_y)))


def mask_array_to_coco_rle(mask_array: np.ndarray) -> RLEMask:
    mask_uint8 = np.array(mask_array > 0, dtype=np.uint8, order="F", copy=True)
    encoded = coco_mask.encode(mask_uint8)
    counts = encoded.get("counts")
    if isinstance(counts, bytes):
        encoded["counts"] = counts.decode("utf-8")
    size = encoded.get("size", [int(mask_uint8.shape[0]), int(mask_uint8.shape[1])])
    return RLEMask(
        size=(int(size[0]), int(size[1])), counts=str(encoded.get("counts", ""))
    )


def annotation_mask_pixel_anchor(
    mask_array: np.ndarray | None,
) -> tuple[float, float] | None:
    """Return an anchor guaranteed to lie on a foreground mask pixel when possible."""
    if not isinstance(mask_array, np.ndarray) or mask_array.ndim != 2:
        return None

    ys, xs = np.nonzero(mask_array)
    if ys.size == 0 or xs.size == 0:
        return None

    centroid_x = float(np.mean(xs))
    centroid_y = float(np.mean(ys))
    distances = (xs.astype(np.float64) - centroid_x) ** 2 + (
        ys.astype(np.float64) - centroid_y
    ) ** 2
    nearest_index = int(np.argmin(distances))
    return (float(xs[nearest_index]), float(ys[nearest_index]))


def annotation_keypoints_anchor(annotation: Annotation) -> Point | None:
    """Return the position of the first visible keypoint."""
    if not isinstance(annotation, KeypointsAnnotation):
        return None
    for keypoint in annotation.keypoints:
        if keypoint.point is not None and keypoint.visibility in (
            KeypointVisibility.LABELED_NOT_VISIBLE,
            KeypointVisibility.VISIBLE,
        ):
            return keypoint.point
    return None


# Annotation projection


def build_annotation_render_entry(
    annotation: Annotation,
    index: int,
) -> dict[str, Any]:
    segmentation = (
        _rle_mask_payload(annotation.segmentation)
        if isinstance(annotation, MaskAnnotation)
        else None
    )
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
        "class_id": annotation_class_id(annotation),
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
    annotations: list[Annotation],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    entries: list[dict[str, Any]] = []
    entry_by_key: dict[str, int] = {}
    for index, annotation in enumerate(annotations, start=1):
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


def polygon_bbox(
    polygons: list[list[tuple[float, float]]],
) -> tuple[float, float, float, float] | None:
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
