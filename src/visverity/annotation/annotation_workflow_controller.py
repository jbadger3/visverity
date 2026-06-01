from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import numpy as np
from pycocotools import mask as coco_mask
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QInputDialog, QMainWindow, QMessageBox

from visverity.annotation.annotation_cache_service import ensure_annotation_render_cache
from visverity.annotation.shared.annotation_identity import (
    annotation_visibility_key,
    next_annotation_id,
)
from visverity.annotation.shared.annotation_modalities import (
    annotation_primary_modality,
)
from visverity.annotation.shared.category_colors import (
    category_color_from_state,
)
from visverity.annotation.shared.transform_utils import (
    mask_array_to_coco_rle,
)
from visverity.annotation.shared.category_helpers import category_id_value, category_label
from visverity.annotation.annotation_io_controller import AnnotationIOController
from visverity.app_state import AppState
from visverity.sam.sam2.sam2_controller import SAM2Controller
from visverity.services.undo.undo_commands import (
    DeleteImageAnnotationsCommand,
    ReplaceImageAnnotationsCommand,
)
from visverity.ui.main_window.annotation_view.annotation_view import AnnotationView


class AnnotationWorkflowController:
    """Coordinates high-level annotation edit workflows with reactive SAM integration.

    This controller centralizes multi-step annotation actions (selection, SAM commit, bulk delete)
    and works reactively with SAMState for mask/score updates. SAMManager handles prompt/inference
    logic and updates SAMState reactively; this controller responds to those state changes via
    on-demand commit (when user clicks save) and undo/redo operations.
    """

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        *,
        categories_list_controller: Callable[[QMainWindow, AppState], Any],
        annotations_list_controller: Callable[[QMainWindow], Any],
        find_selected_annotation_index: Callable[[AppState, str], int | None],
        apply_annotations_snapshot: Callable[
            [list[dict[str, Any]], str | None],
            bool,
        ],
        apply_deleted_annotations: Callable[
            [list[tuple[int, dict[str, Any]]], str | None, bool],
            bool,
        ],
        coerce_sam_score: Callable[[Any], float | None],
        update_change_annotation_category_button_state: Callable[[], None],
        push_undo_command: Callable[[Any], None],
        sam2_controller_getter: Callable[[], Any],
        annotation_io_controller: AnnotationIOController | None = None,
    ) -> None:
        self._window = window
        self._app_state = app_state
        self._categories_list_controller = categories_list_controller
        self._annotations_list_controller = annotations_list_controller
        self._find_selected_annotation_index = find_selected_annotation_index
        self._apply_annotations_snapshot = apply_annotations_snapshot
        self._apply_deleted_annotations = apply_deleted_annotations
        self._coerce_sam_score = coerce_sam_score
        self._update_change_annotation_category_button_state = update_change_annotation_category_button_state
        self._push_undo_command = push_undo_command
        self._sam2_controller_getter = sam2_controller_getter
        self._annotation_io_controller = annotation_io_controller or AnnotationIOController()
        self._on_bbox_prompt_adapter: Callable[[float, float, float, float], None] | None = None
        self._on_polygon_draw_start_adapter: Callable[[], bool] | None = None
        self._on_polygon_prompt_adapter: Callable[[list[tuple[float, float]]], None] | None = None
        self._on_sam_point_prompt_adapter: Callable[[float, float, str], None] | None = None
        self._on_sam_box_prompt_adapter: Callable[[float, float, float, float], None] | None = None
        self._on_sam_reset_requested_adapter: Callable[[], None] | None = None

    def configure_interaction_adapters(
        self,
        *,
        on_bbox_prompt: Callable[[float, float, float, float], None] | None = None,
        on_polygon_draw_start: Callable[[], bool] | None = None,
        on_polygon_prompt: Callable[[list[tuple[float, float]]], None] | None = None,
        on_sam_point_prompt: Callable[[float, float, str], None] | None = None,
        on_sam_box_prompt: Callable[[float, float, float, float], None] | None = None,
        on_sam_reset_requested: Callable[[], None] | None = None,
    ) -> None:
        self._on_bbox_prompt_adapter = on_bbox_prompt
        self._on_polygon_draw_start_adapter = on_polygon_draw_start
        self._on_polygon_prompt_adapter = on_polygon_prompt
        self._on_sam_point_prompt_adapter = on_sam_point_prompt
        self._on_sam_box_prompt_adapter = on_sam_box_prompt
        self._on_sam_reset_requested_adapter = on_sam_reset_requested

    def on_bbox_prompt(self, x0: float, y0: float, x1: float, y1: float) -> None:
        if self._on_bbox_prompt_adapter is None:
            return
        self._on_bbox_prompt_adapter(x0, y0, x1, y1)

    def on_polygon_draw_start(self) -> bool:
        if self._on_polygon_draw_start_adapter is None:
            return False
        return bool(self._on_polygon_draw_start_adapter())

    def on_polygon_prompt(self, points: list[tuple[float, float]]) -> None:
        if self._on_polygon_prompt_adapter is None:
            return
        self._on_polygon_prompt_adapter(points)

    def on_sam_point_prompt(self, x: float, y: float, label: str) -> None:
        if self._on_sam_point_prompt_adapter is None:
            return
        self._on_sam_point_prompt_adapter(x, y, label)

    def on_sam_box_prompt(self, x0: float, y0: float, x1: float, y1: float) -> None:
        if self._on_sam_box_prompt_adapter is None:
            return
        self._on_sam_box_prompt_adapter(x0, y0, x1, y1)

    def on_sam_reset_requested(self) -> None:
        if self._on_sam_reset_requested_adapter is None:
            return
        self._on_sam_reset_requested_adapter()

    def render_selected_image(self, image_path: Path | None) -> None:
        annotation_view = self._window.findChild(AnnotationView, "annotationView")
        if annotation_view is None:
            return

        result = self._annotation_io_controller.load_image(image_path)
        if result.pixmap is None:
            annotation_view.clear_image()
        else:
            annotation_view.set_image(result.pixmap)

        if result.error is not None:
            self._window.statusBar().showMessage(result.error, 5000)

    def _sam_label_with_score(self, score: float | None) -> str:
        if score is None:
            return "SAM"
        return f"SAM {score:.3f}"

    def _visible_annotations_for_selected_image(self) -> list[tuple[str, dict[str, Any]]]:
        if self._app_state.selection.selected_image_path is None:
            return []

        entries = ensure_annotation_render_cache(self._app_state, allow_rebuild=False)
        category_visibility = self._app_state.project.category_visibility or {}
        annotation_visibility = self._app_state.project.annotation_visibility or {}
        modality_visibility = self._app_state.project.modality_visibility or {}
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

        self._app_state.project.annotation_visibility = annotation_visibility

        return visible_annotations

    def refresh_annotation_visibility(self) -> None:
        annotations_controller = self._annotations_list_controller(self._window)
        if self._app_state.selection.selected_image_path is None:
            annotations_controller.clear()
            annotation_view = self._window.findChild(AnnotationView, "annotationView")
            if annotation_view is not None:
                annotation_view.clear_overlays()
            return

        category_names = {
            category_id_value(category): category_label(category, category_id_value(category) or 0)
            for category in (self._app_state.project.categories or [])
            if category_id_value(category) is not None
        }
        show_category_names = self._app_state.viewport.show_category_names
        show_anno_ids = self._app_state.viewport.show_annotation_ids
        marker_alpha = round((self._app_state.viewport.marker_opacity / 100.0) * 255)
        entries = ensure_annotation_render_cache(self._app_state, allow_rebuild=False)
        annotation_visibility = self._app_state.project.annotation_visibility or {}
        modality_visibility = self._app_state.project.modality_visibility or {}
        visible_annotations = self._visible_annotations_for_selected_image()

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
        if not selected_annotation_keys and isinstance(self._app_state.selection.selected_annotation_key, str):
            selected_annotation_keys = [self._app_state.selection.selected_annotation_key]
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
            color = category_color_from_state(self._app_state, category_id)
            color.setAlpha(marker_alpha)
            anno_id = entry.get("annotation_id")
            anno_id_label = anno_id if show_anno_ids and isinstance(anno_id, str) else ""
            annotation_payload = entry.get("annotation")
            source_type = annotation_payload.get("source_type") if isinstance(annotation_payload, dict) else None
            _ = source_type == "sam_annotation"
            label_text = category_name if show_category_names else ""
            is_selected = annotation_key in selected_annotation_key_set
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

        self._app_state.project.annotation_visibility = annotation_visibility

        annotations_controller.set_rows(rows, selected_annotation_keys)

        annotation_view = self._window.findChild(AnnotationView, "annotationView")
        if annotation_view is not None:
            sam_box_prompt = self._app_state.sam.sam_box_prompt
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

            sam_preview_mask = self._app_state.sam.sam_current_mask
            if isinstance(sam_preview_mask, np.ndarray) and sam_preview_mask.ndim == 2 and np.any(sam_preview_mask > 0):
                preview_color = QColor("#00FF00")
                preview_color.setAlpha(min(255, int(marker_alpha * 1.15)))
                preview_label = self._sam_label_with_score(self._coerce_sam_score(self._app_state.sam.sam_current_score))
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

            annotation_view.set_bbox_overlays(overlays)
            annotation_view.set_segmentation_overlays(polygon_overlays, mask_overlays)
            annotation_view.set_point_overlays(point_overlays)
            sam_prompts = [
                prompt
                for prompt in (self._app_state.sam.sam_point_prompts or [])
                if isinstance(prompt, tuple) and len(prompt) == 3
            ]
            annotation_view.set_sam_prompt_overlays(sam_prompts)

    def update_selected_image(
        self,
        image_path: Path | None,
        *,
        refresh_annotation_visibility: Callable[[], None],
        queue_render_cache_rebuild: Callable[[], None],
    ) -> None:
        self._app_state.selection.selected_image_path = image_path
        self._app_state.project.selected_annotation_path = None
        self._app_state.project.selected_image_info = None
        self._app_state.project.selected_image_annotations = []
        self._app_state.selection.selected_annotation_key = None
        self._app_state.project.annotation_visibility = {}
        self._app_state.project.annotation_render_entries = None
        self._app_state.project.annotation_render_index_by_key = None
        self._app_state.sam.sam_point_prompts = []
        self._app_state.sam.sam_box_prompt = None
        self._app_state.sam.sam_current_mask = None
        self._app_state.sam.sam_current_score = None

        self.render_selected_image(image_path)
        refresh_annotation_visibility()
        self.load_selected_image_data(image_path)
        queue_render_cache_rebuild()

    def load_selected_image_data(self, image_path: Path | None) -> None:
        self._app_state.project.selected_annotation_path = None
        self._app_state.project.selected_image_info = None
        self._app_state.project.selected_image_annotations = []

        project = self._app_state.project.current_project
        if image_path is None or project is None:
            return

        annotation_result = self._annotation_io_controller.load_annotations_for_image(project, image_path)
        self._app_state.project.selected_annotation_path = annotation_result.annotation_path
        self._app_state.project.selected_image_annotations = list(annotation_result.annotations)

        if annotation_result.error is not None:
            self._window.statusBar().showMessage(annotation_result.error, 5000)

        image_info_result = self._annotation_io_controller.load_image_info_for_image(project, image_path)
        self._app_state.project.selected_image_info = image_info_result.payload
        if image_info_result.error is not None:
            self._window.statusBar().showMessage(image_info_result.error, 5000)

    def change_selected_annotation_category(self) -> None:
        selected_key = self._app_state.selection.selected_annotation_key
        if not isinstance(selected_key, str):
            self._update_change_annotation_category_button_state()
            return

        categories = [
            category
            for category in (self._app_state.project.categories or [])
            if isinstance(category, dict)
        ]
        category_options: list[tuple[str, int]] = []
        for category in categories:
            category_id = category_id_value(category)
            if category_id is None:
                continue
            category_name = category_label(category, category_id)
            category_options.append((f"{category_id}: {category_name}", int(category_id)))

        if not category_options:
            QMessageBox.information(
                self._window,
                "Change Category",
                "No categories are available.",
            )
            return

        annotation_index = self._find_selected_annotation_index(self._app_state, selected_key)
        if annotation_index is None:
            self._update_change_annotation_category_button_state()
            return

        annotations = [
            annotation
            for annotation in (self._app_state.project.selected_image_annotations or [])
            if isinstance(annotation, dict)
        ]
        if annotation_index < 0 or annotation_index >= len(annotations):
            return

        selected_annotation = annotations[annotation_index]
        current_category_id = category_id_value(selected_annotation)

        labels = [option[0] for option in category_options]
        selected_index = 0
        for index, (_, category_id) in enumerate(category_options):
            if current_category_id == category_id:
                selected_index = index
                break

        selected_label, accepted = QInputDialog.getItem(
            self._window,
            "Change Category",
            "Select a new category:",
            labels,
            selected_index,
            False,
        )
        if not accepted:
            return

        selected_category_id: int | None = None
        for label, category_id in category_options:
            if label == selected_label:
                selected_category_id = category_id
                break
        if selected_category_id is None or selected_category_id == current_category_id:
            return

        old_annotations = [dict(annotation) for annotation in annotations]
        new_annotations = [dict(annotation) for annotation in annotations]
        updated_annotation = dict(new_annotations[annotation_index])
        updated_annotation["category_id"] = int(selected_category_id)
        new_annotations[annotation_index] = updated_annotation
        selected_annotation_key = self._app_state.selection.selected_annotation_key

        command = ReplaceImageAnnotationsCommand(
            self._window,
            self._app_state,
            old_annotations,
            new_annotations,
            selected_annotation_key,
            selected_annotation_key,
            self._apply_annotations_snapshot,
            description="Change Annotation Category",
        )
        self._push_undo_command(command)

    def commit_sam_preview_annotation(self) -> None:
        preview_mask = self._app_state.sam.sam_current_mask
        preview_score = self._coerce_sam_score(self._app_state.sam.sam_current_score)
        if (
            not isinstance(preview_mask, np.ndarray)
            or preview_mask.ndim != 2
            or not np.any(preview_mask > 0)
        ):
            return

        selected_category_id = self._categories_list_controller(
            self._window,
            self._app_state,
        ).selected_category_id()
        if selected_category_id is None:
            QMessageBox.information(
                self._window,
                "SAM",
                "Please select a category for this annotation.",
            )
            return

        annotations = [
            annotation
            for annotation in (self._app_state.project.selected_image_annotations or [])
            if isinstance(annotation, dict)
        ]
        segmentation = mask_array_to_coco_rle(preview_mask)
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
        sam_annotation: dict[str, Any] = {
            "id": new_id,
            "category_id": int(selected_category_id),
            "segmentation": segmentation,
            "iscrowd": 1,
            "area": float(area),
            "score": preview_score,
            "source_type": "sam_annotation",
        }
        if bbox is not None and len(bbox) == 4:
            sam_annotation["bbox"] = [
                float(bbox[0]),
                float(bbox[1]),
                float(bbox[2]),
                float(bbox[3]),
            ]

        selected_image_info = self._app_state.project.selected_image_info or {}
        image_id = selected_image_info.get("asset_id")
        if isinstance(image_id, int):
            sam_annotation["image_id"] = image_id

        old_annotations = [dict(annotation) for annotation in annotations]
        old_selected_key = self._app_state.selection.selected_annotation_key
        new_annotations = old_annotations + [sam_annotation]
        new_selected_key = annotation_visibility_key(sam_annotation, len(new_annotations))

        controller = self._sam2_controller_getter()
        if isinstance(controller, SAM2Controller):
            controller.clear_prompts()
        self._app_state.sam.sam_point_prompts = []
        self._app_state.sam.sam_box_prompt = None
        self._app_state.sam.sam_current_mask = None
        self._app_state.sam.sam_current_score = None

        command = ReplaceImageAnnotationsCommand(
            self._window,
            self._app_state,
            old_annotations,
            new_annotations,
            old_selected_key,
            new_selected_key,
            self._apply_annotations_snapshot,
            description="Add SAM Annotation",
        )
        self._push_undo_command(command)

    def delete_selected_annotations(self) -> None:
        controller = self._annotations_list_controller(self._window)
        selected_keys = [
            key
            for key in controller.selected_annotation_keys()
            if isinstance(key, str)
        ]
        if not selected_keys:
            return

        selected_key_set = set(selected_keys)
        annotations = [
            annotation
            for annotation in (self._app_state.project.selected_image_annotations or [])
            if isinstance(annotation, dict)
        ]
        if not annotations:
            return

        old_selected_key = self._app_state.selection.selected_annotation_key

        removed_entries: list[tuple[int, dict[str, Any]]] = []
        removed_count = 0
        for index, annotation in enumerate(annotations, start=1):
            annotation_key = annotation_visibility_key(annotation, index)
            if annotation_key in selected_key_set:
                removed_count += 1
                removed_entries.append((index - 1, dict(annotation)))

        if removed_count <= 0:
            return

        new_selected_key = old_selected_key
        if isinstance(old_selected_key, str) and old_selected_key in selected_key_set:
            new_selected_key = None

        description = (
            "Delete Annotation"
            if removed_count == 1
            else f"Delete {removed_count} Annotations"
        )
        command = DeleteImageAnnotationsCommand(
            self._window,
            self._app_state,
            removed_entries,
            old_selected_key,
            new_selected_key,
            self._apply_deleted_annotations,
            description=description,
        )
        self._push_undo_command(command)