from __future__ import annotations

from types import SimpleNamespace

import visverity.ui.main_window.settings.settings_wiring as settings_module
import visverity.ui.main_window.settings.settings_controller as settings_controller_module
from visverity.ui.main_window.toolbar.toollbar_controller import ToolbarController
from visverity.ui.main_window.settings.settings_controller import SettingsController


def test_get_setting_reads_value_from_qsettings(monkeypatch) -> None:
    class _FakeQSettings:
        def value(self, key: str, default: object = None) -> object:
            assert key == "tools/brush_size"
            assert default == 0
            return 42

    monkeypatch.setattr(settings_controller_module, "QSettings", _FakeQSettings)

    controller = SettingsController()

    assert controller.get_setting("tools/brush_size", 0) == 42


def test_save_setting_writes_and_syncs_qsettings(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []

    class _FakeQSettings:
        def setValue(self, key: str, value: object) -> None:
            calls.append((key, value))

        def sync(self) -> None:
            calls.append(("sync", True))

    monkeypatch.setattr(settings_controller_module, "QSettings", _FakeQSettings)

    controller = SettingsController()
    controller.save_setting("tools/brush_size", 42)

    assert calls == [("tools/brush_size", 42), ("sync", True)]


def test_save_window_settings_persists_window_dimensions(monkeypatch) -> None:
    saved: list[tuple[str, object]] = []

    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.append((key, value)),
    )

    controller = SettingsController()

    class _FakeWindow:
        def width(self) -> int:
            return 1234

        def height(self) -> int:
            return 777

    controller.save_window_settings(_FakeWindow())

    assert saved == [("window/width", 1234), ("window/height", 777)]


def test_wire_display_settings_bindings_persists_sam_selection_signals(monkeypatch) -> None:
    saved: list[tuple[str, object]] = []

    class _FakeServices:
        def __init__(self) -> None:
            self.settings_controller = SimpleNamespace(
                save_setting=lambda key, value: saved.append((key, value))
            )
            self.ui_state = SimpleNamespace(overlay_refresh_timer=None)

    class _FakeSignal:
        def __init__(self) -> None:
            self._callbacks: list[object] = []

        def connect(self, callback) -> None:
            self._callbacks.append(callback)

    class _FakeTimer:
        def __init__(self, _parent) -> None:
            self.timeout = _FakeSignal()

        def setSingleShot(self, _value: bool) -> None:
            return None

        def setInterval(self, _value: int) -> None:
            return None

        def start(self) -> None:
            return None

    class _FakeWindow:
        def findChild(self, _child_type, _object_name: str):
            return None

    monkeypatch.setattr(settings_module, "QTimer", _FakeTimer)
    monkeypatch.setattr(settings_module, "require_app_services", lambda _window: _FakeServices())

    toolbar_controller = ToolbarController()
    app_state = SimpleNamespace(viewport=SimpleNamespace())
    window = _FakeWindow()

    settings_module.wire_display_settings_bindings(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        refresh_annotation_visibility=lambda _window, _app_state: None,
    )

    toolbar_controller.brushSizeChanged.emit(11)
    toolbar_controller.eraserSizeChanged.emit(13)
    toolbar_controller.samModelChanged.emit("SAM 3")
    toolbar_controller.samInputModeChanged.emit("box")
    toolbar_controller.samPointLabelChanged.emit("neg")
    toolbar_controller.samPromptChanged.emit("find lung nodules")

    assert saved == [
        (settings_module.SettingKeys.sam_model, "SAM 3"),
        (settings_module.SettingKeys.sam_input_mode, "box"),
        (settings_module.SettingKeys.sam_point_label, "neg"),
    ]