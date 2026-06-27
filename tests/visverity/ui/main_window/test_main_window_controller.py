from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from visverity.state.app_state import app_state
import visverity.ui.main_window.main_window_controller as mw_module
from visverity.ui.main_window.main_window_controller import MainWindowController


class _FakeSignal:
    def __init__(self) -> None:
        self._callbacks: list[object] = []

    def connect(self, callback: object) -> None:
        self._callbacks.append(callback)


class _FakeImportWizard:
    def __init__(self, *, window: object, job_registry: object) -> None:
        del window, job_registry
        self.importCompleted = _FakeSignal()
        self.importFailed = _FakeSignal()
        self.run_calls = 0

    def run_import_wizard(self) -> None:
        self.run_calls += 1


def _ensure_qapplication() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _new_controller() -> MainWindowController:
    _ensure_qapplication()
    return MainWindowController(app_state)


def test_is_unwired_by_default() -> None:
    controller = _new_controller()

    assert controller.is_wired is False


def test_wire_marks_controller_as_wired() -> None:
    controller = _new_controller()

    controller.wire()

    assert controller.is_wired is True


def test_wire_is_idempotent() -> None:
    controller = _new_controller()

    controller.wire()
    controller.wire()

    assert controller.is_wired is True


def test_show_import_dialog_requires_injected_dependencies() -> None:
    controller = _new_controller()

    try:
        controller.show_import_wizard_dialog()
    except RuntimeError as exc:
        assert "Import wizard is not initialized" in str(exc)
    else:
        raise AssertionError("Expected RuntimeError before dependency injection")


def test_injected_import_wizard_runs_on_action(monkeypatch) -> None:
    controller = _new_controller()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)

    services = SimpleNamespace(job_registry=object())
    controller.inject_runtime_dependencies(services)
    controller.show_import_wizard_dialog()

    import_wizard = controller._import_wizard
    assert import_wizard is not None
    assert isinstance(import_wizard, _FakeImportWizard)
    assert import_wizard.run_calls == 1
