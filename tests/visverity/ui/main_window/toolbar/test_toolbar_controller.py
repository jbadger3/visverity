from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from visverity.ui.main_window.toolbar_controller import ToolbarController
from visverity.state.app_state import app_state


def _new_controller() -> ToolbarController:
    app = QApplication.instance()
    if app is None:
        QApplication([])
    controller = ToolbarController()
    controller.bind_and_wire(app_state.tool)
    return controller


def test_selected_tool_is_none_by_default() -> None:
    controller = _new_controller()

    assert controller.selected_tool is None


def test_select_tool_updates_selected_tool() -> None:
    controller = _new_controller()

    controller.select_tool("brush")

    assert controller.selected_tool == "brush"


def test_select_tool_sets_selected_tool() -> None:
    controller = _new_controller()

    controller.select_tool("brush")

    assert controller.selected_tool == "brush"


def test_select_tool_is_stable_when_tool_unchanged() -> None:
    controller = _new_controller()

    controller.select_tool("brush")
    controller.select_tool("brush")

    assert controller.selected_tool == "brush"


def test_mode_metadata_is_controller_owned() -> None:
    controller = _new_controller()

    assert controller.mode_shortcuts["actionModeBrush"] == "B"
    assert ("actionModeSAM", "sam") in controller.mode_actions


def test_tool_size_limits_are_controller_owned() -> None:
    assert ToolbarController.TOOL_SIZE_MIN == 1
    assert ToolbarController.TOOL_SIZE_MAX == 120


def test_apply_eraser_size_updates_state_and_ui() -> None:
    controller = _new_controller()
    state_emitted: list[int] = []
    app_state.tool.eraserSizeChanged.connect(state_emitted.append)
    eraser_action = SimpleNamespace()
    eraser_action.setToolTip = lambda value: setattr(eraser_action, "tooltip", value)
    eraser_action.setStatusTip = lambda value: setattr(eraser_action, "status_tip", value)
    eraser_size_label = SimpleNamespace()
    eraser_size_label.setText = lambda value: setattr(eraser_size_label, "text", value)

    controller.apply_eraser_size(
        eraser_action=eraser_action,
        eraser_size_label=eraser_size_label,
        size=12,
    )

    assert app_state.tool.eraser_size_px == 12
    assert eraser_size_label.text == "Diameter: 12px"
    assert eraser_action.tooltip == "Eraser (E) - Diameter: 12px"
    assert eraser_action.status_tip == "Eraser (E) - Diameter: 12px"
    assert state_emitted == [12]


def test_apply_brush_size_updates_state_and_ui() -> None:
    controller = _new_controller()
    state_emitted: list[int] = []
    app_state.tool.brushSizeChanged.connect(state_emitted.append)
    brush_action = SimpleNamespace()
    brush_action.setToolTip = lambda value: setattr(brush_action, "tooltip", value)
    brush_action.setStatusTip = lambda value: setattr(brush_action, "status_tip", value)
    brush_size_label = SimpleNamespace()
    brush_size_label.setText = lambda value: setattr(brush_size_label, "text", value)

    controller.apply_brush_size(
        brush_action=brush_action,
        brush_size_label=brush_size_label,
        size=10,
    )

    assert app_state.tool.brush_size_px == 10
    assert brush_size_label.text == "Diameter: 10px"
    assert brush_action.tooltip == "Brush (B) - Diameter: 10px"
    assert brush_action.status_tip == "Brush (B) - Diameter: 10px"
    assert state_emitted == [10]


def test_initialize_default_mode_selects_given_action_name() -> None:
    controller = _new_controller()

    controller.initialize_default_mode(
        selected_action_name="actionModeBrush",
    )

    assert app_state.tool.current_tool_mode == "brush"
    assert controller.selected_tool == "brush"


def test_initialize_default_mode_keeps_pan_zoom_without_selected_action() -> None:
    controller = _new_controller()

    controller.initialize_default_mode(
        selected_action_name=None,
    )

    assert app_state.tool.current_tool_mode == "pan_zoom"
    assert controller.selected_tool == "pan_zoom"
