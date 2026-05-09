from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import numpy as np
from pycocotools import mask as coco_mask
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QCheckBox, QMainWindow, QMessageBox, QSlider

from visverity.annotation.annotation import (
    _annotation_primary_modality,
    _annotation_visibility_key,
    _category_color_from_state,
    _category_id_value,
    _category_label,
    _ensure_annotation_render_cache,
    _mask_array_to_coco_rle,
    _next_annotation_id,
    _rebuild_annotation_render_cache,
    _update_cached_annotation_entry,
)
from visverity.annotation.annotation_cache_service import _queue_annotation_render_cache_rebuild
from visverity.debug_trace import is_enabled as is_debug_trace_enabled
from visverity.app_state import AppState
from visverity.undo_commands import (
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


def _coerce_score_value(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(score):
        return None
    return score


def _sam_label_with_score(score: float | None) -> str:
    if score is None:
        return "SAM"
    return f"SAM {score:.3f}"


def _polygon_area(points: list[tuple[float, float]]) -> float:
    if len(points) < 3:
        return 0.0
    area2 = 0.0
    for index, (x0, y0) in enumerate(points):
        x1, y1 = points[(index + 1) % len(points)]
        area2 += (float(x0) * float(y1)) - (float(x1) * float(y0))
    return abs(area2) * 0.5


def _polygon_bbox(polygons: list[list[tuple[float, float]]]) -> tuple[float, float, float, float] | None:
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


def _render_selected_image(window: QMainWindow, image_path: Path | None) -> None:
    image_view = window.findChild(type(window.centralWidget()), "imageView")
    if image_view is None:
        return

    if image_path is None:
        image_view.clear_image()
        return

    pixmap = QPixmap(str(image_path))
    if pixmap.isNull():
        image_view.clear_image()
        window.statusBar().showMessage(f"Unable to load image: {image_path}", 5000)
        return

    image_view.set_image(pixmap)


def _update_selected_image(
    window: QMainWindow,
    app_state: AppState,
    image_path: Path | None,
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    _debug_trace(f"_update_selected_image start image_path={image_path!s}")
    app_state.selected_image_path = image_path
    app_state.selected_annotation_path = None
    app_state.selected_image_info = None
    app_state.selected_image_annotations = []
    app_state.selected_annotation_key = None
    app_state.annotation_visibility = {}
    app_state.annotation_render_entries = None
    app_state.annotation_render_index_by_key = None
    app_state.sam_point_prompts = []
    app_state.sam_box_prompt = None
    app_state.sam_current_mask = None
    app_state.sam_current_score = None

    _debug_trace("_update_selected_image render selected image")
    _render_selected_image(window, image_path)
    _debug_trace("_update_selected_image refresh annotation visibility (pre-load)")
    refresh_annotation_visibility(window, app_state)

    project = app_state.current_project
    if image_path is not None and project is not None:
        annotation_path = project.annotations_dir / f"{image_path.name}.json"
        app_state.selected_annotation_path = annotation_path

        index = project.get_index()
        try:
            record = None
            try:
                rel_path = image_path.resolve().relative_to(project.path.resolve())
                rel_path_str = rel_path.as_posix()
                record = index.find_asset_by_rel_path(rel_path_str)
            except ValueError:
                record = index.find_asset_by_source_path(str(image_path.resolve()))

            if record is not None:
                app_state.selected_image_info = {
                    "asset_id": record.id,
                    "storage_mode": record.storage_mode,
                    "rel_path": record.rel_path,
                    "source_path": record.source_path,
                    "width": record.width,
                    "height": record.height,
                }
            else:
                app_state.selected_image_info = {
                    "asset_id": None,
                    "storage_mode": None,
                    "rel_path": None,
                    "source_path": str(image_path),
                    "width": None,
                    "height": None,
                }
        finally:
            index.close()

        if annotation_path.exists():
            try:
                with open(annotation_path, "r", encoding="utf-8") as handle:
                    annotation_payload = json.load(handle)
                if isinstance(annotation_payload, list):
                    app_state.selected_image_annotations = [
                        annotation
                        for annotation in annotation_payload
                        if isinstance(annotation, dict)
                    ]
                    _debug_trace(
                        f"_update_selected_image loaded annotations count={len(app_state.selected_image_annotations)}"
                    )
            except Exception as exc:
                window.statusBar().showMessage(
                    f"Unable to load annotations: {annotation_path} ({exc})",
                    5000,
                )
                _debug_trace(f"_update_selected_image annotation load error: {exc}")

    _debug_trace("_update_selected_image queue annotation render cache rebuild")
    _queue_annotation_render_cache_rebuild(window, app_state, refresh_annotation_visibility)
    _debug_trace("_update_selected_image end")


def _visible_annotations_for_selected_image(app_state: AppState) -> list[tuple[str, dict[str, Any]]]:
    if app_state.selected_image_path is None:
        return []

    entries = _ensure_annotation_render_cache(app_state, allow_rebuild=False)
    category_visibility = app_state.category_visibility or {}
    annotation_visibility = app_state.annotation_visibility or {}
    modality_visibility = app_state.modality_visibility or {}
    visible_annotations: list[tuple[str, dict[str, Any]]] = []
    for entry in entries:
        category_id = entry.get("category_id")
        if category_id is not None and not category_visibility.get(category_id, True):
            continue
        modality = entry.get("primary_modality")
        if isinstance(modality, str) and not modality_visibility.get(modality, True):
            continue
        annotation_key = entry.get("annotation_key")
        if not isinstance(annotation_key, str):
            continue
        annotation_visibility.setdefault(annotation_key, True)
        if annotation_visibility.get(annotation_key, True):
            annotation = entry.get("annotation")
            if not isinstance(annotation, dict):
                continue
            visible_annotations.append((annotation_key, annotation))

    app_state.annotation_visibility = annotation_visibility

    return visible_annotations


def _refresh_annotation_visibility(
    window: QMainWindow,
    app_state: AppState,
    *,
    ensure_annotations_list_controller: Callable[[QMainWindow], Any],
) -> None:
    _debug_trace(
        f"_refresh_annotation_visibility start selected_image={app_state.selected_image_path!s} selected_annotation={app_state.selected_annotation_key!s}"
    )
    annotations_controller = ensure_annotations_list_controller(window)
    if app_state.selected_image_path is None:
        _debug_trace("_refresh_annotation_visibility no selected image -> clear UI")
        annotations_controller.clear()
        image_view = window.findChild(type(window.centralWidget()), "imageView")
        if image_view is not None:
            image_view.clear_overlays()
        _debug_trace("_refresh_annotation_visibility end (cleared)")
        return

    category_names = {
        _category_id_value(category): _category_label(category, _category_id_value(category) or 0)
        for category in (app_state.categories or [])
        if _category_id_value(category) is not None
    }
    show_names_cb = window.findChild(QCheckBox, "showCategoryNamesCheckBox")
    show_category_names = show_names_cb.isChecked() if show_names_cb is not None else True
    show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
    show_anno_ids = show_ids_cb.isChecked() if show_ids_cb is not None else False
    opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
    marker_alpha = round((opacity_slider.value() / 100.0) * 255) if opacity_slider is not None else 204
    entries = _ensure_annotation_render_cache(app_state, allow_rebuild=False)
    annotation_visibility = app_state.annotation_visibility or {}
    modality_visibility = app_state.modality_visibility or {}
    visible_annotations = _visible_annotations_for_selected_image(app_state)

    rows: list[tuple[str, bool, str, str, str]] = []
    entry_by_key: dict[str, dict[str, Any]] = {}
    for entry in entries:
        annotation_key = entry.get("annotation_key")
        if not isinstance(annotation_key, str):
            continue
        entry_by_key[annotation_key] = entry
        category_id = entry.get("category_id")
        category_name = category_names.get(category_id, "?!")
        annotation_visible = annotation_visibility.setdefault(annotation_key, True)
        annotation_id = entry.get("annotation_id")
        if not isinstance(annotation_id, str):
            annotation_id = ""
        annotation_type = entry.get("annotation_type")
        if not isinstance(annotation_type, str):
            annotation_type = "unknown"
        rows.append((annotation_key, annotation_visible, annotation_id, category_name, annotation_type))

    selected_annotation_keys = annotations_controller.selected_annotation_keys()
    if not selected_annotation_keys and isinstance(app_state.selected_annotation_key, str):
        selected_annotation_keys = [app_state.selected_annotation_key]
    selected_annotation_key_set = set(selected_annotation_keys)

    overlays: list[tuple[tuple[float, float, float, float], str, QColor, str, bool, str]] = []
    polygon_overlays: list[
        tuple[list[list[tuple[float, float]]], tuple[float, float] | None, str, QColor, str, bool, str]
    ] = []
    mask_overlays: list[
        tuple[
            np.ndarray,
            tuple[float, float] | None,
            tuple[float, float] | None,
            tuple[float, float] | None,
            str,
            QColor,
            str,
            bool,
            str,
        ]
    ] = []
    point_overlays: list[tuple[float, float, QColor, str, str]] = []
    for annotation_key, _ in visible_annotations:
        entry = entry_by_key.get(annotation_key)
        if entry is None:
            continue
        category_id = entry.get("category_id")
        category_name = category_names.get(category_id, "?!") if show_category_names else ""
        color = _category_color_from_state(app_state, category_id)
        color.setAlpha(marker_alpha)
        anno_id = entry.get("annotation_id")
        anno_id_label = anno_id if show_anno_ids and isinstance(anno_id, str) else ""
        annotation_payload = entry.get("annotation")
        source_type = annotation_payload.get("source_type") if isinstance(annotation_payload, dict) else None
        annotation_score = (
            _coerce_score_value(annotation_payload.get("score"))
            if isinstance(annotation_payload, dict)
            else None
        )
        is_sam_annotation = source_type == "sam_annotation"
        label_text = _sam_label_with_score(annotation_score) if is_sam_annotation else category_name
        is_selected = annotation_key in selected_annotation_key_set
        # Increase contrast: boost selected by 15%, dim non-selected by 15%
        overlay_color = QColor(color)
        if is_selected:
            overlay_color.setAlpha(min(255, int(marker_alpha * 1.15)))
        else:
            overlay_color.setAlpha(max(0, int(marker_alpha * 0.85)))
        modality = entry.get("primary_modality")
        if isinstance(modality, str) and not modality_visibility.get(modality, True):
            continue

        bbox = entry.get("bbox")
        polygons = entry.get("polygons")
        polygon_anchor = entry.get("polygon_anchor")
        segmentation = entry.get("segmentation")
        mask_array = entry.get("mask_array")
        mask_origin = entry.get("mask_origin")
        mask_anchor = entry.get("mask_anchor")
        mask_pixel_anchor = entry.get("mask_pixel_anchor")
        keypoint_anchor = entry.get("keypoint_anchor")

        if modality == "Bounding Box" and bbox is not None and modality_visibility.get("Bounding Box", True):
            overlays.append(
                (
                    bbox,
                    label_text,
                    overlay_color,
                    anno_id_label,
                    is_selected,
                    annotation_key,
                )
            )

        if (
            modality == "Segmentation (polygon)"
            and isinstance(polygons, list)
            and polygons
            and modality_visibility.get("Segmentation (polygon)", True)
        ):
            polygon_overlays.append(
                (
                    polygons,
                    polygon_anchor if isinstance(polygon_anchor, tuple) else None,
                    label_text,
                    overlay_color,
                    anno_id_label,
                    is_selected,
                    annotation_key,
                )
            )

        if (
            modality == "Segmentation (mask)"
            and isinstance(segmentation, dict)
            and isinstance(mask_array, np.ndarray)
            and modality_visibility.get("Segmentation (mask)", True)
        ):
            label_anchor = None
            if (
                isinstance(mask_origin, tuple)
                and len(mask_origin) == 2
                and mask_array.ndim == 2
                and mask_array.shape[0] > 0
                and mask_array.shape[1] > 0
            ):
                # Use top-center so the category badge is centered above the mask.
                label_anchor = (
                    float(mask_origin[0]) + (float(mask_array.shape[1]) / 2.0),
                    float(mask_origin[1]),
                )
            id_anchor = mask_pixel_anchor if isinstance(mask_pixel_anchor, tuple) else None
            if id_anchor is None:
                id_anchor = mask_anchor if isinstance(mask_anchor, tuple) else None
            if id_anchor is None and bbox is not None:
                id_anchor = (bbox[0] + bbox[2] / 2.0, bbox[1] + bbox[3] / 2.0)
            if label_anchor is None:
                label_anchor = id_anchor
            mask_overlays.append(
                (
                    mask_array,
                    label_anchor,
                    id_anchor,
                    mask_origin if isinstance(mask_origin, tuple) else (0.0, 0.0),
                    label_text,
                    overlay_color,
                    anno_id_label,
                    is_selected,
                    annotation_key,
                )
            )

        if (
            modality == "Keypoints"
            and isinstance(keypoint_anchor, tuple)
            and modality_visibility.get("Keypoints", True)
        ):
            point_overlays.append((keypoint_anchor[0], keypoint_anchor[1], overlay_color, anno_id_label, annotation_key))

    app_state.annotation_visibility = annotation_visibility

    annotations_controller.set_rows(rows, selected_annotation_keys)
    _debug_trace(
        f"_refresh_annotation_visibility rows={len(rows)} visible_annotations={len(visible_annotations)} selected_keys={selected_annotation_keys!r}"
    )

    image_view = window.findChild(type(window.centralWidget()), "imageView")
    if image_view is not None:
        sam_box_prompt = app_state.sam_box_prompt
        if isinstance(sam_box_prompt, tuple) and len(sam_box_prompt) == 4:
            x0, y0, x1, y1 = sam_box_prompt
            width = max(0.0, float(x1) - float(x0))
            height = max(0.0, float(y1) - float(y0))
            if width > 0.0 and height > 0.0:
                prompt_color = QColor("#00FF00")
                prompt_color.setAlpha(min(255, int(marker_alpha * 1.15)))
                overlays.append(
                    (
                        (float(x0), float(y0), float(width), float(height)),
                        "SAM",
                        prompt_color,
                        "",
                        False,
                        "sam_box_prompt",
                    )
                )

        sam_preview_mask = app_state.sam_current_mask
        if isinstance(sam_preview_mask, np.ndarray) and sam_preview_mask.ndim == 2 and np.any(sam_preview_mask > 0):
            preview_color = QColor("#00FF00")
            preview_color.setAlpha(min(255, int(marker_alpha * 1.15)))
            preview_label = _sam_label_with_score(_coerce_score_value(app_state.sam_current_score))
            ys, xs = np.nonzero(sam_preview_mask)
            anchor: tuple[float, float] | None = None
            if ys.size > 0 and xs.size > 0:
                anchor = (float(np.mean(xs)), float(np.mean(ys)))
            mask_overlays.append(
                (
                    np.array(sam_preview_mask, dtype=np.uint8, copy=True),
                    anchor,
                    anchor,
                    (0.0, 0.0),
                    preview_label,
                    preview_color,
                    "",
                    False,
                    "sam_preview",
                )
            )

        image_view.set_bbox_overlays(overlays)
        image_view.set_segmentation_overlays(polygon_overlays, mask_overlays)
        image_view.set_point_overlays(point_overlays)
        sam_prompts = [
            prompt
            for prompt in (app_state.sam_point_prompts or [])
            if isinstance(prompt, tuple) and len(prompt) == 3
        ]
        image_view.set_sam_prompt_overlays(sam_prompts)
    _debug_trace("_refresh_annotation_visibility end")


def _on_annotation_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    visible: bool,
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    annotation_visibility = app_state.annotation_visibility or {}
    annotation_visibility[annotation_key] = visible
    app_state.annotation_visibility = annotation_visibility
    refresh_annotation_visibility(window, app_state)


def _set_modalities_in_state(
    window: QMainWindow,
    app_state: AppState,
    modalities: list[str],
    *,
    ensure_modalities_list_controller: Callable[[QMainWindow, AppState], Any],
) -> None:
    normalized_modalities = [
        modality.strip()
        for modality in modalities
        if isinstance(modality, str) and modality.strip()
    ]
    existing_visibility = app_state.modality_visibility or {}
    modality_visibility = {
        modality: existing_visibility.get(modality, True)
        for modality in normalized_modalities
    }
    app_state.modality_visibility = modality_visibility
    ensure_modalities_list_controller(window, app_state).set_modalities(
        normalized_modalities,
        modality_visibility,
    )


def _on_modality_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    modality: str,
    visible: bool,
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    modality_visibility = app_state.modality_visibility or {}
    modality_visibility[modality] = visible
    app_state.modality_visibility = modality_visibility
    refresh_annotation_visibility(window, app_state)


def _on_annotation_selected(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    app_state.selected_annotation_key = annotation_key
    refresh_annotation_visibility(window, app_state)




def _allow_mask_tool_action(
    window: QMainWindow,
    *,
    ensure_annotations_list_controller: Callable[[QMainWindow], Any],
    show_popup: bool = True,
) -> bool:
    controller = ensure_annotations_list_controller(window)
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


def _find_selected_annotation_index(
    app_state: AppState,
    annotation_key: str,
) -> int | None:
    annotations = app_state.selected_image_annotations or []
    for index, annotation in enumerate(annotations, start=1):
        if not isinstance(annotation, dict):
            continue
        if _annotation_visibility_key(annotation, index) == annotation_key:
            return index - 1
    return None


def _save_selected_image_annotations(app_state: AppState) -> bool:
    annotation_path = app_state.selected_annotation_path
    annotations = app_state.selected_image_annotations
    if annotation_path is None or annotations is None:
        return False

    try:
        with open(annotation_path, "w", encoding="utf-8") as handle:
            json.dump(annotations, handle, indent=2)
    except OSError:
        return False

    return True


def _apply_annotation_bbox_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    bbox: tuple[float, float, float, float],
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> bool:
    annotation_index = _find_selected_annotation_index(app_state, annotation_key)
    if annotation_index is None:
        return False

    annotations = app_state.selected_image_annotations
    if annotations is None:
        return False

    target = annotations[annotation_index]
    if not isinstance(target, dict):
        return False

    x, y, w, h = (float(value) for value in bbox)
    target["bbox"] = [x, y, w, h]
    _update_cached_annotation_entry(app_state, annotation_key, target, annotation_index + 1)
    app_state.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def _apply_annotation_mask_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    segmentation_rle: dict[str, Any],
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> bool:
    annotation_index = _find_selected_annotation_index(app_state, annotation_key)
    if annotation_index is None:
        return False

    annotations = app_state.selected_image_annotations
    if annotations is None:
        return False

    target = annotations[annotation_index]
    if not isinstance(target, dict):
        return False
    if _annotation_primary_modality(target) != "Segmentation (mask)":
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

    _update_cached_annotation_entry(app_state, annotation_key, target, annotation_index + 1)
    app_state.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def _apply_annotation_polygon_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    polygons: list[list[tuple[float, float]]],
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> bool:
    annotation_index = _find_selected_annotation_index(app_state, annotation_key)
    if annotation_index is None:
        return False

    annotations = app_state.selected_image_annotations
    if annotations is None:
        return False

    target = annotations[annotation_index]
    if not isinstance(target, dict):
        return False
    if _annotation_primary_modality(target) != "Segmentation (polygon)":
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

    bbox = _polygon_bbox([
        [(float(polygon[i]), float(polygon[i + 1])) for i in range(0, len(polygon) - 1, 2)]
        for polygon in normalized_polygons
    ])
    if bbox is not None:
        target["bbox"] = [bbox[0], bbox[1], bbox[2], bbox[3]]

    area = 0.0
    for polygon in normalized_polygons:
        points = [(float(polygon[i]), float(polygon[i + 1])) for i in range(0, len(polygon) - 1, 2)]
        area += _polygon_area(points)
    target["area"] = float(area)

    _update_cached_annotation_entry(app_state, annotation_key, target, annotation_index + 1)
    app_state.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def _apply_annotations_snapshot(
    window: QMainWindow,
    app_state: AppState,
    annotations: list[dict[str, Any]],
    selected_annotation_key: str | None,
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> bool:
    app_state.selected_image_annotations = [
        annotation for annotation in annotations if isinstance(annotation, dict)
    ]
    app_state.selected_annotation_key = selected_annotation_key
    _rebuild_annotation_render_cache(app_state)
    app_state.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def _apply_deleted_annotations(
    window: QMainWindow,
    app_state: AppState,
    removed_entries: list[tuple[int, dict[str, Any]]],
    selected_annotation_key: str | None,
    restore: bool,
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> bool:
    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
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

    app_state.selected_image_annotations = annotations
    app_state.selected_annotation_key = selected_annotation_key
    _rebuild_annotation_render_cache(app_state)
    app_state.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def _commit_mask_edit(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    after_mask: np.ndarray,
    *,
    apply_annotation_mask_change: Callable[[QMainWindow, AppState, str, dict[str, Any]], bool],
) -> None:
    annotation_index = _find_selected_annotation_index(app_state, annotation_key)
    if annotation_index is None:
        return
    annotations = app_state.selected_image_annotations
    if annotations is None:
        return
    target = annotations[annotation_index]
    if not isinstance(target, dict):
        return
    if _annotation_primary_modality(target) != "Segmentation (mask)":
        return

    old_segmentation = target.get("segmentation")
    if not isinstance(old_segmentation, dict):
        return

    new_segmentation = _mask_array_to_coco_rle(after_mask)
    if dict(old_segmentation) == dict(new_segmentation):
        return

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = UpdateAnnotationMaskCommand(
            window,
            app_state,
            annotation_key,
            dict(old_segmentation),
            new_segmentation,
            apply_annotation_mask_change,
        )
        undo_manager.push_command(command)
        return

    apply_annotation_mask_change(window, app_state, annotation_key, new_segmentation)


def _on_bbox_geometry_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    old_bbox: tuple[float, float, float, float],
    new_bbox: tuple[float, float, float, float],
    *,
    apply_annotation_bbox_change: Callable[[QMainWindow, AppState, str, tuple[float, float, float, float]], bool],
) -> None:
    if old_bbox == new_bbox:
        return

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = UpdateAnnotationBBoxCommand(
            window,
            app_state,
            annotation_key,
            old_bbox,
            new_bbox,
            apply_annotation_bbox_change,
        )
        undo_manager.push_command(command)
        return

    apply_annotation_bbox_change(window, app_state, annotation_key, new_bbox)


def _on_polygon_geometry_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    old_polygons: list[list[tuple[float, float]]],
    new_polygons: list[list[tuple[float, float]]],
    *,
    apply_annotation_polygon_change: Callable[[QMainWindow, AppState, str, list[list[tuple[float, float]]]], bool],
) -> None:
    if old_polygons == new_polygons:
        return

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = UpdateAnnotationPolygonCommand(
            window,
            app_state,
            annotation_key,
            old_polygons,
            new_polygons,
            apply_annotation_polygon_change,
        )
        undo_manager.push_command(command)
        return

    apply_annotation_polygon_change(window, app_state, annotation_key, new_polygons)


def _on_mask_erased(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    before_mask: np.ndarray,
    after_mask: np.ndarray,
    *,
    allow_mask_tool_action: Callable[[QMainWindow, bool], bool],
    commit_mask_edit: Callable[[QMainWindow, AppState, str, np.ndarray], None],
) -> None:
    if not allow_mask_tool_action(window, False):
        return

    selected_key = app_state.selected_annotation_key
    if not isinstance(selected_key, str) or selected_key != annotation_key:
        return

    if not isinstance(before_mask, np.ndarray) or before_mask.ndim != 2:
        return
    if not isinstance(after_mask, np.ndarray) or after_mask.ndim != 2:
        return
    if np.array_equal(before_mask, after_mask):
        return

    commit_mask_edit(window, app_state, annotation_key, after_mask)


def _on_mask_brushed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
    before_mask: np.ndarray | None,
    after_mask: np.ndarray,
    *,
    allow_mask_tool_action: Callable[[QMainWindow, bool], bool],
    commit_mask_edit: Callable[[QMainWindow, AppState, str, np.ndarray], None],
    ensure_categories_list_controller: Callable[[QMainWindow, AppState], Any],
    apply_annotations_snapshot: Callable[[QMainWindow, AppState, list[dict[str, Any]], str | None], bool],
) -> str | None:
    if not allow_mask_tool_action(window, False):
        return None

    if not isinstance(after_mask, np.ndarray) or after_mask.ndim != 2:
        return None

    if isinstance(annotation_key, str):
        if isinstance(before_mask, np.ndarray) and np.array_equal(before_mask, after_mask):
            return annotation_key
        commit_mask_edit(window, app_state, annotation_key, after_mask)
        return annotation_key

    if app_state.selected_annotation_key is not None:
        return None

    if not np.any(after_mask > 0):
        return None

    selected_category_id = ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
        return None

    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]

    segmentation = _mask_array_to_coco_rle(after_mask)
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

    new_id = _next_annotation_id(annotations)
    new_annotation: dict[str, Any] = {
        "id": new_id,
        "category_id": int(selected_category_id),
        "segmentation": segmentation,
        "iscrowd": 1,
        "area": float(area),
    }

    if bbox is not None and len(bbox) == 4:
        new_annotation["bbox"] = [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])]

    selected_image_info = app_state.selected_image_info or {}
    image_id = selected_image_info.get("asset_id")
    if isinstance(image_id, int):
        new_annotation["image_id"] = image_id

    old_annotations = [dict(annotation) for annotation in annotations]
    old_selected_key = app_state.selected_annotation_key
    new_annotations = old_annotations + [new_annotation]
    new_selected_key = _annotation_visibility_key(new_annotation, len(new_annotations))

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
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
        undo_manager.push_command(command)
        return new_selected_key

    apply_annotations_snapshot(window, app_state, new_annotations, new_selected_key)
    return new_selected_key
