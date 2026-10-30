from __future__ import annotations

from dataclasses import dataclass, field

from typing import Any, cast

from PySide6.QtCore import QByteArray, QSettings, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QCheckBox, QDockWidget, QMainWindow, QSlider, QWidget

from visverity.state.app_state import AppState
from visverity.services.settings.settings_keys import SettingKeys, WINDOW_STATE_SCHEMA, TOOL_SIZE_MIN, TOOL_SIZE_MAX


_DOCK_VISIBILITY_KEY_BY_OBJECT = {
    "mediaDockWidget": "window/docks/media_visible",
    "classesDockWidget": "window/docks/classes_visible",
    "annotationsDockWidget": "window/docks/annotations_visible",
    "samDockWidget": "window/docks/sam_visible",
}

_DOCK_ACTION_KEYS: tuple[tuple[str, str, str], ...] = (
    ("mediaDockWidget", "actionShowMedia", SettingKeys.dock_media_visible),
    ("classesDockWidget", "actionShowClasses", SettingKeys.dock_classes_visible),
    ("annotationsDockWidget", "actionShowAnnotations", SettingKeys.dock_annotations_visible),
    ("samDockWidget", "actionShowSAM", SettingKeys.dock_sam_visible),
)


@dataclass(slots=True)
class SettingsController:
    """Controller scaffold for main-window settings workflow."""

    _display_settings_wired: bool = field(default=False, init=False)

    def get_setting(self, key: str, default: Any | None = None) -> Any:
        settings = QSettings()
        return settings.value(key, default)

    def save_setting(self, key: str, value: Any) -> None:
        settings = QSettings()
        settings.setValue(key, value)
        settings.sync()

    def save_window_settings(self, window: QMainWindow) -> None:
        state = window.saveState(1)
        self.save_setting("window/width", window.width())
        self.save_setting("window/height", window.height())
        self.save_setting("window/state", state)
        self.save_setting("window/state_schema", "dock-layout-v2")

        find_child = getattr(window, "findChild", None)
        if not callable(find_child):
            return

        for dock_name, key in _DOCK_VISIBILITY_KEY_BY_OBJECT.items():
            dock = cast(QDockWidget | None, find_child(QDockWidget, dock_name))
            if dock is None:
                continue
            self.save_setting(key, bool(dock.isVisible()))

        self._save_oxen_view_settings(find_child)

    def _save_oxen_view_settings(self, find_child: Any) -> None:
        # Looked up by object name because importing OxenController here would be circular.
        oxen_view = find_child(QWidget, "oxenController")
        capture = getattr(oxen_view, "view_settings", None)
        if not callable(capture):
            return
        state = capture()
        self.save_setting(SettingKeys.oxen_graph_expanded, bool(state["graph_expanded"]))
        self.save_setting(SettingKeys.oxen_branches_expanded, bool(state["branches_expanded"]))
        self.save_setting(
            SettingKeys.oxen_history_column_widths,
            ",".join(str(int(width)) for width in state["history_column_widths"]),
        )

    def _restore_oxen_view_settings(self, window: QMainWindow, settings: QSettings) -> None:
        oxen_view = window.findChild(QWidget, "oxenController")
        apply = getattr(oxen_view, "apply_view_settings", None)
        if not callable(apply):
            return
        apply(
            {
                "graph_expanded": settings.value(SettingKeys.oxen_graph_expanded, False, type=bool),
                "branches_expanded": settings.value(SettingKeys.oxen_branches_expanded, False, type=bool),
                "history_column_widths": settings.value(SettingKeys.oxen_history_column_widths, "", type=str),
            }
        )

    def wire_display_settings_bindings(self, app_state: AppState) -> None:
        if self._display_settings_wired:
            return

        app_state.sam.modelChanged.connect(
            lambda model_name: self.save_setting("tools/sam_model", model_name)
        )
        app_state.sam.inputModeChanged.connect(
            lambda mode_name: self.save_setting("tools/sam_input_mode", mode_name)
        )
        app_state.sam.pointLabelChanged.connect(
            lambda label_name: self.save_setting("tools/sam_point_label", label_name)
        )
        app_state.viewport.showClassNamesChanged.connect(
            lambda checked: self.save_setting("display/show_class_names", checked)
        )
        app_state.viewport.showAnnotationIdsChanged.connect(
            lambda checked: self.save_setting("display/show_annotation_ids", checked)
        )
        app_state.viewport.markerOpacityChanged.connect(
            lambda opacity: self.save_setting("display/marker_opacity", int(opacity))
        )

        self._display_settings_wired = True

    def _apply_default_dock_layout(self, window: QMainWindow) -> None:
        media_dock = window.findChild(QDockWidget, "mediaDockWidget")
        classes_dock = window.findChild(QDockWidget, "classesDockWidget")
        annotations_dock = window.findChild(QDockWidget, "annotationsDockWidget")
        sam_dock = window.findChild(QDockWidget, "samDockWidget")
        if sam_dock is None:
            sam_dock = window.findChild(QDockWidget, "sAMDockWidget")

        if media_dock is not None:
            window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, media_dock)
            media_dock.setVisible(True)
        if classes_dock is not None:
            window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, classes_dock)
            classes_dock.setVisible(True)
        if media_dock is not None and classes_dock is not None:
            window.splitDockWidget(media_dock, classes_dock, Qt.Orientation.Vertical)

        if annotations_dock is not None:
            window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, annotations_dock)
            annotations_dock.setVisible(True)
        if sam_dock is not None:
            window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, sam_dock)
            sam_dock.setVisible(True)
        if annotations_dock is not None and sam_dock is not None:
            window.splitDockWidget(annotations_dock, sam_dock, Qt.Orientation.Vertical)

    def _restore_or_apply_default_dock_layout(self, window: QMainWindow, settings: QSettings) -> None:
        stored_schema = settings.value(SettingKeys.window_state_schema, "", type=str)
        if stored_schema != WINDOW_STATE_SCHEMA:
            self._apply_default_dock_layout(window)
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
            self._apply_default_dock_layout(window)

    def _restore_explicit_dock_visibility(self, window: QMainWindow, settings: QSettings) -> None:
        for dock_name, action_name, key in _DOCK_ACTION_KEYS:
            if not settings.contains(key):
                continue

            visible = settings.value(key, True, type=bool)
            dock = window.findChild(QDockWidget, dock_name)
            action = window.findChild(QAction, action_name)

            if dock is not None:
                dock.setVisible(bool(visible))
            if action is not None:
                action.setChecked(bool(visible))

    def restore_application_settings(self, window: QMainWindow, app_state: AppState) -> None:
        settings = QSettings()

        width = cast(int, settings.value(SettingKeys.window_width, window.width(), type=int))
        height = cast(int, settings.value(SettingKeys.window_height, window.height(), type=int))
        if width > 0 and height > 0:
            window.resize(width, height)

        self._restore_or_apply_default_dock_layout(window, settings)
        self._restore_explicit_dock_visibility(window, settings)

        show_names_cb = window.findChild(QCheckBox, "showClassNamesCheckBox")
        if show_names_cb is not None:
            saved_value = cast(bool,settings.value(
                SettingKeys.show_class_names,
                show_names_cb.isChecked(),
                type=bool,
            ))
            show_names_cb.setChecked(saved_value)
            app_state.viewport.show_class_names = saved_value

        show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
        if show_ids_cb is not None:
            saved_value = cast(bool,settings.value(
                SettingKeys.show_annotation_ids,
                show_ids_cb.isChecked(),
                type=bool,
            ))
            show_ids_cb.setChecked(saved_value)
            app_state.viewport.show_annotation_ids = saved_value

        opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
        if opacity_slider is not None:
            opacity_value = cast(int, settings.value(
                SettingKeys.marker_opacity,
                opacity_slider.value(),
                type=int,
            ))
            opacity_value = max(opacity_slider.minimum(), min(opacity_slider.maximum(), opacity_value))
            opacity_slider.setValue(opacity_value)
            app_state.viewport.marker_opacity = opacity_value

        eraser_size = cast(int, settings.value(
            SettingKeys.eraser_size,
            app_state.tool.eraser_size_px,
            type=int,
        ))
        app_state.tool.eraser_size_px = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(eraser_size)))

        brush_size = cast(int, settings.value(
            SettingKeys.brush_size,
            app_state.tool.brush_size_px,
            type=int,
        ))
        app_state.tool.brush_size_px = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(brush_size)))

        sam_model = cast(str, settings.value(
            SettingKeys.sam_model,
            app_state.sam.sam_model,
            type=str,
        ))
        current_sam_model = app_state.sam.sam_model
        app_state.sam.sam_model = (sam_model or current_sam_model).strip() or current_sam_model

        sam_input_mode = cast(str, settings.value(
            SettingKeys.sam_input_mode,
            app_state.sam.sam_input_mode,
            type=str,
        ))
        app_state.sam.sam_input_mode = "box" if sam_input_mode == "box" else "point"

        sam_point_label = cast(str, settings.value(
            SettingKeys.sam_point_label,
            app_state.sam.sam_point_label,
            type=str,
        ))
        app_state.sam.sam_point_label = "neg" if sam_point_label == "neg" else "pos"

        sam_prompt = cast(str, settings.value(
            SettingKeys.sam_prompt,
            app_state.sam.sam_prompt,
            type=str,
        ))
        app_state.sam.sam_prompt = sam_prompt or ""

        self._restore_oxen_view_settings(window, settings)