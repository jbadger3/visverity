from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from visverity.state.app_state import AppState
from visverity.ui.main_window.sam_dock_controller import SamDockController


def _new_controller() -> SamDockController:
    app = QApplication.instance()
    if app is None:
        QApplication([])
    return SamDockController()


def test_apply_sam_model_updates_state_and_emits_when_accepted() -> None:
    controller = _new_controller()
    state = AppState()
    state.sam.sam_model = "SAM 2"
    state_emitted: list[str] = []
    state.sam.modelChanged.connect(state_emitted.append)

    accepted = controller.apply_sam_model(
        sam_state=state.sam,
        model_name="SAM 3",
        sam_model_options=("SAM 2", "SAM 3"),
    )

    assert accepted is True
    assert state.sam.sam_model == "SAM 3"
    assert state_emitted == ["SAM 3"]


def test_apply_sam_model_blank_selection_falls_back_to_first_option() -> None:
    controller = _new_controller()
    state = AppState()
    state.sam.sam_model = "SAM 2"
    state_emitted: list[str] = []
    state.sam.modelChanged.connect(state_emitted.append)

    accepted = controller.apply_sam_model(
        sam_state=state.sam,
        model_name="",
        sam_model_options=("SAM 2", "SAM 3"),
    )

    assert accepted is True
    assert state.sam.sam_model == "SAM 2"
    assert state_emitted == []


def test_apply_sam_input_mode_updates_state_and_emits() -> None:
    controller = _new_controller()
    state = AppState()
    state_emitted: list[str] = []
    state.sam.inputModeChanged.connect(state_emitted.append)

    controller.apply_sam_input_mode(
        sam_state=state.sam,
        mode_name="box",
    )

    assert state.sam.sam_input_mode == "box"
    assert state_emitted == ["box"]


def test_apply_sam_point_label_updates_state_and_emits() -> None:
    controller = _new_controller()
    state = AppState()
    state_emitted: list[str] = []
    state.sam.pointLabelChanged.connect(state_emitted.append)

    controller.apply_sam_point_label(
        sam_state=state.sam,
        label_name="neg",
    )

    assert state.sam.sam_point_label == "neg"
    assert state_emitted == ["neg"]


def test_apply_sam_prompt_updates_state_and_emits() -> None:
    controller = _new_controller()
    state = AppState()
    state_emitted: list[str] = []
    state.sam.promptChanged.connect(state_emitted.append)

    controller.apply_sam_prompt(
        sam_state=state.sam,
        prompt_text="foreground tree",
    )

    assert state.sam.sam_prompt == "foreground tree"
    assert state_emitted == ["foreground tree"]


def test_ensure_sam_tool_ready_uses_manager_when_available() -> None:
    controller = _new_controller()
    host_window = object()
    calls: list[object] = []
    manager = SimpleNamespace(ensure_selected_model_ready=lambda window: calls.append(window) or True)

    can_activate = controller.ensure_sam_tool_ready(
        host_window=host_window,
        sam_manager=manager,
    )

    assert can_activate is True
    assert calls == [host_window]


def test_ensure_sam_tool_ready_requires_host_window() -> None:
    controller = _new_controller()
    manager = SimpleNamespace(ensure_selected_model_ready=lambda _window: True)

    can_activate = controller.ensure_sam_tool_ready(
        host_window=None,
        sam_manager=manager,
    )

    assert can_activate is False
