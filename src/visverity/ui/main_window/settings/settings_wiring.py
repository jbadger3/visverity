from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QByteArray, QSettings, QTimer, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QCheckBox, QDockWidget, QMainWindow, QSlider

from visverity.state.app_state import AppState
from visverity.services.annotation_sync import UIRuntimeState
from visverity.ui.main_window.toolbar.toolbar_controller import ToolbarController
from visverity.ui.main_window.settings.settings_controller import SettingsController


TOOL_SIZE_MIN = ToolbarController.TOOL_SIZE_MIN
TOOL_SIZE_MAX = ToolbarController.TOOL_SIZE_MAX

class SettingKeys:
    show_category_names = "display/show_category_names"
    show_annotation_ids = "display/show_annotation_ids"
    marker_opacity = "display/marker_opacity"
    window_width = "window/width"
    window_height = "window/height"
    window_state = "window/state"
    window_state_schema = "window/state_schema"
    dock_media_visible = "window/docks/media_visible"
    dock_categories_visible = "window/docks/categories_visible"
    dock_annotations_visible = "window/docks/annotations_visible"
    dock_sam_visible = "window/docks/sam_visible"
    brush_size = "tools/brush_size"
    eraser_size = "tools/eraser_size"
    sam_model = "tools/sam_model"
    sam_input_mode = "tools/sam_input_mode"
    sam_point_label = "tools/sam_point_label"
    sam_prompt = "tools/sam_prompt"
    accepted_app_license = "licenses/accepted_app"
    accepted_sam3_license = "licenses/accepted_sam3"


WINDOW_STATE_SCHEMA = "dock-layout-v2"

_DOCK_ACTION_KEYS: tuple[tuple[str, str, str], ...] = (
    ("mediaDockWidget", "actionShowMedia", SettingKeys.dock_media_visible),
    ("categoriesDockWidget", "actionShowCategories", SettingKeys.dock_categories_visible),
    ("annotationsDockWidget", "actionShowAnnotations", SettingKeys.dock_annotations_visible),
    ("samDockWidget", "actionShowSAM", SettingKeys.dock_sam_visible),
)


def _apply_default_dock_layout(window: QMainWindow) -> None:
    media_dock = window.findChild(QDockWidget, "mediaDockWidget")
    categories_dock = window.findChild(QDockWidget, "categoriesDockWidget")
    annotations_dock = window.findChild(QDockWidget, "annotationsDockWidget")
    sam_dock = window.findChild(QDockWidget, "samDockWidget")
    if sam_dock is None:
        sam_dock = window.findChild(QDockWidget, "sAMDockWidget")

    if media_dock is not None:
        window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, media_dock)
        media_dock.setVisible(True)
    if categories_dock is not None:
        window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, categories_dock)
        categories_dock.setVisible(True)
    if media_dock is not None and categories_dock is not None:
        window.splitDockWidget(media_dock, categories_dock, Qt.Orientation.Vertical)

    if annotations_dock is not None:
        window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, annotations_dock)
        annotations_dock.setVisible(True)
    if sam_dock is not None:
        window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, sam_dock)
        sam_dock.setVisible(True)
    if annotations_dock is not None and sam_dock is not None:
        window.splitDockWidget(annotations_dock, sam_dock, Qt.Orientation.Vertical)


def _restore_or_apply_default_dock_layout(window: QMainWindow, settings: QSettings) -> None:
    stored_schema = settings.value(SettingKeys.window_state_schema, "", type=str)
    if stored_schema != WINDOW_STATE_SCHEMA:
        _apply_default_dock_layout(window)
        return

    state_value = settings.value(SettingKeys.window_state)
    restored = False

    if isinstance(state_value, QByteArray):
        restored = not state_value.isEmpty() and window.restoreState(state_value, 1)
    elif isinstance(state_value, (bytes, bytearray)):
        restored = window.restoreState(QByteArray(state_value), 1)
    elif isinstance(state_value, str) and state_value:
        restored = window.restoreState(QByteArray.fromBase64(state_value.encode("ascii")), 1)

    if not restored:
        _apply_default_dock_layout(window)


def _restore_explicit_dock_visibility(window: QMainWindow, settings: QSettings) -> None:
    for dock_name, action_name, key in _DOCK_ACTION_KEYS:
        has_value = settings.contains(key)
        if not has_value:
            continue

        visible = settings.value(key, True, type=bool)
        dock = window.findChild(QDockWidget, dock_name)
        action = window.findChild(QAction, action_name)

        if dock is not None:
            dock.setVisible(bool(visible))
        if action is not None:
            action.setChecked(bool(visible))


def restore_application_settings(
    window: QMainWindow,
    app_state: AppState,
) -> None:
    settings = QSettings()

    width = settings.value(SettingKeys.window_width, window.width(), type=int)
    height = settings.value(SettingKeys.window_height, window.height(), type=int)
    if width > 0 and height > 0:
        window.resize(width, height)

    _restore_or_apply_default_dock_layout(window, settings)
    _restore_explicit_dock_visibility(window, settings)

    show_names_cb = window.findChild(QCheckBox, "showCategoryNamesCheckBox")
    if show_names_cb is not None:
        saved_value = settings.value(
            SettingKeys.show_category_names,
            show_names_cb.isChecked(),
            type=bool,
        )
        show_names_cb.setChecked(saved_value)
        app_state.viewport.show_category_names = saved_value

    show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
    if show_ids_cb is not None:
        saved_value = settings.value(
            SettingKeys.show_annotation_ids,
            show_ids_cb.isChecked(),
            type=bool,
        )
        show_ids_cb.setChecked(saved_value)
        app_state.viewport.show_annotation_ids = saved_value

    opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
    if opacity_slider is not None:
        opacity_value = settings.value(
            SettingKeys.marker_opacity,
            opacity_slider.value(),
            type=int,
        )
        opacity_value = max(opacity_slider.minimum(), min(opacity_slider.maximum(), opacity_value))
        opacity_slider.setValue(opacity_value)
        app_state.viewport.marker_opacity = opacity_value

    eraser_size = settings.value(
        SettingKeys.eraser_size,
        app_state.tool.eraser_size_px,
        type=int,
    )
    app_state.tool.eraser_size_px = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(eraser_size)))

    brush_size = settings.value(
        SettingKeys.brush_size,
        app_state.tool.brush_size_px,
        type=int,
    )
    app_state.tool.brush_size_px = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(brush_size)))

    sam_model = settings.value(
        SettingKeys.sam_model,
        app_state.sam.sam_model,
        type=str,
    )
    current_sam_model = app_state.sam.sam_model
    app_state.sam.sam_model = (sam_model or current_sam_model).strip() or current_sam_model

    sam_input_mode = settings.value(
        SettingKeys.sam_input_mode,
        app_state.sam.sam_input_mode,
        type=str,
    )
    app_state.sam.sam_input_mode = "box" if sam_input_mode == "box" else "point"

    sam_point_label = settings.value(
        SettingKeys.sam_point_label,
        app_state.sam.sam_point_label,
        type=str,
    )
    app_state.sam.sam_point_label = "neg" if sam_point_label == "neg" else "pos"

    sam_prompt = settings.value(
        SettingKeys.sam_prompt,
        app_state.sam.sam_prompt,
        type=str,
    )
    app_state.sam.sam_prompt = sam_prompt or ""


def wire_display_settings_bindings(
    window: QMainWindow,
    app_state: AppState,
    *,
    toolbar_controller: ToolbarController,
    settings_controller: SettingsController,
    ui_state: UIRuntimeState,
    refresh_annotation_visibility: Callable[[], None],
) -> None:
    app_state.sam.modelChanged.connect(
        lambda model_name: settings_controller.save_setting(
            SettingKeys.sam_model,
            model_name,
        )
    )
    app_state.sam.inputModeChanged.connect(
        lambda mode_name: settings_controller.save_setting(
            SettingKeys.sam_input_mode,
            mode_name,
        )
    )
    app_state.sam.pointLabelChanged.connect(
        lambda label_name: settings_controller.save_setting(
            SettingKeys.sam_point_label,
            label_name,
        )
    )

    show_names_cb = window.findChild(QCheckBox, "showCategoryNamesCheckBox")
    if show_names_cb is not None:
        # UI -> state
        show_names_cb.stateChanged.connect(
            lambda _: app_state.viewport.__setattr__("show_category_names", show_names_cb.isChecked())
        )
        # State -> UI + refresh + save
        app_state.viewport.showCategoryNamesChanged.connect(
            lambda checked: show_names_cb.setChecked(checked)
        )
        app_state.viewport.showCategoryNamesChanged.connect(
            lambda _: refresh_annotation_visibility()
        )
        app_state.viewport.showCategoryNamesChanged.connect(
            lambda checked: settings_controller.save_setting(
                SettingKeys.show_category_names,
                checked,
            )
        )

    show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
    if show_ids_cb is not None:
        # UI -> state
        show_ids_cb.stateChanged.connect(
            lambda _: app_state.viewport.__setattr__("show_annotation_ids", show_ids_cb.isChecked())
        )
        # State -> UI + refresh + save
        app_state.viewport.showAnnotationIdsChanged.connect(
            lambda checked: show_ids_cb.setChecked(checked)
        )
        app_state.viewport.showAnnotationIdsChanged.connect(
            lambda _: refresh_annotation_visibility()
        )
        app_state.viewport.showAnnotationIdsChanged.connect(
            lambda checked: settings_controller.save_setting(
                SettingKeys.show_annotation_ids,
                checked,
            )
        )

    opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
    overlay_refresh_timer = QTimer(window)
    overlay_refresh_timer.setSingleShot(True)
    overlay_refresh_timer.setInterval(20)

    def _on_overlay_refresh_timeout() -> None:
        refresh_annotation_visibility()

    overlay_refresh_timer.timeout.connect(_on_overlay_refresh_timeout)
    ui_state.overlay_refresh_timer = overlay_refresh_timer
    if opacity_slider is not None:
        # UI -> state
        opacity_slider.valueChanged.connect(
            lambda value: app_state.viewport.__setattr__("marker_opacity", int(value))
        )
        # State -> UI + save + trigger refresh
        app_state.viewport.markerOpacityChanged.connect(
            lambda opacity: opacity_slider.setValue(opacity)
        )
        app_state.viewport.markerOpacityChanged.connect(
            lambda _: overlay_refresh_timer.start()
        )
        app_state.viewport.markerOpacityChanged.connect(
            lambda opacity: settings_controller.save_setting(
                SettingKeys.marker_opacity,
                int(opacity),
            )
        )
