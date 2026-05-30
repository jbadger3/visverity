from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
from PySide6.QtWidgets import QMainWindow, QMessageBox

from visverity.annotation import annotation_controller as annotation_controller_module
from visverity.annotation.shared.annotation_identity import annotation_visibility_key, next_annotation_id
from visverity.annotation.shared.transform_utils import polygon_area, polygon_bbox
from visverity.app_state import AppState
from visverity.services.undo.undo_commands import ReplaceImageAnnotationsCommand


class AnnotationCallbacks:
    """UI callback adapter for annotation interactions from AnnotationView."""

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        *,
        annotations_list_controller: Callable[[QMainWindow], object],
        categories_list_controller: Callable[[QMainWindow, AppState], object],
        refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
        push_undo_command: Callable[[Any], None],
    ) -> None:
        self._window = window
        self._app_state = app_state
        self._annotations_list_controller = annotations_list_controller
        self._categories_list_controller = categories_list_controller
        self._refresh_annotation_visibility = refresh_annotation_visibility
        self._push_undo_command = push_undo_command

    def allow_mask_tool_action(self, show_popup: bool = True) -> bool:
        return annotation_controller_module.allow_mask_tool_action(
            self._window,
            annotations_list_controller=self._annotations_list_controller,
            show_popup=show_popup,
        )

    def apply_annotation_bbox_change(
        self,
        annotation_key: str,
        bbox: tuple[float, float, float, float],
    ) -> bool:
        return annotation_controller_module.apply_annotation_bbox_change(
            self._window,
            self._app_state,
            annotation_key,
            bbox,
            refresh_annotation_visibility=self._refresh_annotation_visibility,
        )

    def apply_annotation_mask_change(
        self,
        annotation_key: str,
        segmentation_rle: dict[str, Any],
    ) -> bool:
        return annotation_controller_module.apply_annotation_mask_change(
            self._window,
            self._app_state,
            annotation_key,
            segmentation_rle,
            refresh_annotation_visibility=self._refresh_annotation_visibility,
        )

    def apply_annotation_polygon_change(
        self,
        annotation_key: str,
        polygons: list[list[tuple[float, float]]],
    ) -> bool:
        return annotation_controller_module.apply_annotation_polygon_change(
            self._window,
            self._app_state,
            annotation_key,
            polygons,
            refresh_annotation_visibility=self._refresh_annotation_visibility,
        )

    def apply_annotations_snapshot(
        self,
        annotations: list[dict[str, Any]],
        selected_annotation_key: str | None,
    ) -> bool:
        return annotation_controller_module.apply_annotations_snapshot(
            self._window,
            self._app_state,
            annotations,
            selected_annotation_key,
            refresh_annotation_visibility=self._refresh_annotation_visibility,
        )

    def commit_mask_edit(
        self,
        annotation_key: str,
        after_mask: np.ndarray,
    ) -> None:
        annotation_controller_module.commit_mask_edit(
            self._window,
            self._app_state,
            annotation_key,
            after_mask,
            apply_annotation_mask_change=self.apply_annotation_mask_change,
            push_undo_command=self._push_undo_command,
        )

    def on_bbox_geometry_changed(
        self,
        annotation_key: str,
        old_bbox: tuple[float, float, float, float],
        new_bbox: tuple[float, float, float, float],
    ) -> None:
        annotation_controller_module.on_bbox_geometry_changed(
            self._window,
            self._app_state,
            annotation_key,
            old_bbox,
            new_bbox,
            apply_annotation_bbox_change=self.apply_annotation_bbox_change,
            push_undo_command=self._push_undo_command,
        )

    def on_polygon_geometry_changed(
        self,
        annotation_key: str,
        old_polygons: list[list[tuple[float, float]]],
        new_polygons: list[list[tuple[float, float]]],
    ) -> None:
        annotation_controller_module.on_polygon_geometry_changed(
            self._window,
            self._app_state,
            annotation_key,
            old_polygons,
            new_polygons,
            apply_annotation_polygon_change=self.apply_annotation_polygon_change,
            push_undo_command=self._push_undo_command,
        )

    def on_mask_erased(
        self,
        annotation_key: str,
        before_mask: np.ndarray,
        after_mask: np.ndarray,
    ) -> None:
        annotation_controller_module.on_mask_erased(
            self._window,
            self._app_state,
            annotation_key,
            before_mask,
            after_mask,
            allow_mask_tool_action=self.allow_mask_tool_action,
            commit_mask_edit=self.commit_mask_edit,
        )

    def on_mask_brushed(
        self,
        annotation_key: str | None,
        before_mask: np.ndarray | None,
        after_mask: np.ndarray,
    ) -> str | None:
        return annotation_controller_module.on_mask_brushed(
            self._window,
            self._app_state,
            annotation_key,
            before_mask,
            after_mask,
            allow_mask_tool_action=self.allow_mask_tool_action,
            commit_mask_edit=self.commit_mask_edit,
            categories_list_controller=self._categories_list_controller,
            apply_annotations_snapshot=self.apply_annotations_snapshot,
            push_undo_command=self._push_undo_command,
        )

    def on_bbox_prompt(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
    ) -> None:
        if self._app_state.selection.selected_image_path is None:
            return

        selected_category_id = self._categories_list_controller(
            self._window,
            self._app_state,
        ).selected_category_id()
        if selected_category_id is None:
            QMessageBox.information(
                self._window,
                "Bounding Box",
                "Please select a category for this annotation.",
            )
            return

        width = max(0.0, float(x1) - float(x0))
        height = max(0.0, float(y1) - float(y0))
        if width < 1.0 or height < 1.0:
            return

        annotations = [
            annotation
            for annotation in (self._app_state.project.selected_image_annotations or [])
            if isinstance(annotation, dict)
        ]
        new_id = next_annotation_id(annotations)

        bbox_annotation: dict[str, Any] = {
            "id": new_id,
            "category_id": int(selected_category_id),
            "bbox": [float(x0), float(y0), float(width), float(height)],
            "area": float(width * height),
            "iscrowd": 0,
        }

        selected_image_info = self._app_state.project.selected_image_info or {}
        image_id = selected_image_info.get("asset_id")
        if isinstance(image_id, int):
            bbox_annotation["image_id"] = image_id

        old_annotations = [dict(annotation) for annotation in annotations]
        old_selected_key = self._app_state.selection.selected_annotation_key
        new_annotations = old_annotations + [bbox_annotation]
        new_selected_key = annotation_visibility_key(bbox_annotation, len(new_annotations))

        command = ReplaceImageAnnotationsCommand(
            self._window,
            self._app_state,
            old_annotations,
            new_annotations,
            old_selected_key,
            new_selected_key,
            self.apply_annotations_snapshot,
            description="Add Bounding Box",
        )
        self._push_undo_command(command)

    def on_polygon_draw_start(self) -> bool:
        if self._app_state.selection.selected_image_path is None:
            return False

        selected_category_id = self._categories_list_controller(
            self._window,
            self._app_state,
        ).selected_category_id()
        if selected_category_id is None:
            QMessageBox.information(
                self._window,
                "Polygon",
                "Please select a category for this annotation.",
            )
            return False

        return True

    def on_polygon_prompt(self, points: list[tuple[float, float]]) -> None:
        if self._app_state.selection.selected_image_path is None:
            return

        if len(points) < 3:
            return

        selected_category_id = self._categories_list_controller(
            self._window,
            self._app_state,
        ).selected_category_id()
        if selected_category_id is None:
            return

        bbox = polygon_bbox([points])
        if bbox is None:
            return

        annotations = [
            annotation
            for annotation in (self._app_state.project.selected_image_annotations or [])
            if isinstance(annotation, dict)
        ]
        new_id = next_annotation_id(annotations)

        segmentation = [[coord for point in points for coord in (float(point[0]), float(point[1]))]]

        polygon_annotation: dict[str, Any] = {
            "id": new_id,
            "category_id": int(selected_category_id),
            "segmentation": segmentation,
            "bbox": [bbox[0], bbox[1], bbox[2], bbox[3]],
            "area": float(polygon_area(points)),
            "iscrowd": 0,
        }

        selected_image_info = self._app_state.project.selected_image_info or {}
        image_id = selected_image_info.get("asset_id")
        if isinstance(image_id, int):
            polygon_annotation["image_id"] = image_id

        old_annotations = [dict(annotation) for annotation in annotations]
        old_selected_key = self._app_state.selection.selected_annotation_key
        new_annotations = old_annotations + [polygon_annotation]
        new_selected_key = annotation_visibility_key(polygon_annotation, len(new_annotations))

        command = ReplaceImageAnnotationsCommand(
            self._window,
            self._app_state,
            old_annotations,
            new_annotations,
            old_selected_key,
            new_selected_key,
            self.apply_annotations_snapshot,
            description="Add Polygon",
        )
        self._push_undo_command(command)

    def find_selected_annotation_index(self, annotation_key: str) -> int | None:
        return annotation_controller_module.find_selected_annotation_index(self._app_state, annotation_key)

    def apply_deleted_annotations(
        self,
        removed_entries: list[tuple[int, dict[str, Any]]],
        selected_annotation_key: str | None,
        restore: bool,
    ) -> bool:
        return annotation_controller_module.apply_deleted_annotations(
            self._window,
            self._app_state,
            removed_entries,
            selected_annotation_key,
            restore,
            refresh_annotation_visibility=self._refresh_annotation_visibility,
        )

