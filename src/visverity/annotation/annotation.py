from __future__ import annotations

from typing import Any

import numpy as np
from PySide6.QtGui import QColor
from pycocotools import mask as coco_mask

from visverity.app_state import AppState


def _get_annotation_modalities(annotation: dict[str, Any]) -> list[str]:
    """Return a single primary modality for a COCO annotation.

    Annotation payloads can contain both segmentation/keypoints and a bbox fallback.
    To keep UI logic simple and stable, we expose exactly one modality per annotation.
    """
    modality = _annotation_primary_modality(annotation)
    if modality is None:
        return []
    return [modality]


def _annotation_primary_modality(annotation: dict[str, Any]) -> str | None:
    segmentation = annotation.get("segmentation")
    if isinstance(segmentation, dict) and segmentation.get("counts") is not None:
        return "Segmentation (mask)"
    if isinstance(segmentation, list) and segmentation:
        return "Segmentation (polygon)"

    keypoints = annotation.get("keypoints")
    if isinstance(keypoints, list) and keypoints:
        return "Keypoints"

    bbox = annotation.get("bbox")
    if isinstance(bbox, list) and len(bbox) == 4:
        return "Bounding Box"

    caption = annotation.get("caption")
    if isinstance(caption, str) and caption.strip():
        return "Caption"

    if annotation.get("iscrowd"):
        return "Crowd Mask"

    return None


def _category_id_value(payload: dict[str, Any]) -> int | None:
    raw_value = payload.get("id")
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


def _category_label(payload: dict[str, Any], category_id: int) -> str:
    raw_name = payload.get("name")
    if isinstance(raw_name, str) and raw_name.strip():
        return raw_name.strip()
    return f"Category {category_id}"


def _annotation_category_id(payload: dict[str, Any]) -> int | None:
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


def _annotation_bbox(payload: dict[str, Any]) -> tuple[float, float, float, float] | None:
    bbox = payload.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        return None
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in bbox):
        return None
    x, y, w, h = (float(value) for value in bbox)
    return (x, y, w, h)


def _annotation_id_value(payload: dict[str, Any], fallback: int) -> str:
    raw_value = payload.get("id")
    if isinstance(raw_value, bool):
        return str(fallback)
    if isinstance(raw_value, (int, float)):
        return str(int(raw_value))
    if isinstance(raw_value, str) and raw_value.strip():
        return raw_value.strip()
    return str(fallback)


def _annotation_type(payload: dict[str, Any]) -> str:
    modality = _annotation_primary_modality(payload)
    if modality == "Segmentation (mask)":
        return "segmentation (mask)"
    if modality == "Segmentation (polygon)":
        return "segmentation (poly)"
    if modality == "Keypoints":
        return "keypoints"
    if modality == "Bounding Box":
        return "bbox"
    if modality == "Caption":
        return "caption"
    if modality == "Crowd Mask":
        return "crowd_mask"
    return "unknown"


def _annotation_display_modality(payload: dict[str, Any]) -> str | None:
    return _annotation_primary_modality(payload)


def _annotation_segmentation_center(payload: dict[str, Any]) -> tuple[float, float] | None:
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


def _annotation_segmentation_polygons(payload: dict[str, Any]) -> list[list[tuple[float, float]]]:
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


def _annotation_segmentation_mask_anchor(
    payload: dict[str, Any],
) -> tuple[float, float] | None:
    seg = payload.get("segmentation")
    if not isinstance(seg, dict):
        return None
    try:
        bbox = coco_mask.toBbox(seg)
    except Exception:
        return None
    if bbox is None or len(bbox) != 4:
        return None
    return (float(bbox[0]) + float(bbox[2]) / 2.0, float(bbox[1]) + float(bbox[3]) / 2.0)


def _annotation_segmentation_mask_array(payload: dict[str, Any]) -> np.ndarray | None:
    seg = payload.get("segmentation")
    if not isinstance(seg, dict):
        return None
    try:
        mask_array = coco_mask.decode(seg)
    except Exception:
        return None

    if mask_array is None:
        return None
    if mask_array.ndim == 3:
        mask_array = mask_array[:, :, 0]
    if mask_array.ndim != 2:
        return None
    return np.array(mask_array, dtype=np.uint8, copy=True)


def _annotation_segmentation_cropped_mask(
    payload: dict[str, Any],
) -> tuple[np.ndarray, tuple[float, float]] | None:
    full_mask = _annotation_segmentation_mask_array(payload)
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


def _mask_array_to_coco_rle(mask_array: np.ndarray) -> dict[str, Any]:
    mask_uint8 = np.array(mask_array > 0, dtype=np.uint8, order="F", copy=True)
    encoded = coco_mask.encode(mask_uint8)
    counts = encoded.get("counts")
    if isinstance(counts, bytes):
        encoded["counts"] = counts.decode("utf-8")
    return {
        "size": list(encoded.get("size", [int(mask_uint8.shape[0]), int(mask_uint8.shape[1])])),
        "counts": encoded.get("counts"),
    }


def _annotation_mask_pixel_anchor(mask_array: np.ndarray | None) -> tuple[float, float] | None:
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


def _annotation_is_visible_by_modalities(
    payload: dict[str, Any],
    modality_visibility: dict[str, bool],
) -> bool:
    modality = _annotation_primary_modality(payload)
    if modality is None:
        return True
    return modality_visibility.get(modality, True)


def _build_annotation_render_entry(
    annotation: dict[str, Any],
    index: int,
) -> dict[str, Any]:
    segmentation = annotation.get("segmentation") if isinstance(annotation.get("segmentation"), dict) else None
    cropped_mask = _annotation_segmentation_cropped_mask(annotation)
    mask_array = cropped_mask[0] if isinstance(cropped_mask, tuple) else None
    mask_origin = cropped_mask[1] if isinstance(cropped_mask, tuple) else None
    mask_pixel_anchor_local = _annotation_mask_pixel_anchor(mask_array)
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
    annotation_key = _annotation_visibility_key(annotation, index)
    return {
        "annotation": annotation,
        "annotation_key": annotation_key,
        "annotation_id": _annotation_id_value(annotation, index),
        "category_id": _annotation_category_id(annotation),
        "annotation_type": _annotation_type(annotation),
        "primary_modality": _annotation_display_modality(annotation),
        "bbox": _annotation_bbox(annotation),
        "polygons": _annotation_segmentation_polygons(annotation),
        "polygon_anchor": _annotation_segmentation_center(annotation),
        "segmentation": segmentation,
        "mask_array": mask_array,
        "mask_origin": mask_origin,
        "mask_anchor": _annotation_segmentation_mask_anchor(annotation),
        "mask_pixel_anchor": mask_pixel_anchor,
        "keypoint_anchor": _annotation_keypoints_anchor(annotation),
    }


def _rebuild_annotation_render_cache(app_state: AppState) -> list[dict[str, Any]]:
    annotations = app_state.project.selected_image_annotations or []
    entries, entry_by_key = _build_annotation_render_cache_from_annotations(annotations)

    app_state.project.annotation_render_entries = entries
    app_state.project.annotation_render_index_by_key = entry_by_key
    return entries


def _build_annotation_render_cache_from_annotations(
    annotations: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    entries: list[dict[str, Any]] = []
    entry_by_key: dict[str, int] = {}
    for index, annotation in enumerate(annotations, start=1):
        if not isinstance(annotation, dict):
            continue
        entry = _build_annotation_render_entry(annotation, index)
        entries.append(entry)
        entry_by_key[entry["annotation_key"]] = len(entries) - 1

    return entries, entry_by_key


def _ensure_annotation_render_cache(app_state: AppState, allow_rebuild: bool = True) -> list[dict[str, Any]]:
    if app_state.project.annotation_render_entries is None or app_state.project.annotation_render_index_by_key is None:
        if not allow_rebuild:
            return []
        return _rebuild_annotation_render_cache(app_state)
    return app_state.project.annotation_render_entries


def _update_cached_annotation_entry(
    app_state: AppState,
    annotation_key: str,
    annotation: dict[str, Any],
    index_1based: int,
) -> None:
    entries = _ensure_annotation_render_cache(app_state)
    index_map = app_state.project.annotation_render_index_by_key or {}
    cache_index = index_map.get(annotation_key)
    if cache_index is None or cache_index < 0 or cache_index >= len(entries):
        _rebuild_annotation_render_cache(app_state)
        return

    entries[cache_index] = _build_annotation_render_entry(annotation, index_1based)
    # Key can change if annotation id changed; keep lookup map in sync.
    app_state.project.annotation_render_index_by_key = {
        entry["annotation_key"]: idx
        for idx, entry in enumerate(entries)
    }


def _annotation_keypoints_anchor(payload: dict[str, Any]) -> tuple[float, float] | None:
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


def _annotation_visibility_key(payload: dict[str, Any], fallback: int) -> str:
    raw_value = payload.get("id")
    if isinstance(raw_value, bool):
        return f"row:{fallback}"
    if isinstance(raw_value, (int, float)):
        return f"id:{int(raw_value)}"
    if isinstance(raw_value, str) and raw_value.strip():
        return f"id:{raw_value.strip()}"
    return f"row:{fallback}"


def _default_category_color(category_id: int | None) -> QColor:
    seed = int(category_id or 0)
    hue = (seed * 53) % 360
    return QColor.fromHsv(hue, 220, 255, 220)


def _normalize_category_color(raw_value: Any, category_id: int) -> str:
    if isinstance(raw_value, str) and raw_value.strip():
        parsed = QColor(raw_value.strip())
        if parsed.isValid():
            return parsed.name(QColor.NameFormat.HexRgb).upper()

    if isinstance(raw_value, list) and len(raw_value) in (3, 4):
        rgb_values = [int(value) for value in raw_value[:3] if isinstance(value, (int, float))]
        if len(rgb_values) == 3 and all(0 <= value <= 255 for value in rgb_values):
            return QColor(*rgb_values).name(QColor.NameFormat.HexRgb).upper()

    return _default_category_color(category_id).name(QColor.NameFormat.HexRgb).upper()


def _category_color_from_state(app_state: AppState, category_id: int | None) -> QColor:
    if category_id is not None:
        color_map = app_state.project.category_colors or {}
        raw_color = color_map.get(category_id)
        if isinstance(raw_color, str):
            parsed = QColor(raw_color)
            if parsed.isValid():
                parsed.setAlpha(220)
                return parsed
    return _default_category_color(category_id)


def _next_annotation_id(annotations: list[dict[str, Any]]) -> int:
    max_id = 0
    for annotation in annotations:
        if not isinstance(annotation, dict):
            continue
        raw_value = annotation.get("id")
        if isinstance(raw_value, bool):
            continue
        if isinstance(raw_value, (int, float)):
            max_id = max(max_id, int(raw_value))
        elif isinstance(raw_value, str) and raw_value.strip().isdigit():
            max_id = max(max_id, int(raw_value.strip()))
    return max_id + 1
