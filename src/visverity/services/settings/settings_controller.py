from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite

from typing import TYPE_CHECKING, Any, ClassVar, Callable, cast

from PySide6.QtCore import QByteArray, QSettings, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QCheckBox, QDockWidget, QMainWindow, QSlider, QWidget

from visverity.inference.backend_ids import BackendId, TORCH_BACKEND_ID
from visverity.services.settings import settings_defaults as defaults
from visverity.services.settings.settings_keys import (
    SettingKeys,
    WINDOW_STATE_SCHEMA,
    TOOL_SIZE_MIN,
    TOOL_SIZE_MAX,
)

if TYPE_CHECKING:
    from visverity.state.app_state import AppState


_DOCK_VISIBILITY_KEY_BY_OBJECT = {
    "mediaDockWidget": "window/docks/media_visible",
    "classesDockWidget": "window/docks/classes_visible",
    "annotationsDockController": "window/docks/annotations_visible",
    "samDockController": "window/docks/sam_visible",
}

_DOCK_ACTION_KEYS: tuple[tuple[str, str, str], ...] = (
    ("mediaDockWidget", "actionShowMedia", SettingKeys.dock_media_visible),
    ("classesDockWidget", "actionShowClasses", SettingKeys.dock_classes_visible),
    (
        "annotationsDockController",
        "actionShowAnnotations",
        SettingKeys.dock_annotations_visible,
    ),
    ("samDockController", "actionShowSAM", SettingKeys.dock_sam_visible),
)


@dataclass(slots=True)
class SettingsController:
    """Controller scaffold for main-window settings workflow."""

    BACKENDS: ClassVar[tuple[BackendId, ...]] = defaults.BACKENDS
    DEFAULT_BACKEND: ClassVar[BackendId] = defaults.BACKEND
    COLOR_PALETTES: ClassVar[tuple[str, ...]] = defaults.COLOR_PALETTES
    DEFAULT_COLOR_PALETTE: ClassVar[str] = defaults.COLOR_PALETTE

    _display_settings_wired: bool = field(default=False, init=False)
    pytorch_available: bool = False
    on_backend_changed: Callable[[BackendId], None] | None = None

    def get_setting(self, key: str, default: Any | None = None) -> Any:
        settings = QSettings()
        return settings.value(key, default)

    def save_setting(self, key: str, value: Any) -> None:
        settings = QSettings()
        settings.setValue(key, value)
        settings.sync()

    def get_sam_model_id(self) -> str:
        return cast(
            str, QSettings().value(SettingKeys.sam_model, defaults.SAM_MODEL, type=str)
        )

    def get_sam_model_variant_id(self) -> str:
        return cast(
            str,
            QSettings().value(
                SettingKeys.sam_model_variant, defaults.SAM_MODEL_VARIANT, type=str
            ),
        )

    def get_debug_logging(self) -> bool:
        value = self.get_setting(SettingKeys.debug_logging, defaults.DEBUG_LOGGING)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def set_debug_logging(self, enabled: bool) -> None:
        from visverity.app_support.logging_runtime import get_logging_runtime

        self.save_setting(SettingKeys.debug_logging, bool(enabled))
        try:
            runtime = get_logging_runtime()
        except RuntimeError:
            return
        runtime.set_level("DEBUG" if enabled else "INFO")

    def get_version_new_datasets_using_oxen(self) -> bool:
        value = self.get_setting(
            SettingKeys.version_new_datasets_using_oxen,
            defaults.VERSION_NEW_DATASETS_USING_OXEN,
        )
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def set_version_new_datasets_using_oxen(self, enabled: bool) -> None:
        self.save_setting(SettingKeys.version_new_datasets_using_oxen, bool(enabled))

    def get_backend(self) -> BackendId:
        value = self.get_setting(SettingKeys.backend, self.DEFAULT_BACKEND)
        if value == TORCH_BACKEND_ID and not self.pytorch_available:
            return self.DEFAULT_BACKEND
        return (
            cast(BackendId, value) if value in self.BACKENDS else self.DEFAULT_BACKEND
        )

    def set_backend(self, value: BackendId) -> None:
        if value not in self.BACKENDS:
            raise ValueError(f"Unsupported backend: {value}")
        if value == TORCH_BACKEND_ID and not self.pytorch_available:
            raise PermissionError(
                "The PyTorch backend is available in VisVerity Pro. Check out VisVerity Pro for PyTorch support."
            )
        previous = self.get_backend()
        self.save_setting(SettingKeys.backend, value)
        if previous != value and self.on_backend_changed is not None:
            self.on_backend_changed(value)

    def get_color_palette(self) -> str:
        value = self.get_setting(SettingKeys.color_palette, self.DEFAULT_COLOR_PALETTE)
        if not isinstance(value, str):
            return self.DEFAULT_COLOR_PALETTE
        return value if value in self.COLOR_PALETTES else self.DEFAULT_COLOR_PALETTE

    def set_color_palette(self, value: str) -> None:
        if value not in self.COLOR_PALETTES:
            raise ValueError(f"Unsupported color palette: {value}")
        self.save_setting(SettingKeys.color_palette, value)

    def save_window_settings(self, window: QMainWindow) -> None:
        state = window.saveState(1)
        self.save_setting("window/width", window.width())
        self.save_setting("window/height", window.height())
        self.save_setting("window/state", state)
        self.save_setting("window/state_schema", WINDOW_STATE_SCHEMA)

        find_child = getattr(window, "findChild", None)
        if not callable(find_child):
            return

        for dock_name, key in _DOCK_VISIBILITY_KEY_BY_OBJECT.items():
            dock = cast(QDockWidget | None, find_child(QDockWidget, dock_name))
            if dock is None:
                continue
            self.save_setting(key, not dock.isHidden())

        self._save_oxen_view_settings(find_child)

    def _save_oxen_view_settings(self, find_child: Any) -> None:
        # Looked up by object name because importing OxenController here would be circular.
        oxen_view = find_child(QWidget, "oxenController")
        capture = getattr(oxen_view, "view_settings", None)
        if not callable(capture):
            return
        state: Any = capture()
        self.save_setting(
            SettingKeys.oxen_graph_expanded, bool(state["graph_expanded"])
        )
        self.save_setting(
            SettingKeys.oxen_branches_expanded, bool(state["branches_expanded"])
        )
        self.save_setting(
            SettingKeys.oxen_history_column_widths,
            ",".join(str(int(width)) for width in state["history_column_widths"]),
        )

    def _restore_oxen_view_settings(
        self, window: QMainWindow, settings: QSettings
    ) -> None:
        oxen_view = window.findChild(QWidget, "oxenController")
        apply = getattr(oxen_view, "apply_view_settings", None)
        if not callable(apply):
            return
        apply(
            {
                "graph_expanded": settings.value(
                    SettingKeys.oxen_graph_expanded,
                    defaults.OXEN_GRAPH_EXPANDED,
                    type=bool,
                ),
                "branches_expanded": settings.value(
                    SettingKeys.oxen_branches_expanded,
                    defaults.OXEN_BRANCHES_EXPANDED,
                    type=bool,
                ),
                "history_column_widths": settings.value(
                    SettingKeys.oxen_history_column_widths,
                    defaults.OXEN_HISTORY_COLUMN_WIDTHS_UNSET,
                    type=str,
                ),
            }
        )

    def wire_display_settings_bindings(self, app_state: AppState) -> None:
        if self._display_settings_wired:
            return

        app_state.sam.modelChanged.connect(
            lambda model_id: self.save_setting(SettingKeys.sam_model, model_id)
        )
        app_state.sam.variantChanged.connect(
            lambda variant_id: self.save_setting(
                SettingKeys.sam_model_variant, variant_id
            )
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
        app_state.viewport.bboxBorderWidthChanged.connect(
            lambda width: self.save_setting(SettingKeys.bbox_border_width, float(width))
        )
        app_state.viewport.showMaskBordersChanged.connect(
            lambda checked: self.save_setting(
                SettingKeys.show_mask_borders, bool(checked)
            )
        )
        app_state.viewport.maskBorderWidthChanged.connect(
            lambda width: self.save_setting(SettingKeys.mask_border_width, float(width))
        )
        app_state.viewport.colorPaletteChanged.connect(
            lambda value: (
                self.set_color_palette(value)
                if value != self.get_color_palette()
                else None
            )
        )
        app_state.tool.brushSizeChanged.connect(
            lambda size: self.save_setting(SettingKeys.brush_size, int(size))
        )
        app_state.tool.eraserSizeChanged.connect(
            lambda size: self.save_setting(SettingKeys.eraser_size, int(size))
        )

        self._display_settings_wired = True

    def _apply_default_dock_layout(self, window: QMainWindow) -> None:
        media_dock = window.findChild(QDockWidget, "mediaDockWidget")
        classes_dock = window.findChild(QDockWidget, "classesDockWidget")
        annotations_dock = window.findChild(QDockWidget, "annotationsDockController")
        sam_dock = window.findChild(QDockWidget, "samDockController")
        if sam_dock is None:
            sam_dock = window.findChild(QDockWidget, "sAMDockWidget")

        if media_dock is not None:
            window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, media_dock)
            media_dock.setVisible(defaults.DOCK_VISIBLE)
        if classes_dock is not None:
            window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, classes_dock)
            classes_dock.setVisible(defaults.DOCK_VISIBLE)
        if media_dock is not None and classes_dock is not None:
            window.splitDockWidget(media_dock, classes_dock, Qt.Orientation.Vertical)

        if annotations_dock is not None:
            window.addDockWidget(
                Qt.DockWidgetArea.RightDockWidgetArea, annotations_dock
            )
            annotations_dock.setVisible(defaults.DOCK_VISIBLE)
        if sam_dock is not None:
            window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, sam_dock)
            sam_dock.setVisible(defaults.DOCK_VISIBLE)
        if annotations_dock is not None and sam_dock is not None:
            window.splitDockWidget(annotations_dock, sam_dock, Qt.Orientation.Vertical)

    def _restore_or_apply_default_dock_layout(
        self, window: QMainWindow, settings: QSettings
    ) -> None:
        stored_schema = settings.value(
            SettingKeys.window_state_schema,
            defaults.WINDOW_STATE_SCHEMA_UNSET,
            type=str,
        )
        if stored_schema != WINDOW_STATE_SCHEMA:
            self._apply_default_dock_layout(window)
            return

        state_value = settings.value(SettingKeys.window_state, defaults.WINDOW_STATE)
        restored = False

        if isinstance(state_value, QByteArray):
            restored = not state_value.isEmpty() and window.restoreState(state_value, 1)
        elif isinstance(state_value, (bytes, bytearray)):
            restored = window.restoreState(QByteArray(state_value), 1)
        elif isinstance(state_value, str) and state_value:
            restored = window.restoreState(
                QByteArray.fromBase64(state_value.encode("ascii")), 1
            )

        if not restored:
            self._apply_default_dock_layout(window)

    def _restore_explicit_dock_visibility(
        self, window: QMainWindow, settings: QSettings
    ) -> None:
        for dock_name, action_name, key in _DOCK_ACTION_KEYS:
            if not settings.contains(key):
                continue

            visible = settings.value(key, defaults.DOCK_VISIBLE, type=bool)
            dock = window.findChild(QDockWidget, dock_name)
            action = window.findChild(QAction, action_name)

            if dock is not None:
                dock.setVisible(bool(visible))
            if action is not None:
                action.setChecked(bool(visible))

    def restore_application_settings(
        self, window: QMainWindow, app_state: AppState
    ) -> None:
        settings = QSettings()
        app_state.viewport.color_palette = self.get_color_palette()

        width = cast(
            int, settings.value(SettingKeys.window_width, window.width(), type=int)
        )
        height = cast(
            int, settings.value(SettingKeys.window_height, window.height(), type=int)
        )
        if width > 0 and height > 0:
            window.resize(width, height)

        self._restore_or_apply_default_dock_layout(window, settings)
        self._restore_explicit_dock_visibility(window, settings)

        show_names_cb = window.findChild(QCheckBox, "showClassNamesCheckBox")
        if show_names_cb is not None:
            saved_value = cast(
                bool,
                settings.value(
                    SettingKeys.show_class_names,
                    defaults.SHOW_CLASS_NAMES,
                    type=bool,
                ),
            )
            show_names_cb.setChecked(saved_value)
            app_state.viewport.show_class_names = saved_value

        show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
        if show_ids_cb is not None:
            saved_value = cast(
                bool,
                settings.value(
                    SettingKeys.show_annotation_ids,
                    defaults.SHOW_ANNOTATION_IDS,
                    type=bool,
                ),
            )
            show_ids_cb.setChecked(saved_value)
            app_state.viewport.show_annotation_ids = saved_value

        opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
        if opacity_slider is not None:
            opacity_value = cast(
                int,
                settings.value(
                    SettingKeys.marker_opacity,
                    defaults.MARKER_OPACITY,
                    type=int,
                ),
            )
            opacity_value = max(
                opacity_slider.minimum(), min(opacity_slider.maximum(), opacity_value)
            )
            opacity_slider.setValue(opacity_value)
            app_state.viewport.marker_opacity = opacity_value

        try:
            border_width = float(
                cast(
                    Any,
                    settings.value(
                        SettingKeys.bbox_border_width, defaults.BBOX_BORDER_WIDTH
                    ),
                )
            )
        except (TypeError, ValueError):
            border_width = defaults.BBOX_BORDER_WIDTH
        if not isfinite(border_width):
            border_width = defaults.BBOX_BORDER_WIDTH
        app_state.viewport.bbox_border_width = border_width
        app_state.viewport.show_mask_borders = cast(
            bool,
            settings.value(
                SettingKeys.show_mask_borders,
                defaults.SHOW_MASK_BORDERS,
                type=bool,
            ),
        )
        try:
            mask_border_width = float(
                cast(
                    Any,
                    settings.value(
                        SettingKeys.mask_border_width, defaults.MASK_BORDER_WIDTH
                    ),
                )
            )
        except (TypeError, ValueError):
            mask_border_width = defaults.MASK_BORDER_WIDTH
        if not isfinite(mask_border_width):
            mask_border_width = defaults.MASK_BORDER_WIDTH
        app_state.viewport.mask_border_width = mask_border_width

        eraser_size = cast(
            int,
            settings.value(
                SettingKeys.eraser_size,
                defaults.ERASER_SIZE,
                type=int,
            ),
        )
        app_state.tool.eraser_size_px = max(
            TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(eraser_size))
        )

        brush_size = cast(
            int,
            settings.value(
                SettingKeys.brush_size,
                defaults.BRUSH_SIZE,
                type=int,
            ),
        )
        app_state.tool.brush_size_px = max(
            TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(brush_size))
        )

        app_state.sam.sam_model_id = self.get_sam_model_id()
        app_state.sam.sam_variant_id = self.get_sam_model_variant_id()

        sam_input_mode = cast(
            str,
            settings.value(
                SettingKeys.sam_input_mode,
                defaults.SAM_INPUT_MODE,
                type=str,
            ),
        )
        app_state.sam.sam_input_mode = (
            "box" if sam_input_mode == "box" else defaults.SAM_INPUT_MODE
        )

        sam_point_label = cast(
            str,
            settings.value(
                SettingKeys.sam_point_label,
                defaults.SAM_POINT_LABEL,
                type=str,
            ),
        )
        app_state.sam.sam_point_label = (
            "neg" if sam_point_label == "neg" else defaults.SAM_POINT_LABEL
        )

        sam_prompt = cast(
            str,
            settings.value(
                SettingKeys.sam_prompt,
                defaults.SAM_PROMPT,
                type=str,
            ),
        )
        app_state.sam.sam_prompt = sam_prompt or defaults.SAM_PROMPT

        self._restore_oxen_view_settings(window, settings)
