from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QCheckBox, QMainWindow, QSlider

from visverity.app_services import require_app_services
from visverity.app_state import AppState


TOOL_SIZE_MIN = 1
TOOL_SIZE_MAX = 120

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


def _save_setting(key: str, value: Any) -> None:
    settings = QSettings()
    settings.setValue(key, value)
    settings.sync()


def _save_window_settings(window: QMainWindow) -> None:
    _save_setting(SETTINGS_WINDOW_WIDTH, window.width())
    _save_setting(SETTINGS_WINDOW_HEIGHT, window.height())


def _restore_application_settings(
    window: QMainWindow,
    app_state: AppState,
) -> None:
    settings = QSettings()

    width = settings.value(SETTINGS_WINDOW_WIDTH, window.width(), type=int)
    height = settings.value(SETTINGS_WINDOW_HEIGHT, window.height(), type=int)
    if width > 0 and height > 0:
        window.resize(width, height)

    show_names_cb = window.findChild(QCheckBox, "showCategoryNamesCheckBox")
    if show_names_cb is not None:
        saved_value = settings.value(
            SETTINGS_SHOW_CATEGORY_NAMES,
            show_names_cb.isChecked(),
            type=bool,
        )
        show_names_cb.setChecked(saved_value)
        app_state.viewport.show_category_names = saved_value

    show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
    if show_ids_cb is not None:
        saved_value = settings.value(
            SETTINGS_SHOW_ANNOTATION_IDS,
            show_ids_cb.isChecked(),
            type=bool,
        )
        show_ids_cb.setChecked(saved_value)
        app_state.viewport.show_annotation_ids = saved_value

    opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
    if opacity_slider is not None:
        opacity_value = settings.value(
            SETTINGS_MARKER_OPACITY,
            opacity_slider.value(),
            type=int,
        )
        opacity_value = max(opacity_slider.minimum(), min(opacity_slider.maximum(), opacity_value))
        opacity_slider.setValue(opacity_value)
        app_state.viewport.marker_opacity = opacity_value

    eraser_size = settings.value(
        SETTINGS_ERASER_SIZE,
        app_state.tool.eraser_size_px,
        type=int,
    )
    app_state.tool.eraser_size_px = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(eraser_size)))

    brush_size = settings.value(
        SETTINGS_BRUSH_SIZE,
        app_state.tool.brush_size_px,
        type=int,
    )
    app_state.tool.brush_size_px = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(brush_size)))

    sam_model = settings.value(
        SETTINGS_SAM_MODEL,
        app_state.sam.sam_model,
        type=str,
    )
    current_sam_model = app_state.sam.sam_model
    app_state.sam.sam_model = (sam_model or current_sam_model).strip() or current_sam_model

    sam_input_mode = settings.value(
        SETTINGS_SAM_INPUT_MODE,
        app_state.sam.sam_input_mode,
        type=str,
    )
    app_state.sam.sam_input_mode = "box" if sam_input_mode == "box" else "point"

    sam_point_label = settings.value(
        SETTINGS_SAM_POINT_LABEL,
        app_state.sam.sam_point_label,
        type=str,
    )
    app_state.sam.sam_point_label = "neg" if sam_point_label == "neg" else "pos"

    sam_prompt = settings.value(
        SETTINGS_SAM_PROMPT,
        app_state.sam.sam_prompt,
        type=str,
    )
    app_state.sam.sam_prompt = sam_prompt or ""


def _wire_display_settings_bindings(
    window: QMainWindow,
    app_state: AppState,
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    show_names_cb = window.findChild(QCheckBox, "showCategoryNamesCheckBox")
    if show_names_cb is not None:
        # UI → state
        show_names_cb.stateChanged.connect(
            lambda _: app_state.viewport.__setattr__("show_category_names", show_names_cb.isChecked())
        )
        # State → UI + refresh + save
        app_state.viewport.showCategoryNamesChanged.connect(
            lambda checked: show_names_cb.setChecked(checked)
        )
        app_state.viewport.showCategoryNamesChanged.connect(
            lambda _: refresh_annotation_visibility(window, app_state)
        )
        app_state.viewport.showCategoryNamesChanged.connect(
            lambda checked: _save_setting(SETTINGS_SHOW_CATEGORY_NAMES, checked)
        )

    show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
    if show_ids_cb is not None:
        # UI → state
        show_ids_cb.stateChanged.connect(
            lambda _: app_state.viewport.__setattr__("show_annotation_ids", show_ids_cb.isChecked())
        )
        # State → UI + refresh + save
        app_state.viewport.showAnnotationIdsChanged.connect(
            lambda checked: show_ids_cb.setChecked(checked)
        )
        app_state.viewport.showAnnotationIdsChanged.connect(
            lambda _: refresh_annotation_visibility(window, app_state)
        )
        app_state.viewport.showAnnotationIdsChanged.connect(
            lambda checked: _save_setting(SETTINGS_SHOW_ANNOTATION_IDS, checked)
        )

    opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
    overlay_refresh_timer = QTimer(window)
    overlay_refresh_timer.setSingleShot(True)
    overlay_refresh_timer.setInterval(20)

    def _on_overlay_refresh_timeout() -> None:
        refresh_annotation_visibility(window, app_state)

    overlay_refresh_timer.timeout.connect(_on_overlay_refresh_timeout)
    services = require_app_services(window)
    services.ui_state.overlay_refresh_timer = overlay_refresh_timer
    if opacity_slider is not None:
        # UI → state
        opacity_slider.valueChanged.connect(
            lambda value: app_state.viewport.__setattr__("marker_opacity", int(value))
        )
        # State → UI + save + trigger refresh
        app_state.viewport.markerOpacityChanged.connect(
            lambda opacity: opacity_slider.setValue(opacity)
        )
        app_state.viewport.markerOpacityChanged.connect(
            lambda _: overlay_refresh_timer.start()
        )
        app_state.viewport.markerOpacityChanged.connect(
            lambda opacity: _save_setting(SETTINGS_MARKER_OPACITY, int(opacity))
        )
