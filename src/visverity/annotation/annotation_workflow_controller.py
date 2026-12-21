from __future__ import annotations

from visverity.app_support import performance_trace as perf

from copy import deepcopy
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, Callable, TYPE_CHECKING

import numpy as np
from hotcoco import mask as coco_mask
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QInputDialog, QMessageBox

from visverity.annotation.shared.annotation_identity import (
    annotation_visibility_key,
    next_annotation_id,
)
from visverity.annotation.shared.class_colors import (
    class_color_from_state,
)
from visverity.annotation.shared.transform_utils import (
    mask_array_to_coco_rle,
    polygon_area,
    polygon_bbox,
)
from visverity.annotation.types import (
    AnnotationOrigin,
    Annotation,
    BBoxAnnotation,
    MaskAnnotation,
    PolygonAnnotation,
    RLEMask,
    KeypointsAnnotation,
    BBox,
    Point,
    Polygon,
)
from visverity.annotation.shared.class_helpers import class_id_value, class_label
from visverity.annotation.shared.annotation_view_controller import (
    AnnotationViewController,
)

if TYPE_CHECKING:
    from visverity.services.app_services import AppServices
    from visverity.ui.main_window.main_window_controller import MainWindowController

from visverity.state.app_state import AppState
from visverity.dataset.workspace_dataset_protocols import WorkspaceDatasetWriteResult
from visverity.dataset.dataset import AnnotationLoadError, Dataset
from visverity.sam.sam_manager import SAM_MODELS_BY_SELECTION
from visverity.state.sam_preview_masks import CroppedPreviewMasks, iter_preview_masks
from visverity.sam.sam2_controller import SAM2Controller as SAM2Controller
from visverity.services.undo.undo_commands import (
    UpdateAnnotationBBoxCommand,
    UpdateAnnotationMaskCommand,
    UpdateAnnotationPolygonCommand,
    DeleteImageAnnotationsCommand,
    ReplaceImageAnnotationsCommand,
)
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import (
    AnnotationTableViewController,
)
from visverity.ui.main_window.annotation_view.annotation_item_presentation import (
    AnnotationItemPresentation,
)

_WRITE_FAILURE_MESSAGE = "Unable to save annotation changes."


class AnnotationWorkflowController(QObject):
    """Coordinates high-level annotation edit workflows with reactive SAM integration.

    This controller centralizes multi-step annotation actions (selection, SAM commit, bulk delete)
    and works reactively with SAMState for mask/score updates. SAMManager handles prompt/inference
    logic and updates SAMState reactively; this controller responds to those state changes via
    on-demand commit (when user clicks save) and undo/redo operations.
    """

    saveFailureStarted = Signal(object)
    saveFailureResolved = Signal(object)
    saveFailureCloseRequested = Signal(object)
    annotationLoadFailed = Signal(object, str)
    imageLoadFinished = Signal(object, object)  # Path, error | None

    def __init__(
        self,
        window: MainWindowController,
        app_state: AppState,
        *,
        app_services: AppServices,
        selected_class_id: Callable[[], int | None],
        annotations_tableview_controller: AnnotationTableViewController,
        annotation_view_controller: AnnotationViewController,
    ) -> None:
        super().__init__()
        self._window = window
        self._app_state = app_state
        self._app_services = app_services
        self._selected_class_id = selected_class_id
        self._annotations_tableview_controller = annotations_tableview_controller
        self._annotation_view_controller = annotation_view_controller
        self._wire()
        self.on_toolModeChanged(app_state.tool.current_tool_mode)

    def _wire(self) -> None:
        self._app_state.tool.toolModeChanged.connect(self.on_toolModeChanged)
        # Set up this controller to manage annotation render calls from annotation sync.
        self._app_services.annotation_sync.set_render_annotation_visibility_callback(
            self.render_annotation_visibility
        )
        self._annotation_view_controller.request_add_bbox.connect(
            self.on_request_add_bbox
        )
        self._annotation_view_controller.request_add_polygon.connect(
            self.on_request_add_polygon
        )
        self._annotation_view_controller.request_overlay_selected.connect(
            self._window.on_overlay_annotation_clicked
        )
        self._annotation_view_controller.request_update_bbox_geometry.connect(
            self.on_request_update_bbox_geometry
        )
        self._annotation_view_controller.request_update_polygon_geometry.connect(
            self.on_request_update_polygon_geometry
        )
        self._annotation_view_controller.request_add_sam_point.connect(
            self.on_request_add_sam_point
        )
        self._annotation_view_controller.request_add_sam_box.connect(
            self.on_request_add_sam_box
        )
        self._annotation_view_controller.request_reset_sam_preview.connect(
            self.on_request_reset_sam_preview
        )
        self._annotation_view_controller.set_polygon_draw_start_guard(
            self.on_request_start_polygon_draw
        )
        self._annotation_view_controller.set_mask_edit_handlers(
            can_edit_mask=lambda: self.allow_mask_tool_action(show_popup=True),
            can_create_mask=self.allow_mask_creation,
            on_request_apply_mask_brush=self.on_request_apply_mask_brush,
            on_request_apply_mask_erase=self.on_request_apply_mask_erase,
            on_request_commit_sam=self.commit_sam_preview_annotations,
        )

    class _ActiveToolKeyProxy:
        def __init__(self, handler: Any, annotation_view: Any) -> None:
            self._handler = handler
            self._annotation_view = annotation_view

        def handle_key_press(self, event: Any) -> bool:
            on_key_press = getattr(self._handler, "on_key_press", None)
            if not callable(on_key_press):
                return False
            return bool(on_key_press(self._annotation_view, event))

    def get_active_tool(self) -> Any | None:
        mode_handler_getter = getattr(
            self._annotation_view_controller, "_mode_handler", None
        )
        if not callable(mode_handler_getter):
            return None
        handler = mode_handler_getter()
        if handler is None:
            return None
        return AnnotationWorkflowController._ActiveToolKeyProxy(
            handler,
            self._annotation_view_controller.annotation_view,
        )

    @staticmethod
    def _coerce_sam_score(value: Any) -> float | None:
        if isinstance(value, bool):
            return None
        try:
            score = float(value)
        except (TypeError, ValueError):
            return None
        if not np.isfinite(score):
            return None
        return score

    def _annotations(self) -> list[Annotation]:
        return list(self._app_state.dataset.selected_image_annotations or [])

    def _rebuild_annotation_cache(self) -> list[dict[str, Any]]:
        return self._app_services.annotation_sync.annotation_cache.rebuild(
            self._annotations()
        )

    def _ensure_annotation_cache(
        self, *, allow_rebuild: bool = True
    ) -> list[dict[str, Any]]:
        return self._app_services.annotation_sync.annotation_cache.ensure(
            self._annotations(),
            allow_rebuild=allow_rebuild,
        )

    def _update_cached_annotation_entry(
        self,
        annotation_key: str,
        annotation: Annotation,
        index_1based: int,
    ) -> None:
        self._app_services.annotation_sync.annotation_cache.update_entry(
            annotation_key=annotation_key,
            annotation=annotation,
            index_1based=index_1based,
            annotations=self._annotations(),
        )

    def _undo_merge_context(
        self, annotation_key: str
    ) -> tuple[str | None, str | None, str]:
        dataset = self._app_state.dataset.current_dataset
        dataset_path = str(dataset.path) if dataset is not None else None
        image_path = self._app_state.selection.selected_image_path
        image_path_text = str(image_path) if isinstance(image_path, Path) else None
        return (dataset_path, image_path_text, annotation_key)

    def on_toolModeChanged(self, mode_name: str) -> None:
        """
        Handles the `toolModeChanged` signal from ToolState send when the
        user selects a new tool from the toolbar.
        """
        previous_mode = self._app_services.annotation_sync.state.last_tool_mode
        self._app_services.annotation_sync.state.last_tool_mode = mode_name

        self._annotation_view_controller.set_tool_mode(mode_name)

        if previous_mode == "brush" and mode_name not in {"brush", "pan_zoom"}:
            self._annotation_view_controller.flush_brush_session()
        elif mode_name == "brush":
            selected_keys = self._app_state.selection.selected_annotation_keys
            self._annotation_view_controller.prepare_brush_session(
                selected_keys[0] if len(selected_keys) == 1 else None
            )

        if mode_name not in {"sam", "pan_zoom"}:
            self._app_services.sam_manager.reset_pending_preview()

        self._app_services.annotation_sync.refresh_annotation_visibility()

    def on_request_add_bbox(self, x0: float, y0: float, x1: float, y1: float) -> None:
        if self._app_state.selection.selected_image_path is None:
            return

        selected_class_id = self._selected_class_id()
        if selected_class_id is None:
            QMessageBox.information(
                self._window,
                "Bounding Box",
                "Please select a class for this annotation.",
            )
            return

        width = max(0.0, float(x1) - float(x0))
        height = max(0.0, float(y1) - float(y0))
        if width < 1.0 or height < 1.0:
            return

        annotations = self._annotations()
        new_id = next_annotation_id(annotations)
        selected_image_info = self._app_state.dataset.selected_image_info
        image_id = selected_image_info.id if selected_image_info is not None else None
        bbox_annotation = BBoxAnnotation(
            id=new_id,
            image_id=image_id if isinstance(image_id, int) else None,
            class_id=int(selected_class_id),
            bbox=(float(x0), float(y0), float(width), float(height)),
            area=float(width * height),
        )

        old_annotations = list(annotations)
        old_selected_keys = list(self._app_state.selection.selected_annotation_keys)
        new_annotations = old_annotations + [bbox_annotation]
        new_selected_key = annotation_visibility_key(
            bbox_annotation, len(new_annotations)
        )

        command = ReplaceImageAnnotationsCommand(
            old_annotations,
            new_annotations,
            old_selected_keys,
            [new_selected_key],
            partial(
                self._apply_annotations_snapshot,
                restoration_image_path=self._app_state.selection.selected_image_path,
                restoration_media_id=self._selected_media_id_for_writes(),
            ),
            description="Add Bounding Box",
            media_id=self._selected_media_id_for_writes(),
            image_path=self._app_state.selection.selected_image_path,
        )
        self._app_services.undo_manager.push_command(command)

    def on_request_start_polygon_draw(self) -> bool:
        if self._app_state.selection.selected_image_path is None:
            return False

        selected_class_id = self._selected_class_id()
        if selected_class_id is None:
            QMessageBox.information(
                self._window,
                "Polygon",
                "Please select a class for this annotation.",
            )
            return False

        return True

    def on_request_add_polygon(self, points: list[tuple[float, float]]) -> None:
        if self._app_state.selection.selected_image_path is None:
            return

        if len(points) < 3:
            return

        selected_class_id = self._selected_class_id()
        if selected_class_id is None:
            return

        bbox = polygon_bbox([points])
        if bbox is None:
            return

        annotations = self._annotations()
        new_id = next_annotation_id(annotations)
        selected_image_info = self._app_state.dataset.selected_image_info
        image_id = selected_image_info.id if selected_image_info is not None else None
        polygon_annotation = PolygonAnnotation(
            id=new_id,
            image_id=image_id if isinstance(image_id, int) else None,
            class_id=int(selected_class_id),
            segmentation=(tuple((float(x), float(y)) for x, y in points),),
            bbox=(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])),
            area=float(polygon_area(points)),
        )

        old_annotations = list(annotations)
        old_selected_keys = list(self._app_state.selection.selected_annotation_keys)
        new_annotations = old_annotations + [polygon_annotation]
        new_selected_key = annotation_visibility_key(
            polygon_annotation, len(new_annotations)
        )

        command = ReplaceImageAnnotationsCommand(
            old_annotations,
            new_annotations,
            old_selected_keys,
            [new_selected_key],
            partial(
                self._apply_annotations_snapshot,
                restoration_image_path=self._app_state.selection.selected_image_path,
                restoration_media_id=self._selected_media_id_for_writes(),
            ),
            description="Add Polygon",
            media_id=self._selected_media_id_for_writes(),
            image_path=self._app_state.selection.selected_image_path,
        )
        self._app_services.undo_manager.push_command(command)

    def allow_mask_tool_action(self, show_popup: bool = True) -> bool:
        controller = self._annotations_tableview_controller
        selected_keys = controller.selected_annotation_keys()
        if len(selected_keys) <= 1:
            return True

        if show_popup:
            QMessageBox.information(
                self._window,
                "Mask Tools",
                "There are multiple annotations selected. Select a single annotation or none to use brush/eraser.",
            )
        return False

    def allow_mask_creation(self) -> bool:
        if self._selected_class_id() is not None:
            return True

        QMessageBox.information(
            self._window,
            "Brush",
            "Please select a class for this annotation.",
        )
        return False

    def _selected_media_id_for_writes(self) -> int | None:
        return self._app_state.selected_annotation_media_id()

    def _write_annotation_snapshot(
        self,
        dataset: Dataset | None,
        media_id: int | None,
        annotations: list[Annotation],
        reason: str,
        undo_annotations: tuple[Annotation, ...],
        image_path: Path | None,
    ) -> WorkspaceDatasetWriteResult:
        workspace_view = self._app_state.workspace_dataset_view
        if dataset is not None and undo_annotations:
            if image_path is None:
                raise ValueError("Cannot restore annotations without a selected image")
            if media_id is not None:
                index = dataset.get_index()
                try:
                    media = index.get_media(media_id)
                finally:
                    index.close()
                if media is None:
                    raise ValueError(f"Unknown dataset media ID: {media_id}")
            else:
                media = dataset.find_media_by_path(image_path)
            if media is not None:
                annotation_path = dataset.annotation_path_for_media(media)
            else:
                annotation_path = dataset.annotation_path_for_image(image_path)
            with dataset._allow_undo_annotation_assignments(
                annotation_path, undo_annotations
            ):
                return workspace_view.replace_annotations(
                    media_id=media_id, annotations=annotations, reason=reason
                )
        return workspace_view.replace_annotations(
            media_id=media_id, annotations=annotations, reason=reason
        )

    def _resolve_annotation_save_failure(
        self,
        dataset: Dataset | None,
        media_id: int | None,
        annotations: list[Annotation],
        error: str | None,
        preexisting_suspension: bool,
        undo_annotations: tuple[Annotation, ...] = (),
        image_path: Path | None = None,
    ) -> bool:
        if isinstance(dataset, Dataset) and dataset.annotation_load_error is not None:
            self.annotationLoadFailed.emit(dataset, dataset.annotation_load_error)
            return False
        snapshot = deepcopy(annotations)
        message = error or _WRITE_FAILURE_MESSAGE
        self.saveFailureStarted.emit(dataset)
        while True:
            choice = QMessageBox.critical(
                self._window,
                "Unable to Save Annotations",
                f"{message}\n\nRetry the save, or close the dataset. "
                "Closing discards unsaved edits; if the file was saved but the "
                "index update failed, the index may need to be rebuilt.",
                QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Close,
                QMessageBox.StandardButton.Retry,
            )
            if choice != QMessageBox.StandardButton.Retry:
                self.saveFailureCloseRequested.emit(dataset)
                return False
            if self._app_state.dataset.current_dataset is not dataset:
                QMessageBox.critical(
                    self._window,
                    "Unable to Retry",
                    "The active dataset changed. The annotation changes could not be saved.",
                )
                self.saveFailureCloseRequested.emit(dataset)
                return False
            workspace_view = self._app_state.workspace_dataset_view
            if preexisting_suspension and workspace_view.suspended:
                message = (
                    "Wait for the current dataset operation to finish before retrying."
                )
                continue
            suspended = workspace_view.suspended
            workspace_view.set_suspended(False)
            saved = False
            try:
                result = self._write_annotation_snapshot(
                    dataset,
                    media_id,
                    deepcopy(snapshot),
                    "Retry annotation save",
                    undo_annotations,
                    image_path,
                )
            except Exception as exc:
                message = str(exc) or _WRITE_FAILURE_MESSAGE
            else:
                saved = result.ok
                if not saved:
                    message = result.error or _WRITE_FAILURE_MESSAGE
            finally:
                workspace_view.set_suspended(suspended)
            if saved:
                self.saveFailureResolved.emit(dataset)
                return True

    def _persist_annotations_replace(
        self,
        *,
        reason: str,
        undo_annotations: tuple[Annotation, ...] = (),
        restoration_image_path: Path | None = None,
        restoration_media_id: int | None = None,
    ) -> bool:
        annotations = self._app_state.dataset.selected_image_annotations
        if annotations is None:
            return False
        dataset = self._app_state.dataset.current_dataset
        media_id = self._selected_media_id_for_writes()
        suspended = self._app_state.workspace_dataset_view.suspended
        image_path = restoration_image_path
        try:
            if undo_annotations and (
                (restoration_media_id is not None and restoration_media_id != media_id)
                or (
                    restoration_media_id is None
                    and restoration_image_path
                    != self._app_state.selection.selected_image_path
                )
            ):
                raise ValueError(
                    "Cannot restore archived class annotations for another image"
                )
            result = self._write_annotation_snapshot(
                dataset, media_id, annotations, reason, undo_annotations, image_path
            )
        except Exception as exc:
            return self._resolve_annotation_save_failure(
                dataset,
                media_id,
                annotations,
                str(exc),
                suspended,
                undo_annotations,
                image_path,
            )
        return result.ok or self._resolve_annotation_save_failure(
            dataset,
            media_id,
            annotations,
            result.error,
            suspended,
            undo_annotations,
            image_path,
        )

    def _persist_annotation_patch(
        self,
        *,
        annotation_key: str,
        annotation: Annotation,
    ) -> bool:
        dataset = self._app_state.dataset.current_dataset
        media_id = self._selected_media_id_for_writes()
        annotations = self._app_state.dataset.selected_image_annotations or []
        suspended = self._app_state.workspace_dataset_view.suspended
        try:
            result = self._app_state.workspace_dataset_view.update_annotation(
                media_id=media_id,
                annotation_key=annotation_key,
                annotation=annotation,
            )
        except Exception as exc:
            return self._resolve_annotation_save_failure(
                dataset, media_id, annotations, str(exc), suspended
            )
        return result.ok or self._resolve_annotation_save_failure(
            dataset, media_id, annotations, result.error, suspended
        )

    def _apply_annotations_snapshot(
        self,
        annotations: list[Annotation],
        selected_annotation_keys: list[str],
        restored_annotations: tuple[Annotation, ...] = (),
        *,
        restoration_image_path: Path | None = None,
        restoration_media_id: int | None = None,
    ) -> bool:
        self._app_state.dataset.selected_image_annotations = list(annotations)
        self._app_state.selection.selected_annotation_keys = list(
            selected_annotation_keys
        )
        self._rebuild_annotation_cache()
        self._app_state.dataset.is_dirty = True

        saved = self._persist_annotations_replace(
            reason="Replace annotations",
            undo_annotations=self._archived_restorations(restored_annotations),
            restoration_image_path=restoration_image_path,
            restoration_media_id=restoration_media_id,
        )
        self.render_annotation_visibility()
        return saved

    def _apply_deleted_annotations(
        self,
        removed_entries: list[tuple[int, Annotation]],
        selected_annotation_keys: list[str],
        restore: bool,
        *,
        restoration_image_path: Path | None = None,
        restoration_media_id: int | None = None,
    ) -> bool:
        annotations = self._annotations()

        if restore:
            for index, annotation in sorted(removed_entries, key=lambda item: item[0]):
                insert_index = max(0, min(int(index), len(annotations)))
                annotations.insert(insert_index, annotation)
        else:
            for index, _annotation in sorted(
                removed_entries, key=lambda item: item[0], reverse=True
            ):
                remove_index = int(index)
                if 0 <= remove_index < len(annotations):
                    del annotations[remove_index]

        self._app_state.dataset.selected_image_annotations = annotations
        self._app_state.selection.selected_annotation_keys = list(
            selected_annotation_keys
        )
        self._rebuild_annotation_cache()
        self._app_state.dataset.is_dirty = True

        restored = (
            tuple(annotation for _index, annotation in removed_entries)
            if restore
            else ()
        )
        saved = self._persist_annotations_replace(
            reason="Delete annotations",
            undo_annotations=self._archived_restorations(restored),
            restoration_image_path=restoration_image_path,
            restoration_media_id=restoration_media_id,
        )
        self.render_annotation_visibility()
        return saved

    def _archived_restorations(
        self, annotations: tuple[Annotation, ...]
    ) -> tuple[Annotation, ...]:
        archived_ids = {
            class_id_value(class_def)
            for class_def in self._app_state.dataset.classes
            if class_def.get("is_archived", False)
        }
        return tuple(
            annotation
            for annotation in annotations
            if getattr(annotation, "class_id", None) in archived_ids
        )

    def _find_selected_annotation_index(self, annotation_key: str) -> int | None:
        annotations = self._app_state.dataset.selected_image_annotations or []
        for index, annotation in enumerate(annotations, start=1):
            if annotation_visibility_key(annotation, index) == annotation_key:
                return index - 1
        return None

    def apply_annotation_bbox_change(
        self,
        annotation_key: str,
        bbox: tuple[float, float, float, float],
    ) -> bool:
        annotation_index = self._find_selected_annotation_index(annotation_key)
        if annotation_index is None:
            return False

        annotations = self._app_state.dataset.selected_image_annotations
        if annotations is None:
            return False

        target = annotations[annotation_index]
        if not isinstance(target, BBoxAnnotation):
            return False

        x, y, w, h = (float(value) for value in bbox)
        updated = replace(target, bbox=(x, y, w, h))
        annotations[annotation_index] = updated
        self._update_cached_annotation_entry(
            annotation_key, updated, annotation_index + 1
        )
        self._app_state.dataset.is_dirty = True

        saved = self._persist_annotation_patch(
            annotation_key=annotation_key,
            annotation=updated,
        )
        self.render_annotation_visibility()
        return saved

    def apply_annotation_mask_change(
        self,
        annotation_key: str,
        segmentation_rle: RLEMask,
    ) -> bool:
        annotation_index = self._find_selected_annotation_index(annotation_key)
        if annotation_index is None:
            return False

        annotations = self._app_state.dataset.selected_image_annotations
        if annotations is None:
            return False

        target = annotations[annotation_index]
        if not isinstance(target, MaskAnnotation):
            return False

        updated_bbox = target.bbox
        updated_area = target.area
        segmentation_payload = {
            "size": list(segmentation_rle.size),
            "counts": segmentation_rle.counts,
        }
        try:
            new_bbox = coco_mask.toBbox(segmentation_payload)  # type: ignore
            if new_bbox is not None and len(new_bbox) == 4:
                updated_bbox = (
                    float(new_bbox[0]),
                    float(new_bbox[1]),
                    float(new_bbox[2]),
                    float(new_bbox[3]),
                )
        except Exception:
            pass

        try:
            new_area = coco_mask.area(segmentation_payload)  # type: ignore
            if isinstance(new_area, np.ndarray):
                new_area = float(new_area.item()) if new_area.size else 0.0
            updated_area = float(new_area)
        except Exception:
            pass

        updated = replace(
            target, segmentation=segmentation_rle, bbox=updated_bbox, area=updated_area
        )
        annotations[annotation_index] = updated
        self._update_cached_annotation_entry(
            annotation_key, updated, annotation_index + 1
        )
        self._app_state.dataset.is_dirty = True

        saved = self._persist_annotation_patch(
            annotation_key=annotation_key,
            annotation=updated,
        )
        self.render_annotation_visibility()
        return saved

    def apply_annotation_polygon_change(
        self,
        annotation_key: str,
        polygons: list[list[tuple[float, float]]],
    ) -> bool:
        annotation_index = self._find_selected_annotation_index(annotation_key)
        if annotation_index is None:
            return False

        annotations = self._app_state.dataset.selected_image_annotations
        if annotations is None:
            return False

        target = annotations[annotation_index]
        if not isinstance(target, PolygonAnnotation):
            return False

        normalized_polygons: list[Polygon] = []
        for polygon in polygons:
            if not isinstance(polygon, list) or len(polygon) < 3:
                continue
            points: list[tuple[float, float]] = []
            for point in polygon:
                if not isinstance(point, tuple) or len(point) != 2:
                    continue
                x, y = point
                points.append((float(x), float(y)))
            if len(points) >= 3:
                normalized_polygons.append(tuple(points))

        if not normalized_polygons:
            return False

        polygon_lists = [list(polygon) for polygon in normalized_polygons]
        bbox = polygon_bbox(polygon_lists)
        if bbox is None:
            return False
        area = sum(polygon_area(polygon) for polygon in polygon_lists)
        updated = replace(
            target,
            segmentation=tuple(normalized_polygons),
            bbox=(bbox[0], bbox[1], bbox[2], bbox[3]),
            area=float(area),
        )
        annotations[annotation_index] = updated
        self._update_cached_annotation_entry(
            annotation_key, updated, annotation_index + 1
        )
        self._app_state.dataset.is_dirty = True

        saved = self._persist_annotation_patch(
            annotation_key=annotation_key,
            annotation=updated,
        )
        self.render_annotation_visibility()
        return saved

    def commit_mask_edit(
        self,
        annotation_key: str,
        after_mask: np.ndarray,
    ) -> None:
        annotation_index = self._find_selected_annotation_index(annotation_key)
        if annotation_index is None:
            return
        annotations = self._app_state.dataset.selected_image_annotations
        if annotations is None:
            return
        target = annotations[annotation_index]
        if not isinstance(target, MaskAnnotation):
            return

        old_segmentation = target.segmentation

        new_segmentation = mask_array_to_coco_rle(after_mask)
        if old_segmentation == new_segmentation:
            return

        command = UpdateAnnotationMaskCommand(
            annotation_key,
            old_segmentation,
            new_segmentation,
            self.apply_annotation_mask_change,
            media_id=self._selected_media_id_for_writes(),
            image_path=self._app_state.selection.selected_image_path,
        )
        self._app_services.undo_manager.push_command(command)

    def on_request_update_bbox_geometry(
        self,
        annotation_key: str,
        old_bbox: tuple[float, float, float, float],
        new_bbox: tuple[float, float, float, float],
    ) -> None:
        if old_bbox == new_bbox:
            return

        command = UpdateAnnotationBBoxCommand(
            annotation_key,
            old_bbox,
            new_bbox,
            self.apply_annotation_bbox_change,
            merge_context=self._undo_merge_context(annotation_key),
            media_id=self._selected_media_id_for_writes(),
            image_path=self._app_state.selection.selected_image_path,
        )
        self._app_services.undo_manager.push_command(command)

    def on_request_update_polygon_geometry(
        self,
        annotation_key: str,
        old_polygons: list[list[tuple[float, float]]],
        new_polygons: list[list[tuple[float, float]]],
    ) -> None:
        if old_polygons == new_polygons:
            return

        command = UpdateAnnotationPolygonCommand(
            annotation_key,
            old_polygons,
            new_polygons,
            self.apply_annotation_polygon_change,
            merge_context=self._undo_merge_context(annotation_key),
            media_id=self._selected_media_id_for_writes(),
            image_path=self._app_state.selection.selected_image_path,
        )
        self._app_services.undo_manager.push_command(command)

    def on_request_apply_mask_erase(
        self,
        annotation_key: str,
        before_mask: np.ndarray,
        after_mask: np.ndarray,
    ) -> None:
        if not self.allow_mask_tool_action(False):
            return

        if not isinstance(before_mask, np.ndarray) or before_mask.ndim != 2:
            return
        if not isinstance(after_mask, np.ndarray) or after_mask.ndim != 2:
            return
        if np.array_equal(before_mask, after_mask):
            return

        self.commit_mask_edit(annotation_key, after_mask)

    def on_request_apply_mask_brush(
        self,
        annotation_key: str | None,
        before_mask: np.ndarray | None,
        after_mask: np.ndarray,
    ) -> str | None:
        if not isinstance(after_mask, np.ndarray) or after_mask.ndim != 2:
            return None

        if isinstance(annotation_key, str):
            if isinstance(before_mask, np.ndarray) and np.array_equal(
                before_mask, after_mask
            ):
                return annotation_key
            self.commit_mask_edit(annotation_key, after_mask)
            return annotation_key

        if not self.allow_mask_tool_action(False):
            return None

        if len(self._app_state.selection.selected_annotation_keys) > 0:
            return None

        if not np.any(after_mask > 0):
            return None

        selected_class_id = self._selected_class_id()
        if selected_class_id is None:
            return None

        annotations = self._annotations()

        segmentation = mask_array_to_coco_rle(after_mask)
        segmentation_payload = {
            "size": list(segmentation.size),
            "counts": segmentation.counts,
        }
        try:
            bbox = coco_mask.toBbox(segmentation_payload)  # type: ignore
        except Exception:
            bbox = None
        try:
            area = coco_mask.area(segmentation_payload)  # type: ignore
        except Exception:
            area = 0.0

        if isinstance(area, np.ndarray):
            area = float(area.item()) if area.size else 0.0

        new_id = next_annotation_id(annotations)
        bbox_value = None
        if bbox is not None and len(bbox) == 4:
            bbox_value = (
                float(bbox[0]),
                float(bbox[1]),
                float(bbox[2]),
                float(bbox[3]),
            )

        selected_image_info = self._app_state.dataset.selected_image_info
        image_id = selected_image_info.id if selected_image_info is not None else None
        new_annotation = MaskAnnotation(
            id=new_id,
            image_id=image_id if isinstance(image_id, int) else None,
            class_id=int(selected_class_id),
            segmentation=segmentation,
            bbox=bbox_value,
            area=float(area),
            iscrowd=True,
        )

        old_annotations = list(annotations)
        old_selected_keys = list(self._app_state.selection.selected_annotation_keys)
        new_annotations = old_annotations + [new_annotation]
        new_selected_key = annotation_visibility_key(
            new_annotation, len(new_annotations)
        )

        command = ReplaceImageAnnotationsCommand(
            old_annotations,
            new_annotations,
            old_selected_keys,
            [new_selected_key],
            partial(
                self._apply_annotations_snapshot,
                restoration_image_path=self._app_state.selection.selected_image_path,
                restoration_media_id=self._selected_media_id_for_writes(),
            ),
            description="Add Mask Annotation",
            media_id=self._selected_media_id_for_writes(),
            image_path=self._app_state.selection.selected_image_path,
        )
        self._app_services.undo_manager.push_command(command)
        return new_selected_key

    def on_request_add_sam_point(self, x: float, y: float, label: str) -> None:
        model_spec = SAM_MODELS_BY_SELECTION.get(
            (self._app_state.sam.sam_model_id, self._app_state.sam.sam_variant_id)
        )
        if model_spec is not None and model_spec[0].architecture_id == "sam3":
            return
        self._app_services.sam_manager.add_point_prompt(x, y, label)

    def on_request_add_sam_box(
        self, x0: float, y0: float, x1: float, y1: float, label: str
    ) -> None:
        self._app_services.sam_manager.add_box_prompt(x0, y0, x1, y1, label)

    def on_request_reset_sam_preview(self) -> None:
        if self._app_services.sam_manager.reset_pending_preview():
            self._app_services.annotation_sync.refresh_annotation_visibility()

    @perf.timed("render.selected_image")
    def render_selected_image(
        self, image_path: Path | None, *, media_id: int | None = None
    ) -> bool:
        result = self._app_state.workspace_dataset_view.load_media(
            media_path=image_path
        )
        if result.error is not None:
            media = (
                self._app_state.workspace_dataset_view.resolve_media(
                    media_id=media_id, media_path=image_path
                )
                if image_path is not None
                else None
            )
            message = result.error
            if media is not None and media.is_linked:
                message += "\nRight-click the image in the media browser to relink."
            self._annotation_view_controller.show_unavailable_image(message)
            self._window.statusBar().showMessage(result.error.replace("\n", " "), 5000)
        elif result.pixmap is None:
            self._annotation_view_controller.clear_image()
        else:
            self._annotation_view_controller.set_image(result.pixmap)

        if image_path is not None:
            self.imageLoadFinished.emit(image_path, result.error)
        return result.error is None

    def _sam_label_with_score(self, score: float | None) -> str:
        if score is None:
            return "SAM"
        return f"SAM {score:.3f}"

    def _visible_annotations_for_selected_image(
        self, hidden_class_ids: set[int]
    ) -> list[tuple[str, Annotation]]:
        if self._app_state.selection.selected_image_path is None:
            return []

        entries = self._ensure_annotation_cache(allow_rebuild=False)
        class_visibility = self._app_state.dataset.class_visibility or {}
        annotation_visibility = self._app_state.dataset.annotation_visibility or {}
        visible_annotations: list[tuple[str, Annotation]] = []
        for entry in entries:
            class_id = entry.get("class_id")
            if class_id in hidden_class_ids:
                continue
            if class_id is not None and not class_visibility.get(class_id, True):
                continue
            annotation_key = entry.get("annotation_key")
            if not isinstance(annotation_key, str):
                continue
            annotation_visibility.setdefault(annotation_key, True)
            if annotation_visibility.get(annotation_key, True):
                annotation = entry.get("annotation")
                if not isinstance(annotation, Annotation):
                    continue
                visible_annotations.append((annotation_key, annotation))

        self._app_state.dataset.annotation_visibility = annotation_visibility

        return visible_annotations

    def render_annotation_visibility(self) -> None:
        annotations_controller = self._annotations_tableview_controller
        if self._app_state.selection.selected_image_path is None:
            annotations_controller.clear()
            self._annotation_view_controller.clear_overlays()
            return

        class_names = {
            class_id_value(class_def): (
                class_label(class_def, class_id_value(class_def) or 0)
                + (" (archived)" if class_def.get("is_archived", False) else "")
            )
            for class_def in (self._app_state.dataset.classes or [])
            if class_id_value(class_def) is not None
        }
        hidden_class_ids = {
            class_id
            for class_def in self._app_state.dataset.classes
            if class_def.get("is_archived", False)
            and (class_id := class_id_value(class_def)) is not None
        }
        if self._app_state.dataset.show_archived_annotations:
            hidden_class_ids.clear()
        show_class_names = self._app_state.viewport.show_class_names
        show_anno_ids = self._app_state.viewport.show_annotation_ids
        marker_alpha = round((self._app_state.viewport.marker_opacity / 100.0) * 255)
        entries = self._ensure_annotation_cache(allow_rebuild=False)
        annotation_visibility = self._app_state.dataset.annotation_visibility or {}
        visible_annotations = self._visible_annotations_for_selected_image(
            hidden_class_ids
        )

        rows: list[tuple[str, bool, str, str, str, str]] = []
        entry_by_key: dict[str, dict[str, Any]] = {}
        hidden_keys: set[str] = set()
        for entry in entries:
            annotation_key = entry.get("annotation_key")
            if not isinstance(annotation_key, str):
                continue
            if entry.get("class_id") in hidden_class_ids:
                hidden_keys.add(annotation_key)
                continue
            entry_by_key[annotation_key] = entry
            class_id = entry.get("class_id")
            class_name = class_names.get(class_id, "?!")
            annotation_visible = annotation_visibility.setdefault(annotation_key, True)
            annotation_id = entry.get("annotation_id")
            if not isinstance(annotation_id, str):
                annotation_id = ""
            annotation_type = entry.get("annotation_type")
            if not isinstance(annotation_type, str):
                annotation_type = "unknown"
            annotation_payload = entry.get("annotation")
            annotation_score = (
                annotation_payload.score
                if isinstance(annotation_payload, Annotation)
                else None
            )
            score_text = (
                f"{annotation_score:.4f}" if annotation_score is not None else ""
            )
            rows.append(
                (
                    annotation_key,
                    annotation_visible,
                    annotation_id,
                    class_name,
                    annotation_type,
                    score_text,
                )
            )

        selected_annotation_keys = annotations_controller.selected_annotation_keys()
        if not selected_annotation_keys:
            selected_annotation_keys = list(
                self._app_state.selection.selected_annotation_keys
            )
        filtered_selection = [
            key for key in selected_annotation_keys if key not in hidden_keys
        ]
        selection_changed = filtered_selection != selected_annotation_keys
        selected_annotation_keys = filtered_selection
        selected_annotation_key_set = set(selected_annotation_keys)

        overlays: list[
            tuple[BBoxAnnotation | None, BBox | None, AnnotationItemPresentation]
        ] = []
        polygon_overlays: list[
            tuple[
                PolygonAnnotation | None,
                tuple[Polygon, ...] | None,
                AnnotationItemPresentation,
            ]
        ] = []
        mask_overlays: list[
            tuple[
                MaskAnnotation | None,
                np.ndarray,
                Point | None,
                Point | None,
                Point,
                AnnotationItemPresentation,
            ]
        ] = []
        point_overlays: list[
            tuple[KeypointsAnnotation | None, Point, AnnotationItemPresentation]
        ] = []
        for annotation_key, _ in visible_annotations:
            entry = entry_by_key.get(annotation_key)
            if entry is None:
                continue
            class_id = entry.get("class_id")
            class_name = class_names.get(class_id, "?!") if show_class_names else ""
            color = class_color_from_state(self._app_state, class_id)
            color.setAlpha(marker_alpha)
            anno_id = entry.get("annotation_id")
            anno_id_label = (
                anno_id if show_anno_ids and isinstance(anno_id, str) else ""
            )
            annotation_payload = entry.get("annotation")
            label_text = class_name if show_class_names else ""
            is_selected = annotation_key in selected_annotation_key_set
            overlay_color = QColor(color)
            if is_selected:
                overlay_color.setAlpha(min(255, int(marker_alpha * 1.45)))
            else:
                overlay_color.setAlpha(max(0, int(marker_alpha * 0.75)))
            modality = entry.get("primary_modality")

            bbox = entry.get("bbox")
            _polygons = entry.get("polygons")
            _polygon_anchor = entry.get("polygon_anchor")
            _segmentation = entry.get("segmentation")
            mask_array = entry.get("mask_array")
            mask_origin = entry.get("mask_origin")
            mask_anchor = entry.get("mask_anchor")
            mask_pixel_anchor = entry.get("mask_pixel_anchor")
            keypoint_anchor = entry.get("keypoint_anchor")

            if modality == "Bounding Box" and isinstance(
                annotation_payload, BBoxAnnotation
            ):
                presentation = AnnotationItemPresentation(
                    annotation_key=annotation_key,
                    label=label_text,
                    anno_id=anno_id_label,
                    color=overlay_color,
                    selected=is_selected,
                    interactive=True,
                )
                overlays.append(
                    (annotation_payload, annotation_payload.bbox, presentation)
                )

            if modality == "Segmentation (polygon)" and isinstance(
                annotation_payload, PolygonAnnotation
            ):
                presentation = AnnotationItemPresentation(
                    annotation_key=annotation_key,
                    label=label_text,
                    anno_id=anno_id_label,
                    color=overlay_color,
                    selected=is_selected,
                    interactive=True,
                )
                polygon_overlays.append(
                    (annotation_payload, annotation_payload.segmentation, presentation)
                )

            if (
                modality == "Segmentation (mask)"
                and isinstance(annotation_payload, MaskAnnotation)
                and isinstance(mask_array, np.ndarray)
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
                id_anchor = (
                    mask_pixel_anchor if isinstance(mask_pixel_anchor, tuple) else None
                )
                if id_anchor is None:
                    id_anchor = mask_anchor if isinstance(mask_anchor, tuple) else None
                if id_anchor is None and bbox is not None:
                    id_anchor = (bbox[0] + bbox[2] / 2.0, bbox[1] + bbox[3] / 2.0)
                if label_anchor is None:
                    label_anchor = id_anchor
                presentation = AnnotationItemPresentation(
                    annotation_key=annotation_key,
                    label=label_text,
                    anno_id=anno_id_label,
                    color=overlay_color,
                    selected=is_selected,
                    interactive=True,
                )
                mask_overlays.append(
                    (
                        annotation_payload,
                        mask_array,
                        label_anchor,
                        id_anchor,
                        mask_origin if isinstance(mask_origin, tuple) else (0.0, 0.0),
                        presentation,
                    )
                )

            if (
                modality == "Keypoints"
                and isinstance(annotation_payload, KeypointsAnnotation)
                and isinstance(keypoint_anchor, tuple)
            ):
                presentation = AnnotationItemPresentation(
                    annotation_key=annotation_key,
                    anno_id=anno_id_label,
                    color=overlay_color,
                    interactive=True,
                )
                point_overlays.append(
                    (annotation_payload, keypoint_anchor, presentation)
                )

        self._app_state.dataset.annotation_visibility = annotation_visibility

        with perf.span("render.annotation_table_update", row_count=len(rows)):
            annotations_controller.set_annotations(rows, selected_annotation_keys)
        if selection_changed:
            annotations_controller.selectedAnnotationsChanged.emit(
                selected_annotation_keys
            )

        for prompt_index, sam_box_prompt in enumerate(
            self._app_state.sam.sam_box_prompts
        ):
            x0, y0, x1, y1, prompt_label = sam_box_prompt
            width = max(0.0, float(x1) - float(x0))
            height = max(0.0, float(y1) - float(y0))
            if width > 0.0 and height > 0.0:
                prompt_color = QColor("#FF4040" if prompt_label == "neg" else "#00FF00")
                prompt_color.setAlpha(min(255, int(marker_alpha * 1.15)))
                presentation = AnnotationItemPresentation(
                    annotation_key=f"sam_box_prompt:{prompt_index}",
                    label=("SAM -" if prompt_label == "neg" else "SAM +")
                    if show_class_names
                    else "",
                    color=prompt_color,
                    interactive=True,
                )
                overlays.append(
                    (
                        None,
                        (float(x0), float(y0), float(width), float(height)),
                        presentation,
                    )
                )

        sam_preview_masks = self._app_state.sam.sam_current_masks
        preview_scores = self._app_state.sam.sam_current_scores
        review_selection = self._app_state.sam.sam_review_selection
        active_mask_index = self._app_state.sam.sam_review_active_mask_index
        review_row_index = 0
        if isinstance(sam_preview_masks, (np.ndarray, CroppedPreviewMasks)):
            preview_color = QColor("#00FF00")
            preview_color.setAlpha(min(255, int(marker_alpha * 1.15)))
            for mask_index, sam_preview_mask, source_origin in iter_preview_masks(
                sam_preview_masks
            ):
                if (
                    not isinstance(sam_preview_mask, np.ndarray)
                    or sam_preview_mask.ndim != 2
                ):
                    continue
                is_visible = True
                if review_row_index < len(review_selection):
                    is_visible = bool(review_selection[review_row_index])
                if not is_visible:
                    if np.any(sam_preview_mask > 0):
                        review_row_index += 1
                    continue
                ys, xs = np.nonzero(sam_preview_mask)
                if not ys.size or (
                    sam_preview_mask.dtype.kind not in "ub"
                    and not np.any(sam_preview_mask > 0)
                ):
                    continue
                review_row_index += 1
                anchor = (
                    float(np.mean(xs)) + source_origin[0],
                    float(np.mean(ys)) + source_origin[1],
                )
                min_y, max_y = int(ys.min()), int(ys.max())
                min_x, max_x = int(xs.min()), int(xs.max())
                preview_score: float | None = None
                if mask_index < len(preview_scores):
                    preview_score = self._coerce_sam_score(preview_scores[mask_index])
                preview_label = (
                    (
                        self._sam_label_with_score(preview_score)
                        if mask_index == 0
                        else "SAM"
                    )
                    if show_class_names
                    else ""
                )
                presentation = AnnotationItemPresentation(
                    annotation_key=f"sam_preview:{mask_index}",
                    label=preview_label,
                    color=preview_color,
                    selected=bool(active_mask_index == mask_index),
                    interactive=True,
                )
                mask_overlays.append(
                    (
                        None,
                        np.asarray(
                            sam_preview_mask[min_y : max_y + 1, min_x : max_x + 1],
                            dtype=np.uint8,
                        ),
                        anchor,
                        anchor,
                        (
                            float(min_x + source_origin[0]),
                            float(min_y + source_origin[1]),
                        ),
                        presentation,
                    )
                )

        self._annotation_view_controller.set_bbox_overlays(overlays)
        trace_request_id = (
            self._app_services.sam_manager.trace_preview_request_id(sam_preview_masks)
            if perf.enabled()
            and isinstance(sam_preview_masks, (np.ndarray, CroppedPreviewMasks))
            else None
        )
        with perf.request_context(trace_request_id):
            self._annotation_view_controller.set_segmentation_overlays(
                polygon_overlays, mask_overlays
            )
        self._annotation_view_controller.set_point_overlays(point_overlays)
        sam_prompts = [
            prompt
            for prompt in (self._app_state.sam.sam_point_prompts or [])
            if isinstance(prompt, tuple) and len(prompt) == 3
        ]
        self._annotation_view_controller.annotation_view.set_sam_prompt_overlays(
            sam_prompts
        )

    def update_selected_image(
        self,
        image_path: Path | None,
        *,
        media_id: int | None = None,
        refresh_annotation_visibility: Callable[[], None],
        queue_render_cache_rebuild: Callable[[], None],
    ) -> None:
        self._app_state.selection.selected_image_path = image_path
        self._app_state.dataset.selected_annotation_path = None
        self._app_state.dataset.selected_image_info = None
        self._app_state.dataset.selected_image_annotations = []
        self._app_state.selection.selected_annotation_keys = []
        self._app_state.dataset.annotation_visibility = {}
        self._app_services.annotation_sync.annotation_cache.clear()
        self._app_state.sam.sam_point_prompts = []
        self._app_state.sam.sam_box_prompt = None
        self._app_state.sam.sam_current_masks = None
        self._app_state.sam.sam_current_scores = []
        self._app_state.sam.sam_review_selection = []
        self._app_state.sam.sam_review_active_mask_index = None

        image_loaded = self.render_selected_image(image_path, media_id=media_id)
        refresh_annotation_visibility()
        if image_loaded:
            self.load_selected_image_data(image_path, media_id=media_id)
        else:
            self._app_state.workspace_dataset_view.select_media(None)
        queue_render_cache_rebuild()

    @perf.timed("annotation_load.selected_data")
    def load_selected_image_data(
        self, image_path: Path | None, *, media_id: int | None = None
    ) -> None:
        self._app_state.dataset.selected_annotation_path = None
        self._app_state.dataset.selected_image_info = None
        self._app_state.dataset.selected_image_annotations = []

        dataset = self._app_state.dataset.current_dataset
        if image_path is None or dataset is None:
            return

        workspace_dataset_view = self._app_state.workspace_dataset_view
        media_item = workspace_dataset_view.resolve_media(
            media_id=media_id, media_path=image_path
        )
        if media_item is None:
            return

        try:
            snapshot = workspace_dataset_view.select_media(
                media_item.media_id, reload=True
            )
        except AnnotationLoadError as exc:
            self.annotationLoadFailed.emit(dataset, str(exc))
            return
        except ValueError as exc:
            self._window.statusBar().showMessage(str(exc), 5000)
            return

        if snapshot is None:
            return

        self._app_state.dataset.selected_annotation_path = snapshot.annotation_path
        selected_annotations = list(snapshot.annotations)
        self._app_state.dataset.selected_image_annotations = selected_annotations
        self._app_state.dataset.selected_image_info = snapshot.image_info
        if perf.enabled():
            perf.event(
                "annotation_load.annotations_applied",
                annotation_count=len(selected_annotations),
                mask_count=sum(
                    isinstance(annotation, MaskAnnotation)
                    for annotation in selected_annotations
                ),
            )

    def change_selected_annotation_class(self) -> None:
        selected_keys = (
            self._annotations_tableview_controller.selected_annotation_keys()
        )
        if len(selected_keys) != 1:
            return
        selected_key = selected_keys[0]

        classes = [
            class_label
            for class_label in (self._app_state.dataset.classes or [])
            if isinstance(class_label, dict)
        ]
        class_options: list[tuple[str, int]] = []
        for class_def in classes:
            if class_def.get("is_archived", False):
                continue
            class_id = class_id_value(class_def)
            if class_id is None:
                continue
            class_name = class_label(class_def, class_id)
            class_options.append((f"{class_id}: {class_name}", int(class_id)))

        if not class_options:
            QMessageBox.information(
                self._window,
                "Change Class",
                "No classes are available.",
            )
            return

        annotation_index = self._find_selected_annotation_index(selected_key)
        if annotation_index is None:
            return

        annotations = self._annotations()
        if annotation_index < 0 or annotation_index >= len(annotations):
            return

        selected_annotation = annotations[annotation_index]
        current_class_id = getattr(selected_annotation, "class_id", None)
        if current_class_id is None:
            return

        labels = [option[0] for option in class_options]
        selected_index = 0
        for index, (_, class_id) in enumerate(class_options):
            if current_class_id == class_id:
                selected_index = index
                break

        selected_label, accepted = QInputDialog.getItem(
            self._window,
            "Change Class",
            "Select a new class:",
            labels,
            selected_index,
            False,
        )
        if not accepted:
            return

        selected_class_id: int | None = None
        for label, class_id in class_options:
            if label == selected_label:
                selected_class_id = class_id
                break
        if selected_class_id is None or selected_class_id == current_class_id:
            return

        old_annotations = list(annotations)
        new_annotations = list(annotations)
        updated_annotation = replace(
            selected_annotation, class_id=int(selected_class_id)
        )
        new_annotations[annotation_index] = updated_annotation
        selected_annotation_keys = list(
            self._app_state.selection.selected_annotation_keys
        )

        command = ReplaceImageAnnotationsCommand(
            old_annotations,
            new_annotations,
            selected_annotation_keys,
            list(selected_annotation_keys),
            partial(
                self._apply_annotations_snapshot,
                restoration_image_path=self._app_state.selection.selected_image_path,
                restoration_media_id=self._selected_media_id_for_writes(),
            ),
            description="Change Annotation Class",
            media_id=self._selected_media_id_for_writes(),
            image_path=self._app_state.selection.selected_image_path,
        )
        self._app_services.undo_manager.push_command(command)

    def commit_sam_preview_annotations(self) -> None:
        preview_masks = self._app_state.sam.sam_current_masks
        preview_masks_with_scores: list[tuple[int, np.ndarray, float | None]] = []
        preview_scores = self._app_state.sam.sam_current_scores
        for mask_index, mask_candidate, _origin in iter_preview_masks(preview_masks):
            if mask_candidate.ndim != 2 or not np.any(mask_candidate > 0):
                continue
            score_value: float | None = None
            if mask_index < len(preview_scores):
                score_value = self._coerce_sam_score(preview_scores[mask_index])
            preview_masks_with_scores.append((mask_index, mask_candidate, score_value))

        if not preview_masks_with_scores:
            return

        review_selection = self._app_state.sam.sam_review_selection
        if len(review_selection) != len(preview_masks_with_scores):
            QMessageBox.information(
                self._window,
                "SAM",
                "SAM review selection is out of sync. Please review selections and try again.",
            )
            return

        selected_preview_masks = [
            item
            for item, is_selected in zip(preview_masks_with_scores, review_selection)
            if bool(is_selected)
        ]

        if not selected_preview_masks:
            return

        selected_class_id = self._selected_class_id()
        if selected_class_id is None:
            QMessageBox.information(
                self._window,
                "SAM",
                "Please select a class for this annotation.",
            )
            return

        annotations = self._annotations()
        old_annotations = list(annotations)
        old_selected_keys = list(self._app_state.selection.selected_annotation_keys)
        new_annotations = list(old_annotations)

        selected_image_info = self._app_state.dataset.selected_image_info
        image_id = selected_image_info.id if selected_image_info is not None else None

        last_added_annotation: Annotation | None = None
        next_id = next_annotation_id(annotations)
        for mask_index, preview_mask, preview_score in selected_preview_masks:
            if isinstance(preview_masks, CroppedPreviewMasks):
                preview_mask = preview_masks.full_mask(mask_index)
            segmentation = mask_array_to_coco_rle(preview_mask)
            segmentation_payload = {
                "size": list(segmentation.size),
                "counts": segmentation.counts,
            }
            try:
                bbox = coco_mask.toBbox(segmentation_payload)  # type: ignore
            except Exception:
                bbox = None
            try:
                area = coco_mask.area(segmentation_payload)  # type: ignore
            except Exception:
                area = 0.0
            if isinstance(area, np.ndarray):
                area = float(area.item()) if area.size else 0.0

            bbox_value = None
            if bbox is not None and len(bbox) == 4:
                bbox_value = (
                    float(bbox[0]),
                    float(bbox[1]),
                    float(bbox[2]),
                    float(bbox[3]),
                )
            sam_origin = AnnotationOrigin(
                kind="model",
                id=str(self._app_state.sam.sam_model_id),
                version=str(self._app_state.sam.sam_variant_id),
            )
            sam_annotation = MaskAnnotation(
                id=int(next_id),
                image_id=image_id if isinstance(image_id, int) else None,
                class_id=int(selected_class_id),
                segmentation=segmentation,
                bbox=bbox_value,
                area=float(area),
                iscrowd=True,
                score=preview_score,
                source_type="sam_annotation",
                origin=sam_origin,
            )

            new_annotations.append(sam_annotation)
            last_added_annotation = sam_annotation
            next_id += 1

        new_selected_keys = list(old_selected_keys)
        if last_added_annotation is not None:
            new_selected_keys = [
                annotation_visibility_key(last_added_annotation, len(new_annotations))
            ]

        # controller = self._sam2_controller_getter()
        sam_manager = self._app_services.sam_manager
        sam_manager.clear_prompts()

        # if isinstance(controller, SAM2Controller):
        #    controller.clear_prompts()
        self._app_state.sam.sam_point_prompts = []
        self._app_state.sam.sam_box_prompt = None
        self._app_state.sam.sam_current_masks = None
        self._app_state.sam.sam_current_scores = []
        self._app_state.sam.sam_review_selection = []
        self._app_state.sam.sam_review_active_mask_index = None

        command = ReplaceImageAnnotationsCommand(
            old_annotations,
            new_annotations,
            old_selected_keys,
            new_selected_keys,
            partial(
                self._apply_annotations_snapshot,
                restoration_image_path=self._app_state.selection.selected_image_path,
                restoration_media_id=self._selected_media_id_for_writes(),
            ),
            description="Add SAM Annotation",
            media_id=self._selected_media_id_for_writes(),
            image_path=self._app_state.selection.selected_image_path,
        )
        self._app_services.undo_manager.push_command(command)

    def replace_annotations(self, new_annotations: list[Annotation]) -> None:
        old_annotations = self._annotations()
        old_selected_keys = list(self._app_state.selection.selected_annotation_keys)
        new_selected_keys: list[str] = []
        if new_annotations:
            new_selected_keys = [
                annotation_visibility_key(new_annotations[-1], len(new_annotations))
            ]

        command = ReplaceImageAnnotationsCommand(
            old_annotations,
            new_annotations,
            old_selected_keys,
            new_selected_keys,
            partial(
                self._apply_annotations_snapshot,
                restoration_image_path=self._app_state.selection.selected_image_path,
                restoration_media_id=self._selected_media_id_for_writes(),
            ),
            description="Replace Annotations",
            media_id=self._selected_media_id_for_writes(),
            image_path=self._app_state.selection.selected_image_path,
        )
        self._app_services.undo_manager.push_command(command)

    def delete_selected_annotations(self) -> None:
        controller = self._annotations_tableview_controller
        selected_keys = [
            key for key in controller.selected_annotation_keys() if isinstance(key, str)
        ]
        if not selected_keys:
            return

        selected_key_set = set(selected_keys)
        annotations = self._annotations()
        if not annotations:
            return

        old_selected_keys = list(self._app_state.selection.selected_annotation_keys)

        removed_entries: list[tuple[int, Annotation]] = []
        removed_count = 0
        for index, annotation in enumerate(annotations, start=1):
            annotation_key = annotation_visibility_key(annotation, index)
            if annotation_key in selected_key_set:
                removed_count += 1
                removed_entries.append((index - 1, annotation))

        if removed_count <= 0:
            return

        new_selected_keys = [
            key for key in old_selected_keys if key not in selected_key_set
        ]

        description = (
            "Delete Annotation"
            if removed_count == 1
            else f"Delete {removed_count} Annotations"
        )
        command = DeleteImageAnnotationsCommand(
            removed_entries,
            old_selected_keys,
            new_selected_keys,
            partial(
                self._apply_deleted_annotations,
                restoration_image_path=self._app_state.selection.selected_image_path,
                restoration_media_id=self._selected_media_id_for_writes(),
            ),
            description=description,
            media_id=self._selected_media_id_for_writes(),
            image_path=self._app_state.selection.selected_image_path,
        )
        self._app_services.undo_manager.push_command(command)
