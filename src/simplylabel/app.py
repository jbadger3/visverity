from __future__ import annotations

import sys
from functools import partial
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import numpy as np
from pycocotools import mask as coco_mask
from PySide6.QtCore import (
    QObject,
    QEventLoop,
    QStandardPaths,
    QThread,
    QTimer,
    Qt,
    Signal,
    Slot,
)
from PySide6.QtGui import QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
)

from simplylabel.app_context import AppContext
from simplylabel.annotation import (
    _annotation_visibility_key,
    _mask_array_to_coco_rle,
    _next_annotation_id,
)
from simplylabel.annotation_cache_service import (
    _shutdown_annotation_cache_executor,
)
from simplylabel.controllers import annotation_controller as annotation_controller_module
from simplylabel.controllers import category_controller as category_controller_module
from simplylabel.controllers import project_controller as project_controller_module
from simplylabel.sam.sam2.sam2_controller import SAM2Controller
from simplylabel.ui.annotation_view import AnnotationView
from simplylabel.ui.dialogs import LicenseAgreementDialog, NewProjectDialog
from simplylabel.ui.list_controllers import (
    AnnotationListController,
    CategoryListController,
    ImageListController,
    ModalityListController,
)
from simplylabel.ui import ui_initialization as ui_initialization_module
from simplylabel.ui import settings_binding as settings_binding_module
from simplylabel.ui import toolbars as ui_toolbars_module
from simplylabel.project import Project
from simplylabel.recent_projects import RecentProjectsManager
import simplylabel.resources_rc  # noqa: F401  registers bundled Qt resources
from simplylabel.sam.sam2.sam2_models import SAM2_MODELS
from simplylabel.state import AppState
from simplylabel.undo_commands import DeleteImageAnnotationsCommand, ReplaceImageAnnotationsCommand
from simplylabel.undo_manager import UndoManager


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}

SETTINGS_SHOW_CATEGORY_NAMES = "display/show_category_names"
SETTINGS_SHOW_ANNOTATION_IDS = "display/show_annotation_ids"
SETTINGS_MARKER_OPACITY = "display/marker_opacity"
SETTINGS_WINDOW_WIDTH = "window/width"
SETTINGS_WINDOW_HEIGHT = "window/height"
SETTINGS_BRUSH_SIZE = "tools/brush_size"
SETTINGS_ERASER_SIZE = "tools/eraser_size"
SETTINGS_SAM_MODEL = "tools/sam_model"
SETTINGS_SAM_INPUT_MODE = "tools/sam_input_mode"
SETTINGS_SAM_POINT_LABEL = "tools/sam_point_label"
SETTINGS_SAM_PROMPT = "tools/sam_prompt"
SETTINGS_ACCEPTED_APP_LICENSE = "licenses/accepted_app"
SETTINGS_ACCEPTED_SAM2_LICENSE = "licenses/accepted_sam2"
SETTINGS_ACCEPTED_SAM3_LICENSE = "licenses/accepted_sam3"

SAM_MODEL_NO_SELECTION = "No model selected"
SAM_MODEL_OPTIONS = (SAM_MODEL_NO_SELECTION, *(model["display_name"] for model in SAM2_MODELS.values()))
SAM2_MODELS_BY_DISPLAY_NAME = {
    model["display_name"]: model for model in SAM2_MODELS.values()
}


class _CheckpointDownloadCanceled(Exception):
    pass


class _CheckpointDownloadWorker(QObject):
    progress = Signal(int, int, str)
    failed = Signal(str)
    finished = Signal(str)
    canceled = Signal()

    def __init__(self, url: str, target_path: Path) -> None:
        super().__init__()
        self._url = url
        self._target_path = target_path
        self._cancel_requested = False

    @Slot()
    def run(self) -> None:
        temp_path = self._target_path.with_suffix(f"{self._target_path.suffix}.part")
        downloaded = 0
        total = 0

        try:
            self._target_path.parent.mkdir(parents=True, exist_ok=True)
            resume_from = temp_path.stat().st_size if temp_path.exists() else 0
            request_headers = {"User-Agent": "SimplyLabel/0.1"}
            if resume_from > 0:
                request_headers["Range"] = f"bytes={resume_from}-"

            request = Request(self._url, headers=request_headers)
            response = urlopen(request, timeout=120)
            response_status = int(getattr(response, "status", 200) or 200)

            # If the server ignores Range, restart from scratch to avoid corrupt output.
            if resume_from > 0 and response_status != 206:
                response.close()
                temp_path.unlink(missing_ok=True)
                resume_from = 0
                request = Request(self._url, headers={"User-Agent": "SimplyLabel/0.1"})
                response = urlopen(request, timeout=120)
                response_status = int(getattr(response, "status", 200) or 200)

            file_mode = "ab" if resume_from > 0 and response_status == 206 else "wb"

            with response, temp_path.open(file_mode) as output:
                content_length = response.headers.get("Content-Length", "0")
                reported_length = int(content_length) if content_length.isdigit() else 0
                total = (resume_from + reported_length) if reported_length > 0 else 0
                downloaded = resume_from
                if resume_from > 0:
                    self.progress.emit(
                        downloaded,
                        total,
                        f"Resuming SAM2 checkpoint download... ({downloaded // (1024 * 1024)} MB)",
                    )
                else:
                    self.progress.emit(0, total, "Downloading SAM2 checkpoint...")

                while True:
                    if self._cancel_requested:
                        raise _CheckpointDownloadCanceled()

                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break

                    output.write(chunk)
                    downloaded += len(chunk)
                    self.progress.emit(
                        downloaded,
                        total,
                        f"Downloading SAM2 checkpoint... ({downloaded // (1024 * 1024)} MB)",
                    )

            temp_path.replace(self._target_path)
            self.finished.emit(str(self._target_path))
        except HTTPError as exc:
            self.failed.emit(f"Failed to download checkpoint:\n{exc}")
        except _CheckpointDownloadCanceled:
            # Keep the partial file so a later attempt can resume.
            self.canceled.emit()
        except Exception as exc:
            self.failed.emit(f"Failed to download checkpoint:\n{exc}")

    @Slot()
    def request_cancel(self) -> None:
        self._cancel_requested = True




def _update_selected_image(window: QMainWindow, app_state: AppState, image_path: Path | None) -> None:
    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None:
        image_view.flush_brush_session()
    annotation_controller_module._update_selected_image(
        window,
        app_state,
        image_path,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )
    controller = getattr(window, "_sam2_controller", None)
    if isinstance(controller, SAM2Controller):
        controller.clear_prompts()


def _render_selected_image(window: QMainWindow, image_path: Path | None) -> None:
    annotation_controller_module._render_selected_image(window, image_path)


def _ensure_image_list_controller(window: QMainWindow, app_state: AppState) -> ImageListController:
    return ui_initialization_module.ensure_image_list_controller(
        window,
        app_state,
        on_selection_changed=partial(_update_selected_image, window, app_state),
    )


def _ensure_categories_list_controller(window: QMainWindow, app_state: AppState) -> CategoryListController:
    return ui_initialization_module.ensure_categories_list_controller(
        window,
        app_state,
        on_visibility_changed=partial(_on_category_visibility_changed, window, app_state),
        on_name_changed=partial(_on_category_name_changed, window, app_state),
        on_color_changed=partial(_on_category_color_changed, window, app_state),
    )


def _ensure_modalities_list_controller(window: QMainWindow, app_state: AppState) -> ModalityListController:
    return ui_initialization_module.ensure_modalities_list_controller(
        window,
        app_state,
        on_visibility_changed=partial(_on_modality_visibility_changed, window, app_state),
    )


def _ensure_annotations_list_controller(window: QMainWindow) -> AnnotationListController:
    app_state = getattr(window, "app_state", None)
    return ui_initialization_module.ensure_annotations_list_controller(
        window,
        AppState,
        on_visibility_changed=partial(_on_annotation_visibility_changed, window, app_state),
        on_selection_changed=partial(_on_annotation_selected, window, app_state),
    )


def _apply_categories_and_refresh(
    window: QMainWindow,
    app_state: AppState,
    categories: list[dict[str, Any]],
) -> None:
    category_controller_module._apply_categories_and_refresh(
        window,
        app_state,
        categories,
        set_categories_in_state=_set_categories_in_state,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _set_categories_in_state(
    window: QMainWindow,
    app_state: AppState,
    categories: list[dict[str, Any]],
) -> None:
    category_controller_module._set_categories_in_state(
        window,
        app_state,
        categories,
        ensure_categories_list_controller=_ensure_categories_list_controller,
        update_remove_category_button_state=_update_remove_category_button_state,
    )


def _next_category_id(categories: list[dict[str, Any]]) -> int:
    return category_controller_module._next_category_id(categories)


def _visible_annotations_for_selected_image(app_state: AppState) -> list[tuple[str, dict[str, Any]]]:
    return annotation_controller_module._visible_annotations_for_selected_image(app_state)


def _refresh_annotation_visibility(window: QMainWindow, app_state: AppState) -> None:
    annotation_controller_module._refresh_annotation_visibility(
        window,
        app_state,
        ensure_annotations_list_controller=_ensure_annotations_list_controller,
    )


def _on_category_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    visible: bool,
) -> None:
    category_controller_module._on_category_visibility_changed(
        window,
        app_state,
        category_id,
        visible,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_category_color_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    color_hex: str,
) -> None:
    category_controller_module._on_category_color_changed(
        window,
        app_state,
        category_id,
        color_hex,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_category_name_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    name: str,
) -> None:
    category_controller_module._on_category_name_changed(
        window,
        app_state,
        category_id,
        name,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_annotation_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    visible: bool,
) -> None:
    annotation_controller_module._on_annotation_visibility_changed(
        window,
        app_state,
        annotation_key,
        visible,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _set_modalities_in_state(
    window: QMainWindow,
    app_state: AppState,
    modalities: list[str],
) -> None:
    annotation_controller_module._set_modalities_in_state(
        window,
        app_state,
        modalities,
        ensure_modalities_list_controller=_ensure_modalities_list_controller,
    )


def _on_modality_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    modality: str,
    visible: bool,
) -> None:
    annotation_controller_module._on_modality_visibility_changed(
        window,
        app_state,
        modality,
        visible,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_annotation_selected(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
) -> None:
    previous_key = app_state.selected_annotation_key
    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None and previous_key != annotation_key:
        image_view.flush_brush_session()

    annotation_controller_module._on_annotation_selected(
        window,
        app_state,
        annotation_key,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )

    if image_view is not None and app_state.current_tool_mode == "brush":
        image_view.prepare_brush_session(annotation_key)


def _on_overlay_annotation_clicked(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
    modifiers: Qt.KeyboardModifier,
) -> None:
    del app_state
    controller = _ensure_annotations_list_controller(window)
    controller.apply_click_selection(annotation_key, modifiers)


def _allow_mask_tool_action(window: QMainWindow, show_popup: bool = True) -> bool:
    return annotation_controller_module._allow_mask_tool_action(
        window,
        ensure_annotations_list_controller=_ensure_annotations_list_controller,
        show_popup=show_popup,
    )


def _find_selected_annotation_index(
    app_state: AppState,
    annotation_key: str,
) -> int | None:
    return annotation_controller_module._find_selected_annotation_index(app_state, annotation_key)


def _save_selected_image_annotations(app_state: AppState) -> bool:
    return annotation_controller_module._save_selected_image_annotations(app_state)


def _apply_annotation_bbox_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    bbox: tuple[float, float, float, float],
) -> bool:
    return annotation_controller_module._apply_annotation_bbox_change(
        window,
        app_state,
        annotation_key,
        bbox,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _apply_annotation_mask_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    segmentation_rle: dict[str, Any],
) -> bool:
    return annotation_controller_module._apply_annotation_mask_change(
        window,
        app_state,
        annotation_key,
        segmentation_rle,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _apply_annotation_polygon_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    polygons: list[list[tuple[float, float]]],
) -> bool:
    return annotation_controller_module._apply_annotation_polygon_change(
        window,
        app_state,
        annotation_key,
        polygons,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _apply_annotations_snapshot(
    window: QMainWindow,
    app_state: AppState,
    annotations: list[dict[str, Any]],
    selected_annotation_key: str | None,
) -> bool:
    return annotation_controller_module._apply_annotations_snapshot(
        window,
        app_state,
        annotations,
        selected_annotation_key,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _apply_deleted_annotations(
    window: QMainWindow,
    app_state: AppState,
    removed_entries: list[tuple[int, dict[str, Any]]],
    selected_annotation_key: str | None,
    restore: bool,
) -> bool:
    return annotation_controller_module._apply_deleted_annotations(
        window,
        app_state,
        removed_entries,
        selected_annotation_key,
        restore,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _commit_mask_edit(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    after_mask: np.ndarray,
) -> None:
    annotation_controller_module._commit_mask_edit(
        window,
        app_state,
        annotation_key,
        after_mask,
        apply_annotation_mask_change=_apply_annotation_mask_change,
    )


def _on_bbox_geometry_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    old_bbox: tuple[float, float, float, float],
    new_bbox: tuple[float, float, float, float],
) -> None:
    annotation_controller_module._on_bbox_geometry_changed(
        window,
        app_state,
        annotation_key,
        old_bbox,
        new_bbox,
        apply_annotation_bbox_change=_apply_annotation_bbox_change,
    )


def _on_polygon_geometry_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    old_polygons: list[list[tuple[float, float]]],
    new_polygons: list[list[tuple[float, float]]],
) -> None:
    annotation_controller_module._on_polygon_geometry_changed(
        window,
        app_state,
        annotation_key,
        old_polygons,
        new_polygons,
        apply_annotation_polygon_change=_apply_annotation_polygon_change,
    )


def _on_mask_erased(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    before_mask: np.ndarray,
    after_mask: np.ndarray,
) -> None:
    annotation_controller_module._on_mask_erased(
        window,
        app_state,
        annotation_key,
        before_mask,
        after_mask,
        allow_mask_tool_action=_allow_mask_tool_action,
        commit_mask_edit=_commit_mask_edit,
    )


def _on_mask_brushed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
    before_mask: np.ndarray | None,
    after_mask: np.ndarray,
) -> str | None:
    return annotation_controller_module._on_mask_brushed(
        window,
        app_state,
        annotation_key,
        before_mask,
        after_mask,
        allow_mask_tool_action=_allow_mask_tool_action,
        commit_mask_edit=_commit_mask_edit,
        ensure_categories_list_controller=_ensure_categories_list_controller,
        apply_annotations_snapshot=_apply_annotations_snapshot,
    )


def _qimage_to_rgb_array(image: QImage) -> np.ndarray | None:
    if image.isNull():
        return None

    rgb_image = image.convertToFormat(QImage.Format.Format_RGB888)
    width = rgb_image.width()
    height = rgb_image.height()
    if width <= 0 or height <= 0:
        return None

    row_stride = rgb_image.bytesPerLine()
    raw = rgb_image.bits().tobytes()
    array = np.frombuffer(raw, dtype=np.uint8)
    if array.size < row_stride * height:
        return None
    array = array.reshape((height, row_stride))
    return np.array(array[:, : width * 3].reshape((height, width, 3)), dtype=np.uint8, copy=True)


def _extract_sam_best_mask(prediction: Any) -> np.ndarray | None:
    masks: Any = None
    scores: Any = None

    if isinstance(prediction, dict):
        masks = prediction.get("masks")
        scores = prediction.get("scores")
        if scores is None:
            scores = prediction.get("iou_predictions")
    elif isinstance(prediction, (tuple, list)) and prediction:
        masks = prediction[0]
        if len(prediction) > 1:
            scores = prediction[1]
    else:
        masks = prediction

    if masks is None:
        return None

    masks_array = np.asarray(masks)
    if masks_array.ndim == 4 and masks_array.shape[1] == 1:
        masks_array = masks_array[:, 0, :, :]
    if masks_array.ndim == 2:
        best_mask = masks_array
    elif masks_array.ndim == 3:
        best_index = 0
        if scores is not None:
            score_array = np.asarray(scores).reshape(-1)
            if score_array.size == masks_array.shape[0]:
                best_index = int(np.argmax(score_array))
        best_mask = masks_array[best_index]
    else:
        return None

    return np.array(best_mask > 0, dtype=np.uint8, copy=True)


def _on_sam_point_prompt(
    window: QMainWindow,
    app_state: AppState,
    x: float,
    y: float,
    label: str,
) -> None:
    if app_state.selected_image_path is None:
        return

    if not _ensure_selected_sam_model_ready(window, app_state):
        return

    controller = getattr(window, "_sam2_controller", None)
    if not isinstance(controller, SAM2Controller) or controller.model is None:
        return

    normalized_label = "neg" if label == "neg" else "pos"
    prompts = app_state.sam_point_prompts or []
    prompts.append((float(x), float(y), normalized_label))
    app_state.sam_point_prompts = prompts
    _refresh_annotation_visibility(window, app_state)

    try:
        controller.add_point_prompt((float(x), float(y)), normalized_label)
    except Exception as exc:
        window.statusBar().showMessage(f"Unable to add SAM point prompt: {exc}", 5000)
        return

    image = QImage(str(app_state.selected_image_path))
    image_array = _qimage_to_rgb_array(image)
    if image_array is None:
        window.statusBar().showMessage("Unable to prepare image data for SAM inference.", 5000)
        return

    try:
        controller.set_current_image(image_array)
        prediction = controller.perform_inference()
    except Exception as exc:
        window.statusBar().showMessage(f"SAM inference failed: {exc}", 5000)
        return

    best_mask = _extract_sam_best_mask(prediction)
    if best_mask is None or best_mask.ndim != 2 or not np.any(best_mask > 0):
        app_state.sam_current_mask = None
        _refresh_annotation_visibility(window, app_state)
        window.statusBar().showMessage("SAM returned no mask for the current prompt set.", 5000)
        return
    app_state.sam_current_mask = np.array(best_mask, dtype=np.uint8, copy=True)
    _refresh_annotation_visibility(window, app_state)


def _on_sam_box_prompt(
    window: QMainWindow,
    app_state: AppState,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> None:
    if app_state.selected_image_path is None:
        return

    if not _ensure_selected_sam_model_ready(window, app_state):
        return

    controller = getattr(window, "_sam2_controller", None)
    if not isinstance(controller, SAM2Controller) or controller.model is None:
        return

    box_prompt = (float(x0), float(y0), float(x1), float(y1))
    app_state.sam_box_prompt = box_prompt
    _refresh_annotation_visibility(window, app_state)

    try:
        controller.clear_box_prompts()
        controller.add_box_prompt(box_prompt)
    except Exception as exc:
        window.statusBar().showMessage(f"Unable to add SAM box prompt: {exc}", 5000)
        return

    image = QImage(str(app_state.selected_image_path))
    image_array = _qimage_to_rgb_array(image)
    if image_array is None:
        window.statusBar().showMessage("Unable to prepare image data for SAM inference.", 5000)
        return

    try:
        controller.set_current_image(image_array)
        prediction = controller.perform_inference()
    except Exception as exc:
        window.statusBar().showMessage(f"SAM inference failed: {exc}", 5000)
        return

    best_mask = _extract_sam_best_mask(prediction)
    if best_mask is None or best_mask.ndim != 2 or not np.any(best_mask > 0):
        app_state.sam_current_mask = None
        _refresh_annotation_visibility(window, app_state)
        window.statusBar().showMessage("SAM returned no mask for the current prompt set.", 5000)
        return

    app_state.sam_current_mask = np.array(best_mask, dtype=np.uint8, copy=True)
    _refresh_annotation_visibility(window, app_state)


def _on_bbox_prompt(
    window: QMainWindow,
    app_state: AppState,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> None:
    if app_state.selected_image_path is None:
        return

    selected_category_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
        QMessageBox.information(window, "Bounding Box", "Please select a category for this annotation.")
        return

    width = max(0.0, float(x1) - float(x0))
    height = max(0.0, float(y1) - float(y0))
    if width < 1.0 or height < 1.0:
        return

    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]
    new_id = _next_annotation_id(annotations)

    bbox_annotation: dict[str, Any] = {
        "id": new_id,
        "category_id": int(selected_category_id),
        "bbox": [float(x0), float(y0), float(width), float(height)],
        "area": float(width * height),
        "iscrowd": 0,
    }

    selected_image_info = app_state.selected_image_info or {}
    image_id = selected_image_info.get("asset_id")
    if isinstance(image_id, int):
        bbox_annotation["image_id"] = image_id

    old_annotations = [dict(annotation) for annotation in annotations]
    old_selected_key = app_state.selected_annotation_key
    new_annotations = old_annotations + [bbox_annotation]
    new_selected_key = _annotation_visibility_key(bbox_annotation, len(new_annotations))

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = ReplaceImageAnnotationsCommand(
            window,
            app_state,
            old_annotations,
            new_annotations,
            old_selected_key,
            new_selected_key,
            _apply_annotations_snapshot,
            description="Add Bounding Box",
        )
        undo_manager.push_command(command)
        return

    _apply_annotations_snapshot(window, app_state, new_annotations, new_selected_key)


def _polygon_bbox(points: list[tuple[float, float]]) -> tuple[float, float, float, float] | None:
    if len(points) < 3:
        return None
    xs = [float(x) for x, _ in points]
    ys = [float(y) for _, y in points]
    min_x = min(xs)
    min_y = min(ys)
    max_x = max(xs)
    max_y = max(ys)
    return (min_x, min_y, max(0.0, max_x - min_x), max(0.0, max_y - min_y))


def _polygon_area(points: list[tuple[float, float]]) -> float:
    if len(points) < 3:
        return 0.0
    area2 = 0.0
    for index, (x0, y0) in enumerate(points):
        x1, y1 = points[(index + 1) % len(points)]
        area2 += (float(x0) * float(y1)) - (float(x1) * float(y0))
    return abs(area2) * 0.5


def _on_polygon_prompt(
    window: QMainWindow,
    app_state: AppState,
    points: list[tuple[float, float]],
) -> None:
    if app_state.selected_image_path is None:
        return

    selected_category_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
        QMessageBox.information(window, "Polygon", "Please select a category for this annotation.")
        return

    if len(points) < 3:
        return

    bbox = _polygon_bbox(points)
    if bbox is None:
        return

    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]
    new_id = _next_annotation_id(annotations)

    segmentation = [
        [
            coord
            for point in points
            for coord in (float(point[0]), float(point[1]))
        ]
    ]

    polygon_annotation: dict[str, Any] = {
        "id": new_id,
        "category_id": int(selected_category_id),
        "segmentation": segmentation,
        "bbox": [bbox[0], bbox[1], bbox[2], bbox[3]],
        "area": float(_polygon_area(points)),
        "iscrowd": 0,
    }

    selected_image_info = app_state.selected_image_info or {}
    image_id = selected_image_info.get("asset_id")
    if isinstance(image_id, int):
        polygon_annotation["image_id"] = image_id

    old_annotations = [dict(annotation) for annotation in annotations]
    old_selected_key = app_state.selected_annotation_key
    new_annotations = old_annotations + [polygon_annotation]
    new_selected_key = _annotation_visibility_key(polygon_annotation, len(new_annotations))

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = ReplaceImageAnnotationsCommand(
            window,
            app_state,
            old_annotations,
            new_annotations,
            old_selected_key,
            new_selected_key,
            _apply_annotations_snapshot,
            description="Add Polygon",
        )
        undo_manager.push_command(command)
        return

    _apply_annotations_snapshot(window, app_state, new_annotations, new_selected_key)


def _commit_sam_preview_annotation(window: QMainWindow, app_state: AppState) -> None:
    preview_mask = app_state.sam_current_mask
    if not isinstance(preview_mask, np.ndarray) or preview_mask.ndim != 2 or not np.any(preview_mask > 0):
        return

    selected_category_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
        QMessageBox.information(window, "SAM", "Please select a category for this annotation.")
        return

    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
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
        "source_type": "sam_annotation",
    }
    if bbox is not None and len(bbox) == 4:
        sam_annotation["bbox"] = [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])]

    selected_image_info = app_state.selected_image_info or {}
    image_id = selected_image_info.get("asset_id")
    if isinstance(image_id, int):
        sam_annotation["image_id"] = image_id

    old_annotations = [dict(annotation) for annotation in annotations]
    old_selected_key = app_state.selected_annotation_key
    new_annotations = old_annotations + [sam_annotation]
    new_selected_key = _annotation_visibility_key(sam_annotation, len(new_annotations))

    controller = getattr(window, "_sam2_controller", None)
    if isinstance(controller, SAM2Controller):
        controller.clear_prompts()
    app_state.sam_point_prompts = []
    app_state.sam_box_prompt = None
    app_state.sam_current_mask = None

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = ReplaceImageAnnotationsCommand(
            window,
            app_state,
            old_annotations,
            new_annotations,
            old_selected_key,
            new_selected_key,
            _apply_annotations_snapshot,
            description="Add SAM Annotation",
        )
        undo_manager.push_command(command)
        return

    _apply_annotations_snapshot(window, app_state, new_annotations, new_selected_key)


def _wire_sam_commit_shortcuts(window: QMainWindow, app_state: AppState) -> None:
    enter_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Return), window)
    enter_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
    enter_shortcut.activated.connect(lambda: _commit_sam_preview_annotation(window, app_state))

    numpad_enter_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Enter), window)
    numpad_enter_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
    numpad_enter_shortcut.activated.connect(lambda: _commit_sam_preview_annotation(window, app_state))

    window._sam_commit_shortcut_enter = enter_shortcut
    window._sam_commit_shortcut_numpad_enter = numpad_enter_shortcut


def _delete_selected_annotations(window: QMainWindow, app_state: AppState) -> None:
    controller = _ensure_annotations_list_controller(window)
    selected_keys = [key for key in controller.selected_annotation_keys() if isinstance(key, str)]
    if not selected_keys:
        return

    selected_key_set = set(selected_keys)
    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]
    if not annotations:
        return

    old_selected_key = app_state.selected_annotation_key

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

    undo_manager = getattr(window, "undo_manager", None)
    description = "Delete Annotation" if removed_count == 1 else f"Delete {removed_count} Annotations"
    if undo_manager is not None:
        command = DeleteImageAnnotationsCommand(
            window,
            app_state,
            removed_entries,
            old_selected_key,
            new_selected_key,
            _apply_deleted_annotations,
            description=description,
        )
        undo_manager.push_command(command)
        return

    _apply_deleted_annotations(window, app_state, removed_entries, new_selected_key, False)


def _wire_annotation_delete_shortcuts(window: QMainWindow, app_state: AppState) -> None:
    delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), window)
    delete_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
    delete_shortcut.activated.connect(lambda: _delete_selected_annotations(window, app_state))

    backspace_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Backspace), window)
    backspace_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
    backspace_shortcut.activated.connect(lambda: _delete_selected_annotations(window, app_state))

    window._annotation_delete_shortcut_delete = delete_shortcut
    window._annotation_delete_shortcut_backspace = backspace_shortcut


def _reset_pending_sam_preview(window: QMainWindow, app_state: AppState) -> None:
    has_pending_mask = isinstance(app_state.sam_current_mask, np.ndarray) and app_state.sam_current_mask.ndim == 2
    has_pending_prompts = bool(app_state.sam_point_prompts)
    has_pending_box = isinstance(app_state.sam_box_prompt, tuple) and len(app_state.sam_box_prompt) == 4
    if not has_pending_mask and not has_pending_prompts and not has_pending_box:
        return

    controller = getattr(window, "_sam2_controller", None)
    if isinstance(controller, SAM2Controller):
        controller.clear_prompts()

    app_state.sam_current_mask = None
    app_state.sam_point_prompts = []
    app_state.sam_box_prompt = None
    _refresh_annotation_visibility(window, app_state)


def _on_tool_mode_changed(window: QMainWindow, app_state: AppState, mode_name: str) -> None:
    previous_mode = str(getattr(window, "_last_tool_mode", "pan_zoom"))
    window._last_tool_mode = mode_name

    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None:
        if previous_mode == "brush" and mode_name not in {"brush", "pan_zoom"}:
            image_view.flush_brush_session()
        elif mode_name == "brush":
            image_view.prepare_brush_session(app_state.selected_annotation_key)

    if mode_name in {"sam", "pan_zoom"}:
        return
    _reset_pending_sam_preview(window, app_state)


def _add_category(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._add_category(
        window,
        app_state,
        apply_categories_and_refresh=_apply_categories_and_refresh,
    )


def _remove_selected_category(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._remove_selected_category(
        window,
        app_state,
        ensure_categories_list_controller=_ensure_categories_list_controller,
        apply_categories_and_refresh=_apply_categories_and_refresh,
    )


def _update_remove_category_button_state(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._update_remove_category_button_state(
        window,
        app_state,
        ensure_categories_list_controller=_ensure_categories_list_controller,
    )


def _wire_category_buttons(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._wire_category_buttons(
        window,
        app_state,
        add_category=_add_category,
        remove_selected_category=_remove_selected_category,
        update_remove_category_button_state=_update_remove_category_button_state,
    )


def _apply_default_splitter_sizes(window: QMainWindow) -> None:
    ui_initialization_module.apply_default_splitter_sizes(window)


def _set_active_project(context: AppContext, project: Project) -> None:
    project_controller_module._set_active_project(
        context,
        project,
        render_selected_image=_render_selected_image,
        set_categories_in_state=_set_categories_in_state,
        set_modalities_in_state=_set_modalities_in_state,
        ensure_annotations_list_controller=_ensure_annotations_list_controller,
        ensure_image_list_controller=_ensure_image_list_controller,
    )


def _populate_open_recent_menu(
    menu: QMenu,
    context: AppContext,
) -> None:
    project_controller_module._populate_open_recent_menu(
        menu,
        context,
        open_project_path=_open_project_path,
    )


def _clear_recent_and_repopulate(
    menu: QMenu,
    recent_projects: RecentProjectsManager,
) -> None:
    project_controller_module._clear_recent_and_repopulate(menu, recent_projects)


def _open_project_path(
    context: AppContext,
    project_path: Path,
) -> None:
    project_controller_module._open_project_path(
        context,
        project_path,
        set_active_project=_set_active_project,
    )


def _open_project(context: AppContext) -> None:
    project_controller_module._open_project(
        context,
        open_project_path=_open_project_path,
    )


def _create_new_project(context: AppContext) -> None:
    project_controller_module._create_new_project(
        context,
        new_project_dialog_factory=NewProjectDialog,
        set_active_project=_set_active_project,
    )


def _wire_actions(app: QApplication, context: AppContext) -> None:
    project_controller_module._wire_actions(
        context,
        app,
        open_project=_open_project,
        populate_open_recent_menu=_populate_open_recent_menu,
        create_new_project=_create_new_project,
        set_categories_in_state=_set_categories_in_state,
        set_modalities_in_state=_set_modalities_in_state,
        ensure_image_list_controller=_ensure_image_list_controller,
        update_selected_image=_update_selected_image,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _wire_tool_mode_actions(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_tool_mode_actions(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        refresh_annotation_visibility=_refresh_annotation_visibility,
        on_sam_mode_selected=partial(_ensure_selected_sam_model_ready, window, app_state),
        on_tool_mode_changed=partial(_on_tool_mode_changed, window, app_state),
    )


def _wire_eraser_size_selector(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_eraser_size_selector(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        save_setting=_save_setting,
        settings_eraser_size=SETTINGS_ERASER_SIZE,
    )


def _wire_brush_size_selector(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_brush_size_selector(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        save_setting=_save_setting,
        settings_brush_size=SETTINGS_BRUSH_SIZE,
    )


def _wire_sam_controls(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_sam_controls(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        save_setting=_save_setting,
        apply_sam_model=partial(_apply_sam_model_selection, window, app_state),
        sam_model_options=SAM_MODEL_OPTIONS,
        settings_sam_model=SETTINGS_SAM_MODEL,
        settings_sam_input_mode=SETTINGS_SAM_INPUT_MODE,
        settings_sam_point_label=SETTINGS_SAM_POINT_LABEL,
        settings_sam_prompt=SETTINGS_SAM_PROMPT,
    )


def _apply_toolbar_icons(window: QMainWindow) -> None:
    ui_toolbars_module._apply_toolbar_icons(window)


def _restore_application_settings(window: QMainWindow, app_state: AppState) -> None:
    settings_binding_module._restore_application_settings(
        window,
        app_state,
        settings_window_width=SETTINGS_WINDOW_WIDTH,
        settings_window_height=SETTINGS_WINDOW_HEIGHT,
        settings_show_category_names=SETTINGS_SHOW_CATEGORY_NAMES,
        settings_show_annotation_ids=SETTINGS_SHOW_ANNOTATION_IDS,
        settings_marker_opacity=SETTINGS_MARKER_OPACITY,
        settings_eraser_size=SETTINGS_ERASER_SIZE,
        settings_brush_size=SETTINGS_BRUSH_SIZE,
        settings_sam_model=SETTINGS_SAM_MODEL,
        settings_sam_input_mode=SETTINGS_SAM_INPUT_MODE,
        settings_sam_point_label=SETTINGS_SAM_POINT_LABEL,
        settings_sam_prompt=SETTINGS_SAM_PROMPT,
    )


def _save_setting(key: str, value: Any) -> None:
    settings_binding_module._save_setting(key, value)


def _sam2_license_path() -> Path:
    return Path(__file__).resolve().parent / "licensing" / "sam_2_license.txt"


def _sam2_checkpoint_path(model_config: dict[str, Any]) -> Path:
    checkpoint_name = Path(urlparse(model_config["pt_url"]).path).name
    if not checkpoint_name:
        raise ValueError("Unable to determine checkpoint file name from model URL")

    app_data_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    if not app_data_dir:
        raise RuntimeError("Unable to resolve writable application data location")

    checkpoints_dir = Path(app_data_dir) / "sam2" / "checkpoints"
    checkpoints_dir.mkdir(parents=True, exist_ok=True)
    return checkpoints_dir / checkpoint_name


def _ensure_sam2_checkpoint_available(window: QMainWindow, model_config: dict[str, Any]) -> Path | None:
    checkpoint_path = _sam2_checkpoint_path(model_config)
    if checkpoint_path.exists():
        return checkpoint_path

    checkpoint_url = str(model_config.get("pt_url", "")).strip()
    if not checkpoint_url:
        QMessageBox.critical(window, "SAM", "Model checkpoint URL is missing.")
        return None

    progress_dialog = QProgressDialog("Preparing checkpoint download...", "Cancel", 0, 0, window)
    progress_dialog.setWindowTitle("SAM2 Checkpoint Download")
    progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
    progress_dialog.setAutoClose(False)
    progress_dialog.setAutoReset(False)
    progress_dialog.setMinimumDuration(0)
    progress_dialog.setValue(0)

    thread = QThread(window)
    worker = _CheckpointDownloadWorker(checkpoint_url, checkpoint_path)
    worker.moveToThread(thread)
    loop = QEventLoop(window)

    result: dict[str, Any] = {"path": None, "error": None, "canceled": False}

    class _DownloadUiBridge(QObject):
        @Slot(int, int, str)
        def on_progress(self, value: int, total: int, message: str) -> None:
            if total > 0:
                if progress_dialog.maximum() != total:
                    progress_dialog.setRange(0, total)
                progress_dialog.setValue(max(0, min(value, total)))
            else:
                progress_dialog.setRange(0, 0)
            progress_dialog.setLabelText(message)

        @Slot(str)
        def on_failed(self, message: str) -> None:
            result["error"] = message
            progress_dialog.close()
            loop.quit()

        @Slot(str)
        def on_finished(self, downloaded_path: str) -> None:
            result["path"] = downloaded_path
            progress_dialog.close()
            loop.quit()

        @Slot()
        def on_canceled(self) -> None:
            result["canceled"] = True
            progress_dialog.close()
            loop.quit()

    bridge = _DownloadUiBridge(window)

    thread.started.connect(worker.run)
    worker.progress.connect(bridge.on_progress)
    worker.failed.connect(bridge.on_failed)
    worker.finished.connect(bridge.on_finished)
    worker.canceled.connect(bridge.on_canceled)
    # DirectConnection is required: worker.run() is a blocking loop that never
    # yields to the worker thread's event loop, so a queued connection would
    # never deliver the cancel signal and the flag would never be set.
    progress_dialog.canceled.connect(worker.request_cancel, Qt.ConnectionType.DirectConnection)

    thread.start()
    progress_dialog.show()
    loop.exec()

    thread.quit()
    thread.wait()
    worker.deleteLater()
    thread.deleteLater()
    progress_dialog.deleteLater()

    if result["error"] is not None:
        QMessageBox.critical(window, "SAM", str(result["error"]))
        return None

    if result["canceled"]:
        return None

    downloaded = result["path"]
    return Path(downloaded) if isinstance(downloaded, str) and downloaded else None


def _show_license_agreement_dialog(window: QMainWindow, title: str, license_path: Path) -> bool:
    try:
        license_text = license_path.read_text(encoding="utf-8")
    except OSError as exc:
        QMessageBox.critical(window, title, f"Unable to read license text:\n{exc}")
        return False

    dialog = LicenseAgreementDialog(title, license_text, parent=window)
    return dialog.exec() == dialog.DialogCode.Accepted


def _show_sam2_license_intro_dialog(window: QMainWindow) -> None:
    dialog = QMessageBox(window)
    dialog.setWindowTitle("SAM2 License")
    dialog.setIcon(QMessageBox.Icon.Information)
    dialog.setText("To use the Segment Anything 2 Models you must first agree to the SAM2 license.")
    dialog.setStandardButtons(QMessageBox.StandardButton.NoButton)
    continue_button = dialog.addButton("Continue", QMessageBox.ButtonRole.AcceptRole)
    dialog.setDefaultButton(continue_button)
    dialog.exec()


def _ensure_sam2_license_accepted(window: QMainWindow) -> bool:
    from PySide6.QtCore import QSettings

    settings = QSettings()
    if settings.value(SETTINGS_ACCEPTED_SAM2_LICENSE, False, type=bool):
        return True

    _show_sam2_license_intro_dialog(window)

    accepted = _show_license_agreement_dialog(
        window,
        "SAM2 License Agreement",
        _sam2_license_path(),
    )
    if accepted:
        _save_setting(SETTINGS_ACCEPTED_SAM2_LICENSE, True)
    return accepted


def _ensure_selected_sam_model_ready(window: QMainWindow, app_state: AppState) -> bool:
    if app_state.sam_model == SAM_MODEL_NO_SELECTION:
        QMessageBox.information(window, "SAM", "Select a SAM 2 model before using the SAM tool.")
        return False
    return _apply_sam_model_selection(window, app_state, app_state.sam_model)


def _apply_sam_model_selection(window: QMainWindow, app_state: AppState, model_name: str) -> bool:
    previous_model_name = app_state.sam_model
    if model_name == SAM_MODEL_NO_SELECTION:
        window._sam2_controller = None
        if previous_model_name != SAM_MODEL_NO_SELECTION:
            _reset_pending_sam_preview(window, app_state)
        return True

    model_config = SAM2_MODELS_BY_DISPLAY_NAME.get(model_name)
    if model_config is None:
        QMessageBox.warning(window, "SAM", f"Unknown SAM 2 model selection: {model_name}")
        return False

    if not _ensure_sam2_license_accepted(window):
        return False

    expected_checkpoint_path = _sam2_checkpoint_path(model_config)
    current_controller = getattr(window, "_sam2_controller", None)
    if (
        isinstance(current_controller, SAM2Controller)
        and current_controller.config == model_config["config"]
        and current_controller.checkpoint_path == expected_checkpoint_path
        and current_controller.model is not None
    ):
        if previous_model_name != model_name:
            _reset_pending_sam_preview(window, app_state)
        return True

    checkpoint_path = _ensure_sam2_checkpoint_available(window, model_config)
    if checkpoint_path is None:
        return False

    controller = SAM2Controller(
        config=model_config["config"],
        checkpoint_path=checkpoint_path,
    )
    try:
        controller.init_model()
    except Exception as exc:
        QMessageBox.critical(window, "SAM", f"Unable to load SAM 2 model:\n{exc}")
        return False

    window._sam2_controller = controller
    if previous_model_name != model_name:
        _reset_pending_sam_preview(window, app_state)
    return True


def _save_window_settings(window: QMainWindow) -> None:
    settings_binding_module._save_window_settings(
        window,
        settings_window_width=SETTINGS_WINDOW_WIDTH,
        settings_window_height=SETTINGS_WINDOW_HEIGHT,
        save_setting=_save_setting,
    )


def _build_app_context(
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
) -> AppContext:
    return AppContext(
        window=window,
        app_state=app_state,
        recent_projects=recent_projects,
        update_selected_image=partial(_update_selected_image, window, app_state),
        refresh_annotation_visibility=partial(_refresh_annotation_visibility, window, app_state),
        on_annotation_selected=partial(_on_annotation_selected, window, app_state),
        on_bbox_geometry_changed=partial(_on_bbox_geometry_changed, window, app_state),
        can_edit_mask=partial(_allow_mask_tool_action, window, show_popup=True),
        on_mask_brushed=partial(_on_mask_brushed, window, app_state),
        on_mask_erased=partial(_on_mask_erased, window, app_state),
        save_window_settings=partial(_save_window_settings, window),
        shutdown_annotation_cache_executor=partial(_shutdown_annotation_cache_executor, window),
        apply_default_splitter_sizes=partial(_apply_default_splitter_sizes, window),
    )


def _wire_display_settings_bindings(window: QMainWindow, app_state: AppState) -> None:
    settings_binding_module._wire_display_settings_bindings(
        window,
        app_state,
        refresh_annotation_visibility=_refresh_annotation_visibility,
        save_setting=_save_setting,
        settings_show_category_names=SETTINGS_SHOW_CATEGORY_NAMES,
        settings_show_annotation_ids=SETTINGS_SHOW_ANNOTATION_IDS,
        settings_marker_opacity=SETTINGS_MARKER_OPACITY,
    )


def create_main_window() -> QMainWindow:
    return ui_initialization_module.create_main_window(AnnotationView)


def main() -> int:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)

    app.setOrganizationName("DabblingBadgerLLC")
    app.setApplicationName("SimplyLabel")

    app_state = AppState()
    app_state.categories = []
    app_state.category_visibility = {}
    app_state.category_colors = {}
    app_state.selected_image_annotations = []
    app_state.annotation_visibility = {}
    app_state.sam_point_prompts = []
    app_state.sam_box_prompt = None
    app_state.sam_current_mask = None
    app.setProperty("app_state", app_state)
    recent_projects = RecentProjectsManager()

    window = create_main_window()
    window.app_state = app_state
    context = _build_app_context(window, app_state, recent_projects)
    _restore_application_settings(window, app_state)
    
    # Initialize undo/redo management
    undo_manager = UndoManager(main_window=window, undo_limit=100)
    window.undo_manager = undo_manager
    
    _ensure_image_list_controller(window, app_state).clear()
    _ensure_categories_list_controller(window, app_state).clear()
    _ensure_modalities_list_controller(window, app_state).clear()
    _ensure_annotations_list_controller(window).clear()
    _wire_actions(app, context)
    _wire_tool_mode_actions(window, app_state)
    _wire_brush_size_selector(window, app_state)
    _wire_eraser_size_selector(window, app_state)
    _wire_sam_controls(window, app_state)
    _wire_sam_commit_shortcuts(window, app_state)
    _wire_annotation_delete_shortcuts(window, app_state)
    _wire_category_buttons(window, app_state)

    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None:
        image_view.set_brush_size(app_state.brush_size_px)
        image_view.set_eraser_size(app_state.eraser_size_px)
        image_view.set_sam_input_mode(app_state.sam_input_mode)
        image_view.set_sam_point_label(app_state.sam_point_label)
        image_view.set_annotation_callbacks(
            on_bbox_selected=partial(_on_overlay_annotation_clicked, window, app_state),
            on_bbox_changed=context.on_bbox_geometry_changed,
            on_polygon_changed=partial(_on_polygon_geometry_changed, window, app_state),
            can_edit_mask=context.can_edit_mask,
            on_mask_brushed=context.on_mask_brushed,
            on_mask_erased=context.on_mask_erased,
            on_bbox_prompt=partial(_on_bbox_prompt, window, app_state),
            on_polygon_prompt=partial(_on_polygon_prompt, window, app_state),
            on_sam_point_prompt=partial(_on_sam_point_prompt, window, app_state),
            on_sam_box_prompt=partial(_on_sam_box_prompt, window, app_state),
            on_sam_commit_requested=partial(_commit_sam_preview_annotation, window, app_state),
        )

    _wire_display_settings_bindings(window, app_state)

    app.aboutToQuit.connect(context.save_window_settings)
    app.aboutToQuit.connect(context.shutdown_annotation_cache_executor)

    _apply_toolbar_icons(window)
    window.show()
    QTimer.singleShot(0, context.apply_default_splitter_sizes)
    return app.exec()
