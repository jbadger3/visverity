from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, ClassVar

from PySide6.QtGui import QAction, QActionGroup

if TYPE_CHECKING:
    from visverity.state.app_state import AppState
    from visverity.state.tool_state import ToolState


class ToolbarController:
    """Controller scaffold for toolbar selection interactions."""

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

    def __init__(self, tool_state: ToolState) -> None:
        self._tool_state = tool_state
        self._selected_tool: str | None = None

    @property
    def selected_tool(self) -> str | None:
        return self._selected_tool

    def select_tool(self, tool_name: str) -> None:
        if tool_name == self._selected_tool:
            return
        self._selected_tool = tool_name

    def apply_eraser_size(
        self,
        *,
        eraser_action: QAction,
        eraser_size_label: Any,
        size: int,
    ) -> None:
        clamped = max(self.TOOL_SIZE_MIN, min(self.TOOL_SIZE_MAX, int(size)))
        self._tool_state.eraser_size_px = clamped
        eraser_size_label.setText(f"Diameter: {clamped}px")
        eraser_action.setToolTip(f"Eraser (E) - Diameter: {clamped}px")
        eraser_action.setStatusTip(f"Eraser (E) - Diameter: {clamped}px")

    def apply_brush_size(
        self,
        *,
        brush_action: QAction,
        brush_size_label: Any,
        size: int,
    ) -> None:
        clamped = max(self.TOOL_SIZE_MIN, min(self.TOOL_SIZE_MAX, int(size)))
        self._tool_state.brush_size_px = clamped
        brush_size_label.setText(f"Diameter: {clamped}px")
        brush_action.setToolTip(f"Brush (B) - Diameter: {clamped}px")
        brush_action.setStatusTip(f"Brush (B) - Diameter: {clamped}px")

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
        return True

    def apply_sam_input_mode(
        self,
        *,
        app_state: AppState,
        mode_name: str,
    ) -> None:
        selected_mode = "box" if mode_name == "box" else "point"
        app_state.sam.sam_input_mode = selected_mode

    def apply_sam_point_label(
        self,
        *,
        app_state: AppState,
        label_name: str,
    ) -> None:
        selected_label = "neg" if label_name == "neg" else "pos"
        app_state.sam.sam_point_label = selected_label

    def apply_sam_prompt(
        self,
        *,
        app_state: AppState,
        prompt_text: str,
    ) -> None:
        app_state.sam.sam_prompt = prompt_text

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
        self._tool_state.current_tool_mode = mode_name

    def initialize_default_mode(
        self,
        *,
        selected_action_name: str | None,
    ) -> None:
        selected_mode = "pan_zoom"
        if selected_action_name is not None:
            selected_mode = self.mode_for_action_name(selected_action_name)
        self.select_tool(selected_mode)
        self._tool_state.current_tool_mode = selected_mode

    @classmethod
    def mode_for_action_name(cls, action_name: str) -> str:
        return dict(cls.mode_actions).get(action_name, "pan_zoom")
