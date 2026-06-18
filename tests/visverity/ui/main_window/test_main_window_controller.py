from __future__ import annotations

from visverity.state.app_state import AppState
from visverity.ui.main_window.main_window_controller import MainWindowController


class _FakeWindow:
    def __init__(self) -> None:
        self.shown = False

    def show(self) -> None:
        self.shown = True


def _new_controller() -> tuple[MainWindowController, _FakeWindow]:
    window = _FakeWindow()
    app_state = AppState()

    controller = MainWindowController(
        window,
        app_state,
    )
    return controller, window


def test_is_unwired_by_default() -> None:
    controller, *_ = _new_controller()

    assert controller.is_wired is False


def test_wire_marks_controller_as_wired() -> None:
    controller, *_ = _new_controller()

    controller.wire()

    assert controller.is_wired is True


def test_wire_is_idempotent() -> None:
    controller, *_ = _new_controller()

    controller.wire()
    controller.wire()

    assert controller.is_wired is True


def test_show_main_window_shows_window() -> None:
    controller, window = _new_controller()

    controller.show_main_window()

    assert window.shown is True
