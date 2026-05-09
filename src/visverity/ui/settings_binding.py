from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QCheckBox, QMainWindow, QSlider

from visverity.app_state import AppState


TOOL_SIZE_MIN = 1
TOOL_SIZE_MAX = 120


def _save_setting(key: str, value: Any) -> None:
    settings = QSettings()
    settings.setValue(key, value)
    settings.sync()


def _save_window_settings(
    window: QMainWindow,
    *,
    settings_window_width: str,
    settings_window_height: str,
    save_setting: Callable[[str, Any], None] | None = None,
) -> None:
    writer = save_setting or _save_setting
    writer(settings_window_width, window.width())
    writer(settings_window_height, window.height())


def _restore_application_settings(
    window: QMainWindow,
    app_state: AppState,
    *,
    settings_window_width: str,
    settings_window_height: str,
    settings_show_category_names: str,
    settings_show_annotation_ids: str,
    settings_marker_opacity: str,
    settings_eraser_size: str,
    settings_brush_size: str,
    settings_sam_model: str,
    settings_sam_input_mode: str,
    settings_sam_point_label: str,
    settings_sam_prompt: str,
) -> None:
    settings = QSettings()

    width = settings.value(settings_window_width, window.width(), type=int)
    height = settings.value(settings_window_height, window.height(), type=int)
    if width > 0 and height > 0:
        window.resize(width, height)

    show_names_cb = window.findChild(QCheckBox, "showCategoryNamesCheckBox")
    if show_names_cb is not None:
        show_names_cb.setChecked(
            settings.value(
                settings_show_category_names,
                show_names_cb.isChecked(),
                type=bool,
            )
        )

    show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
    if show_ids_cb is not None:
        show_ids_cb.setChecked(
            settings.value(
                settings_show_annotation_ids,
                show_ids_cb.isChecked(),
                type=bool,
            )
        )

    opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
    if opacity_slider is not None:
        opacity_value = settings.value(
            settings_marker_opacity,
            opacity_slider.value(),
            type=int,
        )
        opacity_slider.setValue(
            max(opacity_slider.minimum(), min(opacity_slider.maximum(), opacity_value))
        )

    eraser_size = settings.value(
        settings_eraser_size,
        app_state.tool.eraser_size_px,
        type=int,
    )
    app_state.tool.eraser_size_px = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(eraser_size)))

    brush_size = settings.value(
        settings_brush_size,
        app_state.tool.brush_size_px,
        type=int,
    )
    app_state.tool.brush_size_px = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(brush_size)))

    sam_model = settings.value(
        settings_sam_model,
        app_state.sam.sam_model,
        type=str,
    )
    current_sam_model = app_state.sam.sam_model
    app_state.sam.sam_model = (sam_model or current_sam_model).strip() or current_sam_model

    sam_input_mode = settings.value(
        settings_sam_input_mode,
        app_state.sam.sam_input_mode,
        type=str,
    )
    app_state.sam.sam_input_mode = "box" if sam_input_mode == "box" else "point"

    sam_point_label = settings.value(
        settings_sam_point_label,
        app_state.sam.sam_point_label,
        type=str,
    )
    app_state.sam.sam_point_label = "neg" if sam_point_label == "neg" else "pos"

    sam_prompt = settings.value(
        settings_sam_prompt,
        app_state.sam.sam_prompt,
        type=str,
    )
    app_state.sam.sam_prompt = sam_prompt or ""


def _wire_display_settings_bindings(
    window: QMainWindow,
    app_state: AppState,
    *,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
    save_setting: Callable[[str, Any], None],
    settings_show_category_names: str,
    settings_show_annotation_ids: str,
    settings_marker_opacity: str,
) -> None:
    show_names_cb = window.findChild(QCheckBox, "showCategoryNamesCheckBox")
    if show_names_cb is not None:
        show_names_cb.stateChanged.connect(
            lambda _: refresh_annotation_visibility(window, app_state)
        )
        show_names_cb.stateChanged.connect(
            lambda _: save_setting(
                settings_show_category_names,
                show_names_cb.isChecked(),
            )
        )

    show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
    if show_ids_cb is not None:
        show_ids_cb.stateChanged.connect(
            lambda _: refresh_annotation_visibility(window, app_state)
        )
        show_ids_cb.stateChanged.connect(
            lambda _: save_setting(
                settings_show_annotation_ids,
                show_ids_cb.isChecked(),
            )
        )

    opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
    overlay_refresh_timer = QTimer(window)
    overlay_refresh_timer.setSingleShot(True)
    overlay_refresh_timer.setInterval(20)
    overlay_refresh_timer.timeout.connect(lambda: refresh_annotation_visibility(window, app_state))
    window._overlay_refresh_timer = overlay_refresh_timer
    if opacity_slider is not None:
        opacity_slider.valueChanged.connect(
            lambda _: overlay_refresh_timer.start()
        )
        opacity_slider.valueChanged.connect(
            lambda value: save_setting(settings_marker_opacity, int(value))
        )
