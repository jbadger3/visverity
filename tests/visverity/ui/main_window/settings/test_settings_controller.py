from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QByteArray

import visverity.ui.main_window.settings.settings_wiring as settings_module
import visverity.ui.main_window.settings.settings_controller as settings_controller_module
from visverity.ui.main_window.toolbar.toolbar_controller import ToolbarController
from visverity.ui.main_window.settings.settings_controller import SettingsController
from visverity.state.app_state import AppState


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

        def saveState(self, _version: int = 0) -> bytes:
            return b"state-bytes"

    controller.save_window_settings(_FakeWindow())

    assert saved == [
        ("window/width", 1234),
        ("window/height", 777),
        ("window/state", b"state-bytes"),
        ("window/state_schema", "dock-layout-v2"),
    ]


def test_restore_or_apply_default_dock_layout_restores_saved_state_when_present() -> None:
    class _FakeSettings:
        def value(self, key: str, default: object = None, type: object = None):
            del type
            if key == settings_module.SettingKeys.window_state_schema:
                return settings_module.WINDOW_STATE_SCHEMA
            if key == settings_module.SettingKeys.window_state:
                return QByteArray(b"saved-state")
            return default

    class _FakeWindow:
        def __init__(self) -> None:
            self.restore_calls: list[tuple[QByteArray, int]] = []
            self.default_applied = False

        def restoreState(self, state: QByteArray, version: int = 0) -> bool:
            self.restore_calls.append((state, version))
            return True

    window = _FakeWindow()

    settings_module._restore_or_apply_default_dock_layout(window, _FakeSettings())

    assert len(window.restore_calls) == 1


def test_restore_or_apply_default_dock_layout_applies_defaults_when_no_state() -> None:
    class _FakeSettings:
        def value(self, key: str, default: object = None, type: object = None):
            del type
            if key == settings_module.SettingKeys.window_state_schema:
                return settings_module.WINDOW_STATE_SCHEMA
            if key == settings_module.SettingKeys.window_state:
                return None
            return default

    class _FakeDock:
        def __init__(self, name: str) -> None:
            self.name = name
            self.visible_values: list[bool] = []

        def setVisible(self, visible: bool) -> None:
            self.visible_values.append(visible)

    class _FakeWindow:
        def __init__(self) -> None:
            self.docks = {
                "mediaDockWidget": _FakeDock("media"),
                "categoriesDockWidget": _FakeDock("categories"),
                "annotationsDockWidget": _FakeDock("annotations"),
                "samDockWidget": _FakeDock("sam"),
            }
            self.add_calls: list[tuple[object, str]] = []
            self.split_calls: list[tuple[str, str, object]] = []

        def restoreState(self, _state: object, _version: int = 0) -> bool:
            return False

        def findChild(self, _child_type, object_name: str):
            return self.docks.get(object_name)

        def addDockWidget(self, area: object, dock: _FakeDock) -> None:
            self.add_calls.append((area, dock.name))

        def splitDockWidget(self, first: _FakeDock, second: _FakeDock, orientation: object) -> None:
            self.split_calls.append((first.name, second.name, orientation))

    window = _FakeWindow()

    settings_module._restore_or_apply_default_dock_layout(window, _FakeSettings())

    assert ("media", "categories") == window.split_calls[0][:2]
    assert ("annotations", "sam") == window.split_calls[1][:2]
    assert window.docks["mediaDockWidget"].visible_values == [True]
    assert window.docks["categoriesDockWidget"].visible_values == [True]
    assert window.docks["annotationsDockWidget"].visible_values == [True]
    assert window.docks["samDockWidget"].visible_values == [True]


def test_restore_or_apply_default_dock_layout_applies_defaults_when_schema_changes() -> None:
    class _FakeSettings:
        def value(self, key: str, default: object = None, type: object = None):
            del type
            if key == settings_module.SettingKeys.window_state_schema:
                return "dock-layout-v1"
            if key == settings_module.SettingKeys.window_state:
                return QByteArray(b"old-state")
            return default

    called = {"defaults": 0}

    class _FakeWindow:
        def restoreState(self, _state: object, _version: int = 0) -> bool:
            return True

    original = settings_module._apply_default_dock_layout
    try:
        settings_module._apply_default_dock_layout = lambda _window: called.__setitem__("defaults", called["defaults"] + 1)
        settings_module._restore_or_apply_default_dock_layout(_FakeWindow(), _FakeSettings())
    finally:
        settings_module._apply_default_dock_layout = original

    assert called["defaults"] == 1


def test_wire_display_settings_bindings_persists_sam_selection_signals(monkeypatch) -> None:
    saved: list[tuple[str, object]] = []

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

    app_state = AppState()
    toolbar_controller = ToolbarController(app_state)
    window = _FakeWindow()
    settings_controller = SimpleNamespace(
        save_setting=lambda key, value: saved.append((key, value))
    )
    ui_state = SimpleNamespace(overlay_refresh_timer=None)

    settings_module.wire_display_settings_bindings(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        settings_controller=settings_controller,
        ui_state=ui_state,
        refresh_annotation_visibility=lambda: None,
    )

    app_state.sam.sam_model = "SAM 3"
    app_state.sam.sam_input_mode = "box"
    app_state.sam.sam_point_label = "neg"
    app_state.sam.sam_prompt = "find lung nodules"

    assert saved == [
        (settings_module.SettingKeys.sam_model, "SAM 3"),
        (settings_module.SettingKeys.sam_input_mode, "box"),
        (settings_module.SettingKeys.sam_point_label, "neg"),
    ]