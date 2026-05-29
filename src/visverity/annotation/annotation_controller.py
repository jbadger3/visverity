from __future__ import annotations

import json
from typing import Any, Callable

import numpy as np
from pycocotools import mask as coco_mask
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QMainWindow, QMessageBox

from visverity.annotation.annotation import (
    annotation_primary_modality,
    annotation_visibility_key,
    mask_array_to_coco_rle,
    next_annotation_id,
    rebuild_annotation_render_cache,
    update_cached_annotation_entry,
)
from visverity.annotation.shared.transform_utils import polygon_area, polygon_bbox
from visverity.app_support.debug_trace import is_enabled as is_debug_trace_enabled
from visverity.app_state import AppState
from visverity.services.undo.undo_commands import (
    ReplaceImageAnnotationsCommand,
    UpdateAnnotationBBoxCommand,
    UpdateAnnotationMaskCommand,
    UpdateAnnotationPolygonCommand,
)


_DEBUG_TRACE_COUNTER = 0


def _debug_trace(message: str) -> None:
    if not is_debug_trace_enabled():
        return
    global _DEBUG_TRACE_COUNTER
    _DEBUG_TRACE_COUNTER += 1
    print(f"[TRACE annoctl {_DEBUG_TRACE_COUNTER:05d}] {message}", flush=True)


def on_annotation_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    visible: bool,
) -> None:
    del window
    annotation_visibility = app_state.project.annotation_visibility or {}
    annotation_visibility[annotation_key] = visible
    app_state.project.annotation_visibility = annotation_visibility


def set_modalities_in_state(
    window: QMainWindow,
    app_state: AppState,
    modalities: list[str],
    *,
    modalities_list_controller: Callable[[QMainWindow, AppState], Any],
) -> None:
    normalized_modalities = [
        modality.strip()
        for modality in modalities
        if isinstance(modality, str) and modality.strip()
    ]
    existing_visibility = app_state.project.modality_visibility or {}
    modality_visibility = {
        modality: existing_visibility.get(modality, True)
        for modality in normalized_modalities
    }
    app_state.project.modality_visibility = modality_visibility
    modalities_list_controller(window, app_state).set_modalities(
        normalized_modalities,
        modality_visibility,
    )


def on_modality_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    modality: str,
    visible: bool,
) -> None:
    del window
    modality_visibility = app_state.project.modality_visibility or {}
    modality_visibility[modality] = visible
    app_state.project.modality_visibility = modality_visibility


def on_annotation_selected(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
) -> None:
    del window
    app_state.selection.selected_annotation_key = annotation_key




def allow_mask_tool_action(
    window: QMainWindow,
    *,
    annotations_list_controller: Callable[[QMainWindow], Any],
    show_popup: bool = True,
) -> bool:
    controller = annotations_list_controller(window)
    selected_keys = controller.selected_annotation_keys()
    if len(selected_keys) <= 1:
        return True

    if show_popup:
        QMessageBox.information(
            window,
            "Mask Tools",
            "There are multiple annotations selected. Select a single annotation or none to use brush/eraser.",
        )
    return False


def find_selected_annotation_index(
    app_state: AppState,
    annotation_key: str,
) -> int | None:
    annotations = app_state.project.selected_image_annotations or []
    for index, annotation in enumerate(annotations, start=1):
        if not isinstance(annotation, dict):
            continue
        if annotation_visibility_key(annotation, index) == annotation_key:
            return index - 1
    return None


def _save_selected_image_annotations(app_state: AppState) -> bool:
    annotation_path = app_state.project.selected_annotation_path
    annotations = app_state.project.selected_image_annotations
    if annotation_path is None or annotations is None:
        return False

    try:
        with open(annotation_path, "w", encoding="utf-8") as handle:
            json.dump(annotations, handle, indent=2)
    except OSError:
        return False

    return True


def apply_annotation_bbox_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    bbox: tuple[float, float, float, float],
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> bool:
    annotation_index = find_selected_annotation_index(app_state, annotation_key)
    if annotation_index is None:
        return False

    annotations = app_state.project.selected_image_annotations
    if annotations is None:
        return False

    target = annotations[annotation_index]
    if not isinstance(target, dict):
        return False

    x, y, w, h = (float(value) for value in bbox)
    target["bbox"] = [x, y, w, h]
    update_cached_annotation_entry(app_state, annotation_key, target, annotation_index + 1)
    app_state.project.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def apply_annotation_mask_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    segmentation_rle: dict[str, Any],
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> bool:
    annotation_index = find_selected_annotation_index(app_state, annotation_key)
    if annotation_index is None:
        return False

    annotations = app_state.project.selected_image_annotations
    if annotations is None:
        return False

    target = annotations[annotation_index]
    if not isinstance(target, dict):
        return False
    if annotation_primary_modality(target) != "Segmentation (mask)":
        return False

    target["segmentation"] = dict(segmentation_rle)
    try:
        new_bbox = coco_mask.toBbox(target["segmentation"])
        if new_bbox is not None and len(new_bbox) == 4:
            target["bbox"] = [float(new_bbox[0]), float(new_bbox[1]), float(new_bbox[2]), float(new_bbox[3])]
    except Exception:
        pass

    try:
        new_area = coco_mask.area(target["segmentation"])
        if isinstance(new_area, np.ndarray):
            new_area = float(new_area.item()) if new_area.size else 0.0
        target["area"] = float(new_area)
    except Exception:
        pass

    update_cached_annotation_entry(app_state, annotation_key, target, annotation_index + 1)
    app_state.project.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def apply_annotation_polygon_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    polygons: list[list[tuple[float, float]]],
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> bool:
    annotation_index = find_selected_annotation_index(app_state, annotation_key)
    if annotation_index is None:
        return False

    annotations = app_state.project.selected_image_annotations
    if annotations is None:
        return False

    target = annotations[annotation_index]
    if not isinstance(target, dict):
        return False
    if annotation_primary_modality(target) != "Segmentation (polygon)":
        return False

    normalized_polygons: list[list[float]] = []
    for polygon in polygons:
        if not isinstance(polygon, list) or len(polygon) < 3:
            continue
        flattened: list[float] = []
        for point in polygon:
            if not isinstance(point, tuple) or len(point) != 2:
                continue
            x, y = point
            flattened.extend((float(x), float(y)))
        if len(flattened) >= 6:
            normalized_polygons.append(flattened)

    if not normalized_polygons:
        return False

    target["segmentation"] = normalized_polygons

    bbox = polygon_bbox([
        [(float(polygon[i]), float(polygon[i + 1])) for i in range(0, len(polygon) - 1, 2)]
        for polygon in normalized_polygons
    ])
    if bbox is not None:
        target["bbox"] = [bbox[0], bbox[1], bbox[2], bbox[3]]

    area = 0.0
    for polygon in normalized_polygons:
        points = [(float(polygon[i]), float(polygon[i + 1])) for i in range(0, len(polygon) - 1, 2)]
        area += polygon_area(points)
    target["area"] = float(area)

    update_cached_annotation_entry(app_state, annotation_key, target, annotation_index + 1)
    app_state.project.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def apply_annotations_snapshot(
    window: QMainWindow,
    app_state: AppState,
    annotations: list[dict[str, Any]],
    selected_annotation_key: str | None,
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> bool:
    app_state.project.selected_image_annotations = [
        annotation for annotation in annotations if isinstance(annotation, dict)
    ]
    app_state.selection.selected_annotation_key = selected_annotation_key
    rebuild_annotation_render_cache(app_state)
    app_state.project.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def apply_deleted_annotations(
    window: QMainWindow,
    app_state: AppState,
    removed_entries: list[tuple[int, dict[str, Any]]],
    selected_annotation_key: str | None,
    restore: bool,
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> bool:
    annotations = [
        annotation
        for annotation in (app_state.project.selected_image_annotations or [])
        if isinstance(annotation, dict)
    ]

    if restore:
        for index, annotation in sorted(removed_entries, key=lambda item: item[0]):
            insert_index = max(0, min(int(index), len(annotations)))
            annotations.insert(insert_index, dict(annotation))
    else:
        for index, _annotation in sorted(removed_entries, key=lambda item: item[0], reverse=True):
            remove_index = int(index)
            if 0 <= remove_index < len(annotations):
                del annotations[remove_index]

    app_state.project.selected_image_annotations = annotations
    app_state.selection.selected_annotation_key = selected_annotation_key
    rebuild_annotation_render_cache(app_state)
    app_state.project.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def commit_mask_edit(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    after_mask: np.ndarray,
    *,
    apply_annotation_mask_change: Callable[[str, dict[str, Any]], bool],
    push_undo_command: Callable[[Any], None],
) -> None:
    annotation_index = find_selected_annotation_index(app_state, annotation_key)
    if annotation_index is None:
        return
    annotations = app_state.project.selected_image_annotations
    if annotations is None:
        return
    target = annotations[annotation_index]
    if not isinstance(target, dict):
        return
    if annotation_primary_modality(target) != "Segmentation (mask)":
        return

    old_segmentation = target.get("segmentation")
    if not isinstance(old_segmentation, dict):
        return

    new_segmentation = mask_array_to_coco_rle(after_mask)
    if dict(old_segmentation) == dict(new_segmentation):
        return

    command = UpdateAnnotationMaskCommand(
        window,
        app_state,
        annotation_key,
        dict(old_segmentation),
        new_segmentation,
        apply_annotation_mask_change,
    )
    push_undo_command(command)


def on_bbox_geometry_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    old_bbox: tuple[float, float, float, float],
    new_bbox: tuple[float, float, float, float],
    *,
    apply_annotation_bbox_change: Callable[[str, tuple[float, float, float, float]], bool],
    push_undo_command: Callable[[Any], None],
) -> None:
    if old_bbox == new_bbox:
        return

    command = UpdateAnnotationBBoxCommand(
        window,
        app_state,
        annotation_key,
        old_bbox,
        new_bbox,
        apply_annotation_bbox_change,
    )
    push_undo_command(command)


def on_polygon_geometry_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    old_polygons: list[list[tuple[float, float]]],
    new_polygons: list[list[tuple[float, float]]],
    *,
    apply_annotation_polygon_change: Callable[[str, list[list[tuple[float, float]]]], bool],
    push_undo_command: Callable[[Any], None],
) -> None:
    if old_polygons == new_polygons:
        return

    command = UpdateAnnotationPolygonCommand(
        window,
        app_state,
        annotation_key,
        old_polygons,
        new_polygons,
        apply_annotation_polygon_change,
    )
    push_undo_command(command)


def on_mask_erased(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    before_mask: np.ndarray,
    after_mask: np.ndarray,
    *,
    allow_mask_tool_action: Callable[[bool], bool],
    commit_mask_edit: Callable[[str, np.ndarray], None],
) -> None:
    if not allow_mask_tool_action(False):
        return

    selected_key = app_state.selection.selected_annotation_key
    if not isinstance(selected_key, str) or selected_key != annotation_key:
        return

    if not isinstance(before_mask, np.ndarray) or before_mask.ndim != 2:
        return
    if not isinstance(after_mask, np.ndarray) or after_mask.ndim != 2:
        return
    if np.array_equal(before_mask, after_mask):
        return

    commit_mask_edit(annotation_key, after_mask)


def on_mask_brushed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
    before_mask: np.ndarray | None,
    after_mask: np.ndarray,
    *,
    allow_mask_tool_action: Callable[[bool], bool],
    commit_mask_edit: Callable[[str, np.ndarray], None],
    categories_list_controller: Callable[[QMainWindow, AppState], Any],
    apply_annotations_snapshot: Callable[[list[dict[str, Any]], str | None], bool],
    push_undo_command: Callable[[Any], None],
) -> str | None:
    if not allow_mask_tool_action(False):
        return None

    if not isinstance(after_mask, np.ndarray) or after_mask.ndim != 2:
        return None

    if isinstance(annotation_key, str):
        if isinstance(before_mask, np.ndarray) and np.array_equal(before_mask, after_mask):
            return annotation_key
        commit_mask_edit(annotation_key, after_mask)
        return annotation_key

    if app_state.selection.selected_annotation_key is not None:
        return None

    if not np.any(after_mask > 0):
        return None

    selected_category_id = categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
        return None

    annotations = [
        annotation
        for annotation in (app_state.project.selected_image_annotations or [])
        if isinstance(annotation, dict)
    ]

    segmentation = mask_array_to_coco_rle(after_mask)
    try:
        bbox = coco_mask.toBbox(segmentation)
    except Exception:
        bbox = None
    try:
        area = coco_mask.area(segmentation)
    except Exception:
        area = 0.0

    if isinstance(area, np.ndarray):
        area = float(area.item()) if area.size else 0.0

    new_id = next_annotation_id(annotations)
    new_annotation: dict[str, Any] = {
        "id": new_id,
        "category_id": int(selected_category_id),
        "segmentation": segmentation,
        "iscrowd": 1,
        "area": float(area),
    }

    if bbox is not None and len(bbox) == 4:
        new_annotation["bbox"] = [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])]

    selected_image_info = app_state.project.selected_image_info or {}
    image_id = selected_image_info.get("asset_id")
    if isinstance(image_id, int):
        new_annotation["image_id"] = image_id

    old_annotations = [dict(annotation) for annotation in annotations]
    old_selected_key = app_state.selection.selected_annotation_key
    new_annotations = old_annotations + [new_annotation]
    new_selected_key = annotation_visibility_key(new_annotation, len(new_annotations))

    command = ReplaceImageAnnotationsCommand(
        window,
        app_state,
        old_annotations,
        new_annotations,
        old_selected_key,
        new_selected_key,
        apply_annotations_snapshot,
        description="Add Mask Annotation",
    )
    push_undo_command(command)
    return new_selected_key
