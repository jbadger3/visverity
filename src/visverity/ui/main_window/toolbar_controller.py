from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, ClassVar

from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QLabel,
    QMenu,
    QSlider,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)
from PySide6.QtCore import QSignalBlocker, Qt, Slot

if TYPE_CHECKING:
    from visverity.state.tool_state import ToolState


class ToolbarController(QToolBar):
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

    def __init__(
        self,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._tool_state: ToolState | None = None
        self._selected_tool: str | None = None
        self._size_controls: dict[str, tuple[QSlider, QLabel, QAction]] = {}

    def bind_and_wire(self, tool_state: ToolState) -> None:
        self._tool_state = tool_state
        self._wire()

    def _require_tool_state(self) -> ToolState:
        tool_state = self._tool_state
        if tool_state is None:
            raise RuntimeError("ToolbarController tool state is not bound")
        return tool_state

    def _wire(self):
        """"""
        self._wire_eraser_size_selector()
        self._wire_brush_size_selector()
        tool_state = self._require_tool_state()
        tool_state.brushSizeChanged.connect(self._sync_brush_size)
        tool_state.eraserSizeChanged.connect(self._sync_eraser_size)
        # Refresh theme selectors after all button popup modes are configured.
        for action in self.actions():
            button = self.widgetForAction(action)
            if isinstance(button, QToolButton):
                button.style().unpolish(button)
                button.style().polish(button)
                button.updateGeometry()

    @Slot(int)
    def _sync_brush_size(self, size: int) -> None:
        self._sync_size_controls("brush", size)

    @Slot(int)
    def _sync_eraser_size(self, size: int) -> None:
        self._sync_size_controls("eraser", size)

    def _sync_size_controls(self, tool: str, size: int) -> None:
        controls = self._size_controls.get(tool)
        if controls is None:
            return
        slider, label, action = controls
        with QSignalBlocker(slider):
            slider.setValue(size)
        label.setText(f"Diameter: {size}px")
        shortcut = "B" if tool == "brush" else "E"
        tip = f"{tool.title()} ({shortcut}) - Diameter: {size}px"
        action.setToolTip(tip)
        action.setStatusTip(tip)

    def _action_by_name(self, action_name: str) -> QAction | None:
        for action in self.actions():
            if action.objectName() == action_name:
                return action
        return None

    def _wire_brush_size_selector(self):
        """"""
        tool_state = self._require_tool_state()
        brush_action = self._action_by_name("actionModeBrush")
        if brush_action is None:
            return
        current_size = max(
            ToolbarController.TOOL_SIZE_MIN,
            min(ToolbarController.TOOL_SIZE_MAX, int(tool_state.brush_size_px)),
        )
        tool_state.brush_size_px = current_size

        menu = QMenu(self)
        menu.setTitle("Brush Size")

        row = QWidget(menu)
        row_layout = QVBoxLayout(row)
        row_layout.setContentsMargins(8, 6, 8, 6)
        row_layout.setSpacing(8)
        label = QLabel("Brush Size", row)
        brush_size_label = QLabel(row)
        slider = QSlider(Qt.Orientation.Horizontal, row)
        slider.setRange(
            ToolbarController.TOOL_SIZE_MIN, ToolbarController.TOOL_SIZE_MAX
        )
        slider.setSingleStep(1)
        slider.setPageStep(8)
        slider.setValue(current_size)
        row_layout.addWidget(label)
        row_layout.addWidget(brush_size_label)
        row_layout.addWidget(slider)
        self._size_controls["brush"] = (slider, brush_size_label, brush_action)

        row_action = QWidgetAction(menu)
        row_action.setDefaultWidget(row)
        menu.addAction(row_action)

        slider.valueChanged.connect(
            lambda size: self.apply_brush_size(
                brush_action=brush_action,
                brush_size_label=brush_size_label,
                size=size,
            )
        )
        self.apply_brush_size(
            brush_action=brush_action,
            brush_size_label=brush_size_label,
            size=current_size,
        )

        button = self.widgetForAction(brush_action)
        if isinstance(button, QToolButton):
            button.setMenu(menu)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

    def _wire_eraser_size_selector(self):
        """"""
        tool_state = self._require_tool_state()
        eraser_action = self._action_by_name("actionModeEraser")
        if eraser_action is None:
            return
        current_size = max(
            ToolbarController.TOOL_SIZE_MIN,
            min(ToolbarController.TOOL_SIZE_MAX, int(tool_state.eraser_size_px)),
        )
        tool_state.eraser_size_px = current_size

        menu = QMenu(self)
        menu.setTitle("Eraser Size")

        row = QWidget(menu)
        row_layout = QVBoxLayout(row)
        row_layout.setContentsMargins(8, 6, 8, 6)
        row_layout.setSpacing(8)
        label = QLabel("Eraser Size", row)
        eraser_size_label = QLabel(row)
        slider = QSlider(Qt.Orientation.Horizontal, row)
        slider.setRange(
            ToolbarController.TOOL_SIZE_MIN, ToolbarController.TOOL_SIZE_MAX
        )
        slider.setSingleStep(1)
        slider.setPageStep(8)
        slider.setValue(current_size)
        row_layout.addWidget(label)
        row_layout.addWidget(eraser_size_label)
        row_layout.addWidget(slider)
        self._size_controls["eraser"] = (slider, eraser_size_label, eraser_action)

        row_action = QWidgetAction(menu)
        row_action.setDefaultWidget(row)
        menu.addAction(row_action)

        slider.valueChanged.connect(
            lambda size: self.apply_eraser_size(
                eraser_action=eraser_action,
                eraser_size_label=eraser_size_label,
                size=size,
            )
        )
        self.apply_eraser_size(
            eraser_action=eraser_action,
            eraser_size_label=eraser_size_label,
            size=current_size,
        )

        button = self.widgetForAction(eraser_action)
        if isinstance(button, QToolButton):
            button.setMenu(menu)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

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
        tool_state = self._require_tool_state()
        clamped = max(self.TOOL_SIZE_MIN, min(self.TOOL_SIZE_MAX, int(size)))
        tool_state.eraser_size_px = clamped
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
        tool_state = self._require_tool_state()
        clamped = max(self.TOOL_SIZE_MIN, min(self.TOOL_SIZE_MAX, int(size)))
        tool_state.brush_size_px = clamped
        brush_size_label.setText(f"Diameter: {clamped}px")
        brush_action.setToolTip(f"Brush (B) - Diameter: {clamped}px")
        brush_action.setStatusTip(f"Brush (B) - Diameter: {clamped}px")

    def on_mode_change_triggered(
        self,
        *,
        action_group: QActionGroup,
        action: QAction,
        mode_name: str,
        checked: bool,
        can_activate_mode: Callable[[str], bool] | None = None,
    ) -> None:
        if not checked:
            return

        previous_action = action_group.checkedAction()
        if can_activate_mode is not None:
            can_activate = can_activate_mode(mode_name)
            if not can_activate:
                action.blockSignals(True)
                action.setChecked(False)
                action.blockSignals(False)
                if previous_action is not None and previous_action is not action:
                    previous_action.blockSignals(True)
                    previous_action.setChecked(True)
                    previous_action.blockSignals(False)
                return

        self.select_tool(mode_name)
        self._require_tool_state().current_tool_mode = mode_name

    def initialize_default_mode(
        self,
        *,
        selected_action_name: str | None,
    ) -> None:
        selected_mode = "pan_zoom"
        if selected_action_name is not None:
            selected_mode = self.mode_for_action_name(selected_action_name)
        self.select_tool(selected_mode)
        self._require_tool_state().current_tool_mode = selected_mode

    @classmethod
    def mode_for_action_name(cls, action_name: str) -> str:
        return dict(cls.mode_actions).get(action_name, "pan_zoom")
