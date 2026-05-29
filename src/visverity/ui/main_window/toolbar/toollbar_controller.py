from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, ClassVar

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction, QActionGroup

from visverity.ui.main_window.annotation_view.annotation_view import AnnotationView

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow

    from visverity.app_state import AppState
    from visverity.services.annotation_sync import AnnotationSyncService


class ToolbarController(QObject):
    """Controller scaffold for toolbar selection interactions."""

    toolModeChanged = Signal(str)
    brushSizeChanged = Signal(int)
    eraserSizeChanged = Signal(int)
    samModelChanged = Signal(str)
    samInputModeChanged = Signal(str)
    samPointLabelChanged = Signal(str)
    samPromptChanged = Signal(str)
    TOOL_SIZE_MIN: ClassVar[int] = 1
    TOOL_SIZE_MAX: ClassVar[int] = 120
    mode_shortcuts: ClassVar[dict[str, str]] = {
        "actionModeSelect": "V",
        "actionModePan": "H",
        "actionModeBBox": "R",
        "actionModePolygon": "P",
        "actionModePoint": "K",
        "actionModeBrush": "B",
        "actionModeEraser": "E",
        "actionModeSAM": "S",
    }
    mode_actions: ClassVar[tuple[tuple[str, str], ...]] = (
        ("actionModePan", "pan_zoom"),
        ("actionModeSelect", "select"),
        ("actionModeBBox", "bbox"),
        ("actionModePoint", "point"),
        ("actionModePolygon", "polygon"),
        ("actionModeBrush", "brush"),
        ("actionModeEraser", "eraser"),
        ("actionModeSAM", "sam"),
    )

    def __init__(self) -> None:
        super().__init__()
        self._selected_tool: str | None = None

    @property
    def selected_tool(self) -> str | None:
        return self._selected_tool

    def select_tool(self, tool_name: str) -> None:
        if tool_name == self._selected_tool:
            return
        self._selected_tool = tool_name
        self.toolModeChanged.emit(tool_name)

    def apply_tool_mode(
        self,
        *,
        window: QMainWindow,
        app_state: AppState,
        annotation_sync: AnnotationSyncService,
        mode_name: str,
    ) -> None:
        app_state.tool.current_tool_mode = mode_name
        annotation_view = window.findChild(AnnotationView, "annotationView")
        if annotation_view is not None:
            annotation_view.set_tool_mode(mode_name)
        annotation_sync.on_tool_mode_changed(mode_name)

    def apply_eraser_size(
        self,
        *,
        window: QMainWindow,
        app_state: AppState,
        eraser_action: QAction,
        value_label: Any,
        size: int,
    ) -> None:
        clamped = max(self.TOOL_SIZE_MIN, min(self.TOOL_SIZE_MAX, int(size)))
        app_state.tool.eraser_size_px = clamped
        value_label.setText(f"Diameter: {clamped}px")
        eraser_action.setToolTip(f"Eraser (E) - Diameter: {clamped}px")
        eraser_action.setStatusTip(f"Eraser (E) - Diameter: {clamped}px")

        annotation_view = window.findChild(AnnotationView, "annotationView")
        if annotation_view is not None:
            annotation_view.set_eraser_size(clamped)

        self.eraserSizeChanged.emit(clamped)

    def apply_brush_size(
        self,
        *,
        window: QMainWindow,
        app_state: AppState,
        brush_action: QAction,
        value_label: Any,
        size: int,
    ) -> None:
        clamped = max(self.TOOL_SIZE_MIN, min(self.TOOL_SIZE_MAX, int(size)))
        app_state.tool.brush_size_px = clamped
        value_label.setText(f"Diameter: {clamped}px")
        brush_action.setToolTip(f"Brush (B) - Diameter: {clamped}px")
        brush_action.setStatusTip(f"Brush (B) - Diameter: {clamped}px")

        annotation_view = window.findChild(AnnotationView, "annotationView")
        if annotation_view is not None:
            annotation_view.set_brush_size(clamped)

        self.brushSizeChanged.emit(clamped)

    def apply_sam_model(
        self,
        *,
        app_state: AppState,
        model_name: str,
        sam_model_options: tuple[str, ...],
        apply_sam_model: Callable[[str], bool],
    ) -> bool:
        selected_model = model_name.strip() or sam_model_options[0]
        previous_model = app_state.sam.sam_model
        if selected_model == previous_model:
            return True

        if not apply_sam_model(selected_model):
            return False

        app_state.sam.sam_model = selected_model
        self.samModelChanged.emit(selected_model)
        return True

    def apply_sam_input_mode(
        self,
        *,
        window: QMainWindow,
        app_state: AppState,
        mode_name: str,
    ) -> None:
        selected_mode = "box" if mode_name == "box" else "point"
        app_state.sam.sam_input_mode = selected_mode

        annotation_view = window.findChild(AnnotationView, "annotationView")
        if annotation_view is not None:
            annotation_view.set_sam_input_mode(selected_mode)

        self.samInputModeChanged.emit(selected_mode)

    def apply_sam_point_label(
        self,
        *,
        window: QMainWindow,
        app_state: AppState,
        label_name: str,
    ) -> None:
        selected_label = "neg" if label_name == "neg" else "pos"
        app_state.sam.sam_point_label = selected_label

        annotation_view = window.findChild(AnnotationView, "annotationView")
        if annotation_view is not None:
            annotation_view.set_sam_point_label(selected_label)

        self.samPointLabelChanged.emit(selected_label)

    def apply_sam_prompt(
        self,
        *,
        app_state: AppState,
        prompt_text: str,
    ) -> None:
        app_state.sam.sam_prompt = prompt_text
        self.samPromptChanged.emit(prompt_text)

    def on_mode_change_triggered(
        self,
        *,
        action_group: QActionGroup,
        action: QAction,
        mode_name: str,
        checked: bool,
        on_sam_mode_selected: Callable[[], bool] | None = None,
    ) -> None:
        if not checked:
            return

        previous_action = action_group.checkedAction()
        if mode_name == "sam" and on_sam_mode_selected is not None and not on_sam_mode_selected():
            action.blockSignals(True)
            action.setChecked(False)
            action.blockSignals(False)
            if previous_action is not None and previous_action is not action:
                previous_action.blockSignals(True)
                previous_action.setChecked(True)
                previous_action.blockSignals(False)
            return

        self.select_tool(mode_name)

    def initialize_default_mode(
        self,
        *,
        window: QMainWindow,
        app_state: AppState,
    ) -> None:
        selected_action: QAction | None = None
        for action_name, _mode_name in self.mode_actions:
            action = window.findChild(QAction, action_name)
            if action is not None and action.isChecked():
                selected_action = action
                break

        if selected_action is None:
            default_action = window.findChild(QAction, "actionModePan")
            if default_action is not None:
                default_action.setChecked(True)
                selected_action = default_action

        app_state.tool.current_tool_mode = "pan_zoom"
        if selected_action is not None:
            self.select_tool(self.mode_for_action_name(selected_action.objectName()))

    @classmethod
    def mode_for_action_name(cls, action_name: str) -> str:
        return dict(cls.mode_actions).get(action_name, "pan_zoom")
