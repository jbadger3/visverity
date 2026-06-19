from __future__ import annotations

from types import SimpleNamespace

from visverity.ui.main_window.toolbar.toolbar_controller import ToolbarController
from visverity.app_state import AppState


def test_selected_tool_is_none_by_default() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)

    assert controller.selected_tool is None


def test_select_tool_updates_selected_tool() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)

    controller.select_tool("brush")

    assert controller.selected_tool == "brush"


def test_select_tool_sets_selected_tool() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)

    controller.select_tool("brush")

    assert controller.selected_tool == "brush"


def test_select_tool_is_stable_when_tool_unchanged() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)

    controller.select_tool("brush")
    controller.select_tool("brush")

    assert controller.selected_tool == "brush"


def test_mode_metadata_is_controller_owned() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)

    assert controller.mode_shortcuts["actionModeBrush"] == "B"
    assert ("actionModeSAM", "sam") in controller.mode_actions


def test_tool_size_limits_are_controller_owned() -> None:
    assert ToolbarController.TOOL_SIZE_MIN == 1
    assert ToolbarController.TOOL_SIZE_MAX == 120


def test_apply_eraser_size_updates_state_and_ui() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)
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
    app_state = AppState()
    controller = ToolbarController(app_state.tool)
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


def test_apply_sam_model_updates_state_and_emits_when_accepted() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)
    app_state.sam.sam_model = "SAM 2"
    state_emitted: list[str] = []
    app_state.sam.modelChanged.connect(state_emitted.append)

    accepted = controller.apply_sam_model(
        app_state=app_state,
        model_name="SAM 3",
        sam_model_options=("SAM 2", "SAM 3"),
        apply_sam_model=lambda _model_name: True,
    )

    assert accepted is True
    assert app_state.sam.sam_model == "SAM 3"
    assert state_emitted == ["SAM 3"]


def test_apply_sam_model_rejects_and_preserves_existing_state() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)
    app_state.sam.sam_model = "SAM 2"
    state_emitted: list[str] = []
    app_state.sam.modelChanged.connect(state_emitted.append)

    accepted = controller.apply_sam_model(
        app_state=app_state,
        model_name="SAM 3",
        sam_model_options=("SAM 2", "SAM 3"),
        apply_sam_model=lambda _model_name: False,
    )

    assert accepted is False
    assert app_state.sam.sam_model == "SAM 2"
    assert state_emitted == []


def test_apply_sam_input_mode_updates_state_view_and_emits() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)
    state_emitted: list[str] = []
    app_state.sam.inputModeChanged.connect(state_emitted.append)

    controller.apply_sam_input_mode(
        app_state=app_state,
        mode_name="box",
    )

    assert app_state.sam.sam_input_mode == "box"
    assert state_emitted == ["box"]


def test_apply_sam_point_label_updates_state_view_and_emits() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)
    state_emitted: list[str] = []
    app_state.sam.pointLabelChanged.connect(state_emitted.append)

    controller.apply_sam_point_label(
        app_state=app_state,
        label_name="neg",
    )

    assert app_state.sam.sam_point_label == "neg"
    assert state_emitted == ["neg"]


def test_apply_sam_prompt_updates_state_and_emits() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)
    state_emitted: list[str] = []
    app_state.sam.promptChanged.connect(state_emitted.append)

    controller.apply_sam_prompt(
        app_state=app_state,
        prompt_text="foreground tree",
    )

    assert app_state.sam.sam_prompt == "foreground tree"
    assert state_emitted == ["foreground tree"]


def test_initialize_default_mode_selects_given_action_name() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)

    controller.initialize_default_mode(
        selected_action_name="actionModeBrush",
    )

    assert app_state.tool.current_tool_mode == "brush"
    assert controller.selected_tool == "brush"


def test_initialize_default_mode_keeps_pan_zoom_without_selected_action() -> None:
    app_state = AppState()
    controller = ToolbarController(app_state.tool)

    controller.initialize_default_mode(
        selected_action_name=None,
    )

    assert app_state.tool.current_tool_mode == "pan_zoom"
    assert controller.selected_tool == "pan_zoom"
