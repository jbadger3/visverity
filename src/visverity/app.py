from __future__ import annotations

import faulthandler
import importlib.metadata
import os
import subprocess
import sys
import time
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
from pycocotools import mask as coco_mask
from PySide6.QtCore import (
    QObject,
    QEvent,
    QStandardPaths,
    QTimer,
    Qt,
)
from PySide6.QtGui import QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
)

from visverity.app_context import AppContext
from visverity.annotation.annotation import (
    _annotation_visibility_key,
    _mask_array_to_coco_rle,
    _next_annotation_id,
)
from visverity.annotation.annotation_cache_service import (
    _shutdown_annotation_cache_executor,
)
from visverity.annotation import annotation_controller as annotation_controller_module
from visverity.annotation.workflow_controller import AnnotationWorkflowController
from visverity.controllers import category_controller as category_controller_module
from visverity.controllers import project_controller as project_controller_module
from visverity.sam import SAMManager, SAM_MODEL_NO_SELECTION, SAM_MODEL_OPTIONS
from visverity.sam.sam2.sam2_controller import SAM2Controller
from visverity.ui.annotation_view import AnnotationView
from visverity.ui.dialogs import NewProjectDialog
from visverity.ui.list_controllers import (
    AnnotationListController,
    CategoryListController,
    ImageListController,
    ModalityListController,
)
from visverity.app_support import paths as app_paths
from visverity.ui import ui_initialization as ui_initialization_module
from visverity.ui import settings_binding as settings_binding_module
from visverity.ui import toolbars as ui_toolbars_module
from visverity.project import Project
from visverity.controllers.recent_projects_controller import RecentProjectsController
import visverity.resources_rc  # noqa: F401  registers bundled Qt resources
from visverity.app_state import AppState
from visverity.undo_commands import ReplaceImageAnnotationsCommand
from visverity.undo_manager import UndoManager
from visverity.debug_trace import configure_from_argv, is_enabled as is_debug_trace_enabled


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
SETTINGS_ACCEPTED_SAM3_LICENSE = "licenses/accepted_sam3"

CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS = 2000
_DEBUG_TRACE_COUNTER = 0


def _debug_trace(message: str) -> None:
    if not is_debug_trace_enabled():
        return
    global _DEBUG_TRACE_COUNTER
    _DEBUG_TRACE_COUNTER += 1
    print(f"[TRACE app {_DEBUG_TRACE_COUNTER:05d}] {message}", flush=True)


class _ApplicationStateDispatcher:
    """Dispatcher for application state changes.
    
    Coordinates state mutations with UI refresh and side-effect handlers,
    reducing the need for manual refresh calls throughout the codebase.
    
    This is an incremental step toward a fully reactive architecture.
    """
    
    def __init__(self, window: QMainWindow, app_state: AppState) -> None:
        self.window = window
        self.app_state = app_state
    
    def on_annotation_visibility_changed(self, annotation_key: str, visible: bool) -> None:
        """Handle annotation visibility state change."""
        annotation_visibility = self.app_state.annotation_visibility or {}
        annotation_visibility[annotation_key] = visible
        self.app_state.annotation_visibility = annotation_visibility
        from visverity.annotation import annotation_controller as anno_ctl
        anno_ctl._refresh_annotation_visibility(
            self.window,
            self.app_state,
            ensure_annotations_list_controller=_ensure_annotations_list_controller,
        )
    
    def on_category_visibility_changed(self, category_id: int, visible: bool) -> None:
        """Handle category visibility state change."""
        category_visibility = self.app_state.category_visibility or {}
        category_visibility[category_id] = visible
        self.app_state.category_visibility = category_visibility
        _refresh_annotation_visibility(self.window, self.app_state)
    
    def on_modality_visibility_changed(self, modality: str, visible: bool) -> None:
        """Handle modality visibility state change."""
        modality_visibility = self.app_state.modality_visibility or {}
        modality_visibility[modality] = visible
        self.app_state.modality_visibility = modality_visibility
        _refresh_annotation_visibility(self.window, self.app_state)


def _describe_debug_value(name: str, value: Any) -> str:
    if value is None:
        return f"{name}=None"
    if isinstance(value, np.ndarray):
        return f"{name}=ndarray shape={value.shape} dtype={value.dtype}"
    if isinstance(value, dict):
        preview_keys = list(value.keys())[:6]
        return f"{name}=dict len={len(value)} keys={preview_keys}"
    if isinstance(value, (list, tuple)):
        return f"{name}={type(value).__name__} len={len(value)}"
    shape = getattr(value, "shape", None)
    dtype = getattr(value, "dtype", None)
    if shape is not None or dtype is not None:
        return f"{name}={type(value).__name__} shape={shape} dtype={dtype}"
    return f"{name}={type(value).__name__} value={value!r}"


class _CategoryNumpadHotkeyFilter(QObject):
    def __init__(self, window: QMainWindow, app_state: AppState) -> None:
        super().__init__(window)
        self._window = window
        self._app_state = app_state
        self._digit_buffer = ""
        self._available_ids_by_text: dict[str, int] = {}
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._clear_buffer)

    def refresh_available_categories(self) -> None:
        ids_by_text: dict[str, int] = {}
        for category in (self._app_state.categories or []):
            if not isinstance(category, dict):
                continue
            raw_id = category.get("id")
            if isinstance(raw_id, int) and raw_id >= 0:
                ids_by_text[str(raw_id)] = raw_id

        self._available_ids_by_text = ids_by_text
        if self._digit_buffer and not self._has_prefix(self._digit_buffer):
            self._clear_buffer()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        del watched
        if event.type() != QEvent.Type.KeyPress:
            return False
        if self._window is None or not self._window.isVisible():
            return False

        modifiers = event.modifiers()
        if modifiers & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            return False

        digit = self._digit_for_event(event)
        if digit is None:
            return False

        if event.isAutoRepeat():
            return True

        buffer_active = self._timer.isActive() and bool(self._digit_buffer)
        current_buffer = self._digit_buffer if buffer_active else ""
        combined = f"{current_buffer}{digit}"

        if self._select_if_exists(combined):
            if self._has_longer_prefix(combined):
                self._digit_buffer = combined
                self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            else:
                self._clear_buffer()
            return True

        if self._select_if_exists(digit):
            if self._has_longer_prefix(digit):
                self._digit_buffer = digit
                self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            else:
                self._clear_buffer()
            return True

        if self._has_prefix(combined):
            self._digit_buffer = combined
            self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            return True

        if self._has_prefix(digit):
            self._digit_buffer = digit
            self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            return True

        return False

    def _clear_buffer(self) -> None:
        self._digit_buffer = ""
        self._timer.stop()

    def _has_prefix(self, prefix: str) -> bool:
        for category_id_text in self._available_ids_by_text:
            if category_id_text.startswith(prefix):
                return True
        return False

    def _has_longer_prefix(self, prefix: str) -> bool:
        for category_id_text in self._available_ids_by_text:
            if category_id_text.startswith(prefix) and len(category_id_text) > len(prefix):
                return True
        return False

    def _select_if_exists(self, category_id_text: str) -> bool:
        category_id = self._available_ids_by_text.get(category_id_text)
        if category_id is None:
            return False

        controller = _ensure_categories_list_controller(self._window, self._app_state)
        return controller.select_category_id(category_id)

    @staticmethod
    def _digit_for_event(event: QEvent) -> str | None:
        event_text = event.text()
        if len(event_text) == 1 and event_text.isdigit():
            return event_text

        key = int(event.key())
        key_map: dict[int, str] = {
            int(Qt.Key.Key_0): "0",
            int(Qt.Key.Key_1): "1",
            int(Qt.Key.Key_2): "2",
            int(Qt.Key.Key_3): "3",
            int(Qt.Key.Key_4): "4",
            int(Qt.Key.Key_5): "5",
            int(Qt.Key.Key_6): "6",
            int(Qt.Key.Key_7): "7",
            int(Qt.Key.Key_8): "8",
            int(Qt.Key.Key_9): "9",
        }
        digit = key_map.get(key)
        if digit is not None:
            return digit

        if not (event.modifiers() & Qt.KeyboardModifier.KeypadModifier):
            return None

        # NumLock-off keypad often emits navigation keys; map them back to digits.
        keypad_nav_map: dict[int, str] = {
            int(Qt.Key.Key_Insert): "0",
            int(Qt.Key.Key_End): "1",
            int(Qt.Key.Key_Down): "2",
            int(Qt.Key.Key_PageDown): "3",
            int(Qt.Key.Key_Left): "4",
            int(Qt.Key.Key_Clear): "5",
            int(Qt.Key.Key_Right): "6",
            int(Qt.Key.Key_Home): "7",
            int(Qt.Key.Key_Up): "8",
            int(Qt.Key.Key_PageUp): "9",
        }
        return keypad_nav_map.get(key)


def _update_selected_image(window: QMainWindow, app_state: AppState, image_path: Path | None) -> None:
    _debug_trace(
        f"_update_selected_image requested image_path={image_path!s} prev_selected={app_state.selected_image_path!s}"
    )
    generation = int(getattr(window, "_image_update_generation", 0)) + 1
    window._image_update_generation = generation
    _debug_trace(f"_update_selected_image queued generation={generation}")

    def _apply_selected_image_update(
        expected_generation: int = generation,
        selected_path: Path | None = image_path,
    ) -> None:
        if int(getattr(window, "_image_update_generation", 0)) != expected_generation:
            _debug_trace(
                f"_apply_selected_image_update skipped stale expected={expected_generation} current={int(getattr(window, '_image_update_generation', 0))}"
            )
            return

        _debug_trace(
            f"_apply_selected_image_update start generation={expected_generation} selected_path={selected_path!s}"
        )

        image_view = window.findChild(AnnotationView, "imageView")
        if image_view is not None:
            _debug_trace("_apply_selected_image_update flushing brush session")
            image_view.flush_brush_session()

        _debug_trace("_apply_selected_image_update calling annotation_controller._update_selected_image")
        annotation_controller_module._update_selected_image(
            window,
            app_state,
            selected_path,
            refresh_annotation_visibility=_refresh_annotation_visibility,
        )
        _debug_trace("_apply_selected_image_update finished annotation_controller._update_selected_image")

        controller = getattr(window, "_sam2_controller", None)
        if isinstance(controller, SAM2Controller):
            _debug_trace("_apply_selected_image_update clearing SAM prompts")
            controller.clear_prompts()

        _debug_trace("_apply_selected_image_update done")

    QTimer.singleShot(0, _apply_selected_image_update)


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
    _refresh_category_hotkeys(window)


def _refresh_category_hotkeys(window: QMainWindow) -> None:
    hotkey_filter = getattr(window, "_category_numpad_hotkey_filter", None)
    if isinstance(hotkey_filter, _CategoryNumpadHotkeyFilter):
        hotkey_filter.refresh_available_categories()


def _wire_category_hotkeys(app: QApplication, window: QMainWindow, app_state: AppState) -> None:
    hotkey_filter = _CategoryNumpadHotkeyFilter(window, app_state)
    hotkey_filter.refresh_available_categories()
    app.installEventFilter(hotkey_filter)
    window._category_numpad_hotkey_filter = hotkey_filter


def _next_category_id(categories: list[dict[str, Any]]) -> int:
    return category_controller_module._next_category_id(categories)


def _visible_annotations_for_selected_image(app_state: AppState) -> list[tuple[str, dict[str, Any]]]:
    return annotation_controller_module._visible_annotations_for_selected_image(app_state)


def _refresh_annotation_visibility(window: QMainWindow, app_state: AppState) -> None:
    if bool(getattr(window, "_refresh_annotation_visibility_in_progress", False)):
        _debug_trace("_refresh_annotation_visibility reentrant -> mark pending")
        window._refresh_annotation_visibility_pending = True
        return

    window._refresh_annotation_visibility_pending = False
    window._refresh_annotation_visibility_in_progress = True
    _debug_trace(
        f"_refresh_annotation_visibility start selected_image={app_state.selected_image_path!s} selected_annotation={app_state.selected_annotation_key!s}"
    )
    try:
        annotation_controller_module._refresh_annotation_visibility(
            window,
            app_state,
            ensure_annotations_list_controller=_ensure_annotations_list_controller,
        )
    finally:
        window._refresh_annotation_visibility_in_progress = False
        _debug_trace("_refresh_annotation_visibility end")

    if bool(getattr(window, "_refresh_annotation_visibility_pending", False)):
        _debug_trace("_refresh_annotation_visibility scheduling pending refresh")
        window._refresh_annotation_visibility_pending = False
        QTimer.singleShot(0, lambda: _refresh_annotation_visibility(window, app_state))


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
    _debug_trace(
        f"_on_annotation_selected start previous={app_state.selected_annotation_key!s} incoming={annotation_key!s}"
    )
    previous_key = app_state.selected_annotation_key
    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None and previous_key != annotation_key:
        if app_state.current_tool_mode == "brush" and image_view.is_brush_drag_active():
            _debug_trace("_on_annotation_selected skipping brush flush during active brush drag")
        else:
            _debug_trace("_on_annotation_selected flushing brush session due to selection change")
            image_view.flush_brush_session()

    annotation_controller_module._on_annotation_selected(
        window,
        app_state,
        annotation_key,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )
    _debug_trace(
        f"_on_annotation_selected applied state selected_annotation={app_state.selected_annotation_key!s}"
    )

    if image_view is not None and app_state.current_tool_mode == "brush":
        _debug_trace("_on_annotation_selected preparing brush session")
        image_view.prepare_brush_session(annotation_key)
    _update_change_annotation_category_button_state(window, app_state)
    _debug_trace("_on_annotation_selected end")


def _update_change_annotation_category_button_state(window: QMainWindow, app_state: AppState) -> None:
    button = window.findChild(QPushButton, "changeAnnotationCategoryButton")
    if button is None:
        return
    button.setEnabled(isinstance(app_state.selected_annotation_key, str))


def _set_all_annotations_visibility(window: QMainWindow, app_state: AppState, visible: bool) -> None:
    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]
    annotation_visibility = app_state.annotation_visibility or {}
    for index, annotation in enumerate(annotations, start=1):
        annotation_key = _annotation_visibility_key(annotation, index)
        annotation_visibility[annotation_key] = visible
    app_state.annotation_visibility = annotation_visibility
    _refresh_annotation_visibility(window, app_state)


def _show_all_annotations(window: QMainWindow, app_state: AppState) -> None:
    _set_all_annotations_visibility(window, app_state, True)


def _hide_all_annotations(window: QMainWindow, app_state: AppState) -> None:
    _set_all_annotations_visibility(window, app_state, False)


def _wire_annotation_buttons(
    window: QMainWindow,
    app_state: AppState,
    workflow_controller: AnnotationWorkflowController,
) -> None:
    show_all_button = window.findChild(QPushButton, "showAllAnnotationsButton")
    if show_all_button is not None:
        show_all_button.clicked.connect(lambda: _show_all_annotations(window, app_state))

    hide_all_button = window.findChild(QPushButton, "hideAllAnnotationsButton")
    if hide_all_button is not None:
        hide_all_button.clicked.connect(lambda: _hide_all_annotations(window, app_state))

    change_category_button = window.findChild(QPushButton, "changeAnnotationCategoryButton")
    if change_category_button is not None:
        change_category_button.clicked.connect(workflow_controller.change_selected_annotation_category)

    _update_change_annotation_category_button_state(window, app_state)



def _on_overlay_annotation_clicked(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
    modifiers: Qt.KeyboardModifier,
) -> None:
    del app_state
    _debug_trace(
        f"_on_overlay_annotation_clicked key={annotation_key!s} modifiers={modifiers!s}"
    )
    controller = _ensure_annotations_list_controller(window)
    controller.apply_click_selection(annotation_key, modifiers)
    _debug_trace("_on_overlay_annotation_clicked apply_click_selection done")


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


def _on_polygon_draw_start(window: QMainWindow, app_state: AppState) -> bool:
    if app_state.selected_image_path is None:
        return False

    selected_category_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
        QMessageBox.information(window, "Polygon", "Please select a category for this annotation.")
        return False

    return True


def _on_polygon_prompt(
    window: QMainWindow,
    app_state: AppState,
    points: list[tuple[float, float]],
) -> None:
    if app_state.selected_image_path is None:
        return

    if len(points) < 3:
        return

    selected_category_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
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


def _wire_sam_commit_shortcuts(window: QMainWindow, workflow_controller: AnnotationWorkflowController) -> None:
    space_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), window)
    space_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
    space_shortcut.activated.connect(workflow_controller.commit_sam_preview_annotation)

    window._sam_commit_shortcut_space = space_shortcut


def _wire_annotation_delete_shortcuts(
    window: QMainWindow,
    workflow_controller: AnnotationWorkflowController,
) -> None:
    delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), window)
    delete_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
    delete_shortcut.activated.connect(workflow_controller.delete_selected_annotations)

    backspace_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Backspace), window)
    backspace_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
    backspace_shortcut.activated.connect(workflow_controller.delete_selected_annotations)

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
    app_state.sam_current_score = None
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
    _refresh_category_hotkeys(context.window)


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
    recent_projects: RecentProjectsController,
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


def _close_active_project(context: AppContext) -> None:
    project_controller_module._close_active_project(
        context,
        update_selected_image=_update_selected_image,
        set_categories_in_state=_set_categories_in_state,
        set_modalities_in_state=_set_modalities_in_state,
        ensure_annotations_list_controller=_ensure_annotations_list_controller,
        ensure_image_list_controller=_ensure_image_list_controller,
    )


def _wire_actions(app: QApplication, context: AppContext) -> None:
    project_controller_module._wire_actions(
        context,
        app,
        open_project=_open_project,
        populate_open_recent_menu=_populate_open_recent_menu,
        create_new_project=_create_new_project,
        close_active_project=_close_active_project,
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


def _ensure_selected_sam_model_ready(window: QMainWindow, app_state: AppState) -> bool:
    """Ensure a SAM model is selected and ready before prompt/inference actions."""
    model_name = (app_state.sam_model or "").strip()
    if model_name == SAM_MODEL_NO_SELECTION:
        QMessageBox.information(window, "SAM", "Select a SAM model before using the SAM tool.")
        return False

    sam_manager = getattr(window, "_sam_manager", None)
    if not isinstance(sam_manager, SAMManager):
        window.statusBar().showMessage("SAM manager is not initialized.", 3000)
        return False

    if sam_manager.is_loading():
        window.statusBar().showMessage("SAM model is still loading, please wait...", 3000)
        return False

    if sam_manager.is_model_ready():
        return True

    return _apply_sam_model_selection(window, app_state, model_name)


def _apply_sam_model_selection(window: QMainWindow, app_state: AppState, model_name: str) -> bool:
    """Select a SAM model using the SAMManager."""
    sam_manager = getattr(window, "_sam_manager", None)
    if sam_manager is not None and isinstance(sam_manager, SAMManager):
        return sam_manager.select_model(window, model_name)
    return False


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
    recent_projects: RecentProjectsController,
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


def _wire_reactive_state_bindings(window: QMainWindow, app_state: AppState) -> None:
    """Connect reactive Tool/SAM state signals to UI consumers."""
    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is None:
        return

    # Direct UI updates for tool properties
    app_state.tool.brushSizeChanged.connect(image_view.set_brush_size)
    app_state.tool.eraserSizeChanged.connect(image_view.set_eraser_size)
    app_state.sam.inputModeChanged.connect(image_view.set_sam_input_mode)
    app_state.sam.pointLabelChanged.connect(image_view.set_sam_point_label)
    
    # Wire SAM preview/prompt state changes to trigger overlay refresh
    _create_sam_overlay_refresh_bridge(window, app_state)
    
    # Wire selection state changes
    _create_selection_change_bridge(window, app_state)


def _create_selection_change_bridge(window: QMainWindow, app_state: AppState) -> None:
    """Create observer bridge that handles selection state changes (image/annotation).
    
    This enables reactive updates when the selected image or annotation changes.
    """
    from PySide6.QtCore import Slot
    
    class _SelectionChangeBridge(QObject):
        """Observes selection state changes and triggers appropriate handlers."""
        
        def __init__(self, window_ref: QMainWindow, state_ref: AppState, parent: QObject | None = None) -> None:
            super().__init__(parent)
            self.window_ref = window_ref
            self.state_ref = state_ref
        
        @Slot(object)
        def on_selected_image_path_changed(self, new_path):
            """Called when selected image path changes; triggers annotation refresh."""
            _refresh_annotation_visibility(self.window_ref, self.state_ref)
        
        @Slot(object)
        def on_selected_annotation_key_changed(self, new_key):
            """Called when selected annotation changes; triggers visibility refresh."""
            _refresh_annotation_visibility(self.window_ref, self.state_ref)
    
    bridge = _SelectionChangeBridge(window, app_state, parent=window)
    window._selection_change_bridge = bridge
    
    # Connect selection state signals to handlers
    app_state.selection.selectedImagePathChanged.connect(bridge.on_selected_image_path_changed)
    app_state.selection.selectedAnnotationKeyChanged.connect(bridge.on_selected_annotation_key_changed)


def _create_sam_overlay_refresh_bridge(window: QMainWindow, app_state: AppState) -> None:
    """Create observer bridge that refreshes annotation overlays on SAM state changes.
    
    This enables reactive updates to annotation overlays when SAM prompts or preview
    results change (point prompts, box prompt, preview mask, preview score).
    """
    from PySide6.QtCore import Slot
    
    class _SAMOverlayRefreshBridge(QObject):
        """Observes SAM state changes and refreshes annotation overlays."""
        
        def __init__(self, window_ref: QMainWindow, state_ref: AppState, parent: QObject | None = None) -> None:
            super().__init__(parent)
            self.window_ref = window_ref
            self.state_ref = state_ref
        
        @Slot()
        def on_sam_state_changed(self) -> None:
            """Called when SAM prompt/preview state changes; triggers overlay refresh."""
            _refresh_annotation_visibility(self.window_ref, self.state_ref)
    
    bridge = _SAMOverlayRefreshBridge(window, app_state, parent=window)
    window._sam_overlay_refresh_bridge = bridge
    
    # Connect SAM preview/prompt state signals to overlay refresh
    app_state.sam.pointPromptsChanged.connect(bridge.on_sam_state_changed)
    app_state.sam.boxPromptChanged.connect(bridge.on_sam_state_changed)
    app_state.sam.currentMaskChanged.connect(bridge.on_sam_state_changed)
    app_state.sam.currentScoreChanged.connect(bridge.on_sam_state_changed)


def create_main_window() -> QMainWindow:
    return ui_initialization_module.create_main_window(AnnotationView)


def main() -> int:
    sys.argv = configure_from_argv(sys.argv)

    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    app.setStyle("Fusion") #enable automatic support for dark mode

    if is_debug_trace_enabled():
        faulthandler.enable(all_threads=True)
        _debug_trace("faulthandler enabled")

    app.setOrganizationName("DabblingBadgerLLC")
    app.setApplicationName("Visverity")

    app_state = AppState()
    app_state.categories = []
    app_state.category_visibility = {}
    app_state.category_colors = {}
    app_state.selected_image_annotations = []
    app_state.annotation_visibility = {}
    app_state.sam_point_prompts = []
    app_state.sam_box_prompt = None
    app_state.sam_current_mask = None
    app_state.sam_current_score = None
    app.setProperty("app_state", app_state)
    recent_projects = RecentProjectsController()

    window = create_main_window()
    window.app_state = app_state
    context = _build_app_context(window, app_state, recent_projects)
    _restore_application_settings(window, app_state)
    
    # Initialize undo/redo management
    undo_manager = UndoManager(main_window=window, undo_limit=100)
    window.undo_manager = undo_manager
    
    # Initialize SAM manager
    sam_manager = SAMManager(app_state, parent=window)
    window._sam_manager = sam_manager
    
    # Connect SAMState signals for reactive UI updates
    app_state.sam.currentMaskChanged.connect(
        lambda: _refresh_annotation_visibility(window, app_state)
    )

    annotation_workflow_controller = AnnotationWorkflowController(
        window,
        app_state,
        ensure_categories_list_controller=_ensure_categories_list_controller,
        ensure_annotations_list_controller=_ensure_annotations_list_controller,
        find_selected_annotation_index=_find_selected_annotation_index,
        apply_annotations_snapshot=_apply_annotations_snapshot,
        apply_deleted_annotations=_apply_deleted_annotations,
        coerce_sam_score=_coerce_sam_score,
        update_change_annotation_category_button_state=_update_change_annotation_category_button_state,
    )
    
    _ensure_image_list_controller(window, app_state).clear()
    _ensure_categories_list_controller(window, app_state).clear()
    _ensure_modalities_list_controller(window, app_state).clear()
    _ensure_annotations_list_controller(window).clear()
    _wire_actions(app, context)
    _wire_tool_mode_actions(window, app_state)
    _wire_brush_size_selector(window, app_state)
    _wire_eraser_size_selector(window, app_state)
    _wire_sam_controls(window, app_state)
    _wire_sam_commit_shortcuts(window, annotation_workflow_controller)
    _wire_annotation_delete_shortcuts(window, annotation_workflow_controller)
    _wire_annotation_buttons(window, app_state, annotation_workflow_controller)
    _wire_category_buttons(window, app_state)
    _wire_category_hotkeys(app, window, app_state)

    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None:
        image_view.set_brush_size(app_state.brush_size_px)
        image_view.set_eraser_size(app_state.eraser_size_px)
        image_view.set_sam_input_mode(app_state.sam_input_mode)
        image_view.set_sam_point_label(app_state.sam_point_label)
        _wire_reactive_state_bindings(window, app_state)
        image_view.set_annotation_callbacks(
            on_bbox_selected=partial(_on_overlay_annotation_clicked, window, app_state),
            on_bbox_changed=context.on_bbox_geometry_changed,
            on_polygon_changed=partial(_on_polygon_geometry_changed, window, app_state),
            can_edit_mask=context.can_edit_mask,
            on_mask_brushed=context.on_mask_brushed,
            on_mask_erased=context.on_mask_erased,
            on_bbox_prompt=partial(_on_bbox_prompt, window, app_state),
            on_polygon_draw_start=partial(_on_polygon_draw_start, window, app_state),
            on_polygon_prompt=partial(_on_polygon_prompt, window, app_state),
            on_sam_point_prompt=sam_manager.add_point_prompt,
            on_sam_box_prompt=sam_manager.add_box_prompt,
            on_sam_commit_requested=annotation_workflow_controller.commit_sam_preview_annotation,
            on_sam_reset_requested=partial(_reset_pending_sam_preview, window, app_state),
        )

    _wire_display_settings_bindings(window, app_state)

    app.aboutToQuit.connect(context.save_window_settings)
    app.aboutToQuit.connect(context.shutdown_annotation_cache_executor)
    app.aboutToQuit.connect(sam_manager.shutdown)

    _apply_toolbar_icons(window)
    window.show()
    QTimer.singleShot(0, context.apply_default_splitter_sizes)
    return app.exec()
