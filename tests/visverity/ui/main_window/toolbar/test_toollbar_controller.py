from __future__ import annotations

from types import SimpleNamespace

from visverity.ui.main_window.toolbar.toollbar_controller import ToolbarController
from visverity.app_state import AppState


def test_selected_tool_is_none_by_default() -> None:
    controller = ToolbarController()

    assert controller.selected_tool is None


def test_select_tool_updates_selected_tool() -> None:
    controller = ToolbarController()

    controller.select_tool("brush")

    assert controller.selected_tool == "brush"


def test_select_tool_emits_tool_mode_changed_signal() -> None:
    controller = ToolbarController()
    emitted: list[str] = []
    controller.toolModeChanged.connect(emitted.append)

    controller.select_tool("brush")

    assert emitted == ["brush"]


def test_select_tool_does_not_emit_when_tool_unchanged() -> None:
    controller = ToolbarController()
    emitted: list[str] = []
    controller.toolModeChanged.connect(emitted.append)

    controller.select_tool("brush")
    controller.select_tool("brush")

    assert emitted == ["brush"]


def test_mode_metadata_is_controller_owned() -> None:
    controller = ToolbarController()

    assert controller.mode_shortcuts["actionModeBrush"] == "B"
    assert ("actionModeSAM", "sam") in controller.mode_actions


def test_tool_size_limits_are_controller_owned() -> None:
    assert ToolbarController.TOOL_SIZE_MIN == 1
    assert ToolbarController.TOOL_SIZE_MAX == 120


def test_apply_eraser_size_updates_state_and_ui() -> None:
    controller = ToolbarController()
    app_state = AppState()
    emitted: list[int] = []
    controller.eraserSizeChanged.connect(emitted.append)

    class _FakeAnnotationView:
        def __init__(self) -> None:
            self.eraser_size: int | None = None

        def set_eraser_size(self, value: int) -> None:
            self.eraser_size = value

    class _FakeWindow:
        def __init__(self, annotation_view: _FakeAnnotationView) -> None:
            self.annotation_view = annotation_view

        def findChild(self, _child_type, object_name: str):
            if object_name == "annotationView":
                return self.annotation_view
            return None

    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view)
    eraser_action = SimpleNamespace()
    eraser_action.setToolTip = lambda value: setattr(eraser_action, "tooltip", value)
    eraser_action.setStatusTip = lambda value: setattr(eraser_action, "status_tip", value)
    value_label = SimpleNamespace()
    value_label.setText = lambda value: setattr(value_label, "text", value)

    controller.apply_eraser_size(
        window=window,
        app_state=app_state,
        eraser_action=eraser_action,
        value_label=value_label,
        size=12,
    )

    assert app_state.tool.eraser_size_px == 12
    assert value_label.text == "Diameter: 12px"
    assert eraser_action.tooltip == "Eraser (E) - Diameter: 12px"
    assert eraser_action.status_tip == "Eraser (E) - Diameter: 12px"
    assert annotation_view.eraser_size == 12
    assert emitted == [12]


def test_apply_brush_size_updates_state_and_ui() -> None:
    controller = ToolbarController()
    app_state = AppState()
    emitted: list[int] = []
    controller.brushSizeChanged.connect(emitted.append)

    class _FakeAnnotationView:
        def __init__(self) -> None:
            self.brush_size: int | None = None

        def set_brush_size(self, value: int) -> None:
            self.brush_size = value

    class _FakeWindow:
        def __init__(self, annotation_view: _FakeAnnotationView) -> None:
            self.annotation_view = annotation_view

        def findChild(self, _child_type, object_name: str):
            if object_name == "annotationView":
                return self.annotation_view
            return None

    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view)
    brush_action = SimpleNamespace()
    brush_action.setToolTip = lambda value: setattr(brush_action, "tooltip", value)
    brush_action.setStatusTip = lambda value: setattr(brush_action, "status_tip", value)
    value_label = SimpleNamespace()
    value_label.setText = lambda value: setattr(value_label, "text", value)

    controller.apply_brush_size(
        window=window,
        app_state=app_state,
        brush_action=brush_action,
        value_label=value_label,
        size=10,
    )

    assert app_state.tool.brush_size_px == 10
    assert value_label.text == "Diameter: 10px"
    assert brush_action.tooltip == "Brush (B) - Diameter: 10px"
    assert brush_action.status_tip == "Brush (B) - Diameter: 10px"
    assert annotation_view.brush_size == 10
    assert emitted == [10]


def test_apply_sam_model_updates_state_and_emits_when_accepted() -> None:
    controller = ToolbarController()
    app_state = AppState()
    app_state.sam.sam_model = "SAM 2"
    emitted: list[str] = []
    controller.samModelChanged.connect(emitted.append)

    accepted = controller.apply_sam_model(
        app_state=app_state,
        model_name="SAM 3",
        sam_model_options=("SAM 2", "SAM 3"),
        apply_sam_model=lambda _model_name: True,
    )

    assert accepted is True
    assert app_state.sam.sam_model == "SAM 3"
    assert emitted == ["SAM 3"]


def test_apply_sam_model_rejects_and_preserves_existing_state() -> None:
    controller = ToolbarController()
    app_state = AppState()
    app_state.sam.sam_model = "SAM 2"
    emitted: list[str] = []
    controller.samModelChanged.connect(emitted.append)

    accepted = controller.apply_sam_model(
        app_state=app_state,
        model_name="SAM 3",
        sam_model_options=("SAM 2", "SAM 3"),
        apply_sam_model=lambda _model_name: False,
    )

    assert accepted is False
    assert app_state.sam.sam_model == "SAM 2"
    assert emitted == []


def test_apply_sam_input_mode_updates_state_view_and_emits() -> None:
    controller = ToolbarController()
    app_state = AppState()
    emitted: list[str] = []
    controller.samInputModeChanged.connect(emitted.append)

    class _FakeAnnotationView:
        def __init__(self) -> None:
            self.sam_input_mode: str | None = None

        def set_sam_input_mode(self, value: str) -> None:
            self.sam_input_mode = value

    class _FakeWindow:
        def __init__(self, annotation_view: _FakeAnnotationView) -> None:
            self.annotation_view = annotation_view

        def findChild(self, _child_type, object_name: str):
            if object_name == "annotationView":
                return self.annotation_view
            return None

    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view)

    controller.apply_sam_input_mode(
        window=window,
        app_state=app_state,
        mode_name="box",
    )

    assert app_state.sam.sam_input_mode == "box"
    assert annotation_view.sam_input_mode == "box"
    assert emitted == ["box"]


def test_apply_sam_point_label_updates_state_view_and_emits() -> None:
    controller = ToolbarController()
    app_state = AppState()
    emitted: list[str] = []
    controller.samPointLabelChanged.connect(emitted.append)

    class _FakeAnnotationView:
        def __init__(self) -> None:
            self.sam_point_label: str | None = None

        def set_sam_point_label(self, value: str) -> None:
            self.sam_point_label = value

    class _FakeWindow:
        def __init__(self, annotation_view: _FakeAnnotationView) -> None:
            self.annotation_view = annotation_view

        def findChild(self, _child_type, object_name: str):
            if object_name == "annotationView":
                return self.annotation_view
            return None

    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view)

    controller.apply_sam_point_label(
        window=window,
        app_state=app_state,
        label_name="neg",
    )

    assert app_state.sam.sam_point_label == "neg"
    assert annotation_view.sam_point_label == "neg"
    assert emitted == ["neg"]


def test_apply_sam_prompt_updates_state_and_emits() -> None:
    controller = ToolbarController()
    app_state = AppState()
    emitted: list[str] = []
    controller.samPromptChanged.connect(emitted.append)

    controller.apply_sam_prompt(
        app_state=app_state,
        prompt_text="foreground tree",
    )

    assert app_state.sam.sam_prompt == "foreground tree"
    assert emitted == ["foreground tree"]
