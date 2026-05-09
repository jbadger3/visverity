from __future__ import annotations

from typing import Any, Callable

import numpy as np
from pycocotools import mask as coco_mask
from PySide6.QtWidgets import QInputDialog, QMainWindow, QMessageBox

from visverity.annotation.annotation import (
    _annotation_visibility_key,
    _category_id_value,
    _category_label,
    _mask_array_to_coco_rle,
    _next_annotation_id,
)
from visverity.app_state import AppState
from visverity.sam.sam2.sam2_controller import SAM2Controller
from visverity.undo_commands import (
    DeleteImageAnnotationsCommand,
    ReplaceImageAnnotationsCommand,
)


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
        ensure_categories_list_controller: Callable[[QMainWindow, AppState], Any],
        ensure_annotations_list_controller: Callable[[QMainWindow], Any],
        find_selected_annotation_index: Callable[[AppState, str], int | None],
        apply_annotations_snapshot: Callable[
            [QMainWindow, AppState, list[dict[str, Any]], str | None],
            bool,
        ],
        apply_deleted_annotations: Callable[
            [QMainWindow, AppState, list[tuple[int, dict[str, Any]]], str | None, bool],
            bool,
        ],
        coerce_sam_score: Callable[[Any], float | None],
        update_change_annotation_category_button_state: Callable[[QMainWindow, AppState], None],
    ) -> None:
        self._window = window
        self._app_state = app_state
        self._ensure_categories_list_controller = ensure_categories_list_controller
        self._ensure_annotations_list_controller = ensure_annotations_list_controller
        self._find_selected_annotation_index = find_selected_annotation_index
        self._apply_annotations_snapshot = apply_annotations_snapshot
        self._apply_deleted_annotations = apply_deleted_annotations
        self._coerce_sam_score = coerce_sam_score
        self._update_change_annotation_category_button_state = update_change_annotation_category_button_state

    def change_selected_annotation_category(self) -> None:
        selected_key = self._app_state.selected_annotation_key
        if not isinstance(selected_key, str):
            self._update_change_annotation_category_button_state(self._window, self._app_state)
            return

        categories = [
            category
            for category in (self._app_state.categories or [])
            if isinstance(category, dict)
        ]
        category_options: list[tuple[str, int]] = []
        for category in categories:
            category_id = _category_id_value(category)
            if category_id is None:
                continue
            category_name = _category_label(category, category_id)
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
            self._update_change_annotation_category_button_state(self._window, self._app_state)
            return

        annotations = [
            annotation
            for annotation in (self._app_state.selected_image_annotations or [])
            if isinstance(annotation, dict)
        ]
        if annotation_index < 0 or annotation_index >= len(annotations):
            return

        selected_annotation = annotations[annotation_index]
        current_category_id = _category_id_value(selected_annotation)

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
        selected_annotation_key = self._app_state.selected_annotation_key

        undo_manager = getattr(self._window, "undo_manager", None)
        if undo_manager is not None:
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
            undo_manager.push_command(command)
            return

        self._apply_annotations_snapshot(
            self._window,
            self._app_state,
            new_annotations,
            selected_annotation_key,
        )

    def commit_sam_preview_annotation(self) -> None:
        preview_mask = self._app_state.sam_current_mask
        preview_score = self._coerce_sam_score(self._app_state.sam_current_score)
        if (
            not isinstance(preview_mask, np.ndarray)
            or preview_mask.ndim != 2
            or not np.any(preview_mask > 0)
        ):
            return

        selected_category_id = self._ensure_categories_list_controller(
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
            for annotation in (self._app_state.selected_image_annotations or [])
            if isinstance(annotation, dict)
        ]
        segmentation = _mask_array_to_coco_rle(preview_mask)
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

        selected_image_info = self._app_state.selected_image_info or {}
        image_id = selected_image_info.get("asset_id")
        if isinstance(image_id, int):
            sam_annotation["image_id"] = image_id

        old_annotations = [dict(annotation) for annotation in annotations]
        old_selected_key = self._app_state.selected_annotation_key
        new_annotations = old_annotations + [sam_annotation]
        new_selected_key = _annotation_visibility_key(sam_annotation, len(new_annotations))

        controller = getattr(self._window, "_sam2_controller", None)
        if isinstance(controller, SAM2Controller):
            controller.clear_prompts()
        self._app_state.sam_point_prompts = []
        self._app_state.sam_box_prompt = None
        self._app_state.sam_current_mask = None
        self._app_state.sam_current_score = None

        undo_manager = getattr(self._window, "undo_manager", None)
        if undo_manager is not None:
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
            undo_manager.push_command(command)
            return

        self._apply_annotations_snapshot(
            self._window,
            self._app_state,
            new_annotations,
            new_selected_key,
        )

    def delete_selected_annotations(self) -> None:
        controller = self._ensure_annotations_list_controller(self._window)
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
            for annotation in (self._app_state.selected_image_annotations or [])
            if isinstance(annotation, dict)
        ]
        if not annotations:
            return

        old_selected_key = self._app_state.selected_annotation_key

        removed_entries: list[tuple[int, dict[str, Any]]] = []
        removed_count = 0
        for index, annotation in enumerate(annotations, start=1):
            annotation_key = _annotation_visibility_key(annotation, index)
            if annotation_key in selected_key_set:
                removed_count += 1
                removed_entries.append((index - 1, dict(annotation)))

        if removed_count <= 0:
            return

        new_selected_key = old_selected_key
        if isinstance(old_selected_key, str) and old_selected_key in selected_key_set:
            new_selected_key = None

        undo_manager = getattr(self._window, "undo_manager", None)
        description = (
            "Delete Annotation"
            if removed_count == 1
            else f"Delete {removed_count} Annotations"
        )
        if undo_manager is not None:
            command = DeleteImageAnnotationsCommand(
                self._window,
                self._app_state,
                removed_entries,
                old_selected_key,
                new_selected_key,
                self._apply_deleted_annotations,
                description=description,
            )
            undo_manager.push_command(command)
            return

        self._apply_deleted_annotations(
            self._window,
            self._app_state,
            removed_entries,
            new_selected_key,
            False,
        )
