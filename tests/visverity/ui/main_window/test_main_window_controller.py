from __future__ import annotations

from types import SimpleNamespace

from visverity.state.app_state import AppState
from visverity.ui.main_window import main_window_controller as main_window_controller_module
from visverity.ui.main_window.main_window_controller import MainWindowController


class _FakeSplitter:
    def __init__(self) -> None:
        self.sizes: list[int] | None = None

    def count(self) -> int:
        return 3

    def width(self) -> int:
        return 100

    def setSizes(self, sizes: list[int]) -> None:
        self.sizes = sizes


class _FakeWindow:
    def __init__(self) -> None:
        self.shown = False
        self.splitter = _FakeSplitter()

    def show(self) -> None:
        self.shown = True

    def findChild(self, _widget_type: object, object_name: str) -> object | None:
        if object_name == "splitter":
            return self.splitter
        return None


def _new_controller() -> tuple[MainWindowController, _FakeWindow, list[object], list[object]]:
    window = _FakeWindow()
    app_state = AppState()
    splitter_calls: list[object] = []

    controller = MainWindowController(
        window,
        app_state,
    )
    return controller, window, splitter_calls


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


def test_show_main_window_shows_window_and_schedules_splitter(monkeypatch) -> None:
    controller, window, splitter_calls = _new_controller()
    single_shot_calls: list[tuple[int, object]] = []

    monkeypatch.setattr(
        main_window_controller_module,
        "QTimer",
        SimpleNamespace(singleShot=lambda delay, callback: single_shot_calls.append((delay, callback))),
    )

    controller.show_main_window()

    assert window.shown is True
    assert len(single_shot_calls) == 1
    assert single_shot_calls[0][0] == 0

    callback = single_shot_calls[0][1]
    callback()
    assert splitter_calls == []
    assert window.splitter.sizes == [25, 50, 25]
