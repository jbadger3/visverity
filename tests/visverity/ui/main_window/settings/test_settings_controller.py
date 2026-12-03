from __future__ import annotations


import pytest
from PySide6.QtCore import QByteArray, QSettings, Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QDockWidget, QMainWindow, QSlider

import visverity.services.settings.settings_keys as settings_module
from visverity.services.settings import settings_defaults as defaults
import visverity.services.settings.settings_controller as settings_controller_module
from visverity.services.settings.settings_controller import SettingsController
from visverity.state.app_state import AppState


def test_oxen_versioning_setting_persists_and_reads_strings(tmp_path, monkeypatch):
    path = str(tmp_path / "settings.ini")
    monkeypatch.setattr(
        settings_controller_module,
        "QSettings",
        lambda: QSettings(path, QSettings.Format.IniFormat),
    )
    controller = SettingsController()
    assert controller.get_version_new_datasets_using_oxen() is False
    controller.set_version_new_datasets_using_oxen(True)
    assert SettingsController().get_version_new_datasets_using_oxen() is True
    QSettings(path, QSettings.Format.IniFormat).setValue(
        settings_module.SettingKeys.version_new_datasets_using_oxen, "false"
    )
    assert SettingsController().get_version_new_datasets_using_oxen() is False
    controller.set_version_new_datasets_using_oxen(False)
    assert SettingsController().get_version_new_datasets_using_oxen() is False


def test_state_and_controller_defaults_share_settings_definitions() -> None:
    from visverity.services.settings import (
        SettingsController as ExportedSettingsController,
    )

    state = AppState()
    assert ExportedSettingsController is SettingsController
    assert state.viewport.show_class_names == defaults.SHOW_CLASS_NAMES
    assert state.viewport.show_annotation_ids == defaults.SHOW_ANNOTATION_IDS
    assert state.viewport.marker_opacity == defaults.MARKER_OPACITY
    assert state.viewport.bbox_border_width == defaults.BBOX_BORDER_WIDTH
    assert state.viewport.show_mask_borders == defaults.SHOW_MASK_BORDERS
    assert state.viewport.mask_border_width == defaults.MASK_BORDER_WIDTH
    assert state.viewport.color_palette == defaults.COLOR_PALETTE
    assert state.tool.brush_size_px == defaults.BRUSH_SIZE
    assert state.tool.eraser_size_px == defaults.ERASER_SIZE
    assert state.sam.sam_model_id == defaults.SAM_MODEL
    assert state.sam.sam_input_mode == defaults.SAM_INPUT_MODE
    assert state.sam.sam_point_label == defaults.SAM_POINT_LABEL
    assert state.sam.sam_prompt == defaults.SAM_PROMPT
    assert SettingsController.DEFAULT_BACKEND == defaults.BACKEND
    assert SettingsController.DEFAULT_COLOR_PALETTE == defaults.COLOR_PALETTE


def test_missing_settings_restore_shared_defaults_not_widget_values(
    monkeypatch,
) -> None:
    class _EmptySettings:
        def value(self, key, default=None, type=None):
            return default

        def contains(self, key):
            return False

    monkeypatch.setattr(settings_controller_module, "QSettings", _EmptySettings)
    _app = QApplication.instance() or QApplication([])
    state = AppState()
    state.tool.brush_size_px = 77
    state.tool.eraser_size_px = 88
    state.sam.sam_input_mode = "box"
    state.sam.sam_point_label = "neg"
    state.sam.sam_prompt = "previous prompt"
    state.viewport.show_mask_borders = False
    window = QMainWindow()
    window.resize(900, 600)
    names = QCheckBox(window)
    names.setObjectName("showClassNamesCheckBox")
    names.setChecked(not defaults.SHOW_CLASS_NAMES)
    identifiers = QCheckBox(window)
    identifiers.setObjectName("showAnnoIdsCheckBox")
    identifiers.setChecked(not defaults.SHOW_ANNOTATION_IDS)
    opacity = QSlider(window)
    opacity.setObjectName("markerOpacitySlider")
    opacity.setRange(0, 99)
    opacity.setValue(5)

    SettingsController().restore_application_settings(window, state)

    assert (
        state.viewport.show_class_names
        == names.isChecked()
        == defaults.SHOW_CLASS_NAMES
    )
    assert (
        state.viewport.show_annotation_ids
        == identifiers.isChecked()
        == defaults.SHOW_ANNOTATION_IDS
    )
    assert state.viewport.marker_opacity == opacity.value() == defaults.MARKER_OPACITY
    assert state.viewport.show_mask_borders == defaults.SHOW_MASK_BORDERS
    assert state.tool.brush_size_px == defaults.BRUSH_SIZE
    assert state.tool.eraser_size_px == defaults.ERASER_SIZE
    assert state.sam.sam_input_mode == defaults.SAM_INPUT_MODE
    assert state.sam.sam_point_label == defaults.SAM_POINT_LABEL
    assert state.sam.sam_prompt == defaults.SAM_PROMPT
    assert (window.width(), window.height()) == (900, 600)
    window.deleteLater()


@pytest.mark.parametrize(
    "saved_width,expected",
    [
        (0.5, 0.5),
        (4.0, 4.0),
        (-10.0, 0.5),
        (10.0, 4.0),
        ("3.5", 3.5),
        (None, 2.0),
        ("invalid", 2.0),
        (float("nan"), 2.0),
        (float("inf"), 2.0),
    ],
)
def test_bbox_border_width_restore_validates_saved_values(
    monkeypatch, saved_width, expected
) -> None:
    class _Settings:
        def value(self, key, default=None, type=None):
            return (
                saved_width
                if key == settings_module.SettingKeys.bbox_border_width
                else default
            )

        def contains(self, key):
            return False

    monkeypatch.setattr(settings_controller_module, "QSettings", _Settings)
    _app = QApplication.instance() or QApplication([])
    state = AppState()
    window = QMainWindow()
    SettingsController().restore_application_settings(window, state)
    assert state.viewport.bbox_border_width == expected
    window.deleteLater()


def test_bbox_border_width_signals_and_persistence_are_idempotent(monkeypatch) -> None:
    state = AppState()
    saved = []
    changed = []
    state.viewport.bboxBorderWidthChanged.connect(changed.append)
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.append((key, value)),
    )
    controller = SettingsController()
    controller.wire_display_settings_bindings(state)
    controller.wire_display_settings_bindings(state)
    state.viewport.bbox_border_width = 1.5
    state.viewport.bbox_border_width = 1.5
    with pytest.raises(ValueError):
        state.viewport.bbox_border_width = float("nan")
    assert changed == [1.5]
    assert saved == [(settings_module.SettingKeys.bbox_border_width, 1.5)]


@pytest.mark.parametrize(
    "saved_width,expected",
    [
        (None, 4.0),
        ("invalid", 4.0),
        (float("nan"), 4.0),
        (float("inf"), 4.0),
        (-10.0, 1.0),
        (10.0, 8.0),
        ("2.5", 2.5),
    ],
)
def test_mask_border_width_restore_validates_saved_values(
    monkeypatch, saved_width, expected
) -> None:
    class _Settings:
        def value(self, key, default=None, type=None):
            return (
                saved_width
                if key == settings_module.SettingKeys.mask_border_width
                else default
            )

        def contains(self, key):
            return False

    monkeypatch.setattr(settings_controller_module, "QSettings", _Settings)
    _app = QApplication.instance() or QApplication([])
    state = AppState()
    window = QMainWindow()
    SettingsController().restore_application_settings(window, state)
    assert state.viewport.mask_border_width == expected
    window.deleteLater()


def test_mask_border_width_saves_once_and_rejects_nonfinite_values(monkeypatch) -> None:
    state = AppState()
    saved = []
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.append((key, value)),
    )
    controller = SettingsController()
    controller.wire_display_settings_bindings(state)
    controller.wire_display_settings_bindings(state)
    state.viewport.mask_border_width = 2.5
    state.viewport.mask_border_width = 2.5
    with pytest.raises(ValueError):
        state.viewport.mask_border_width = float("nan")
    assert saved == [(settings_module.SettingKeys.mask_border_width, 2.5)]


def test_mask_border_preference_saves_once_per_change(monkeypatch) -> None:
    state = AppState()
    saved = []
    changed = []
    state.viewport.showMaskBordersChanged.connect(changed.append)
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.append((key, value)),
    )
    controller = SettingsController()
    controller.wire_display_settings_bindings(state)
    controller.wire_display_settings_bindings(state)
    state.viewport.show_mask_borders = False
    state.viewport.show_mask_borders = False
    state.viewport.show_mask_borders = True
    assert changed == [False, True]
    assert saved == [
        (settings_module.SettingKeys.show_mask_borders, False),
        (settings_module.SettingKeys.show_mask_borders, True),
    ]


def test_stub_preferences_use_defaults_and_validate_saved_choices(monkeypatch) -> None:
    values = {}
    monkeypatch.setattr(
        SettingsController,
        "get_setting",
        lambda self, key, default=None: values.get(key, default),
    )
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: values.update({key: value}),
    )
    controller = SettingsController(pytorch_available=True)
    assert controller.get_backend() == "onnx"
    assert controller.get_color_palette() == "glasbey"
    assert values == {}
    controller.set_backend("torch")
    controller.set_color_palette("glasbey-cool")
    assert controller.get_backend() == "torch"
    assert controller.get_color_palette() == "glasbey-cool"
    with pytest.raises(ValueError):
        controller.set_backend("unknown")
    with pytest.raises(ValueError):
        controller.set_color_palette("unknown")
    values[settings_module.SettingKeys.backend] = "obsolete"
    values[settings_module.SettingKeys.color_palette] = "obsolete"
    assert controller.get_backend() == "onnx"
    assert controller.get_color_palette() == "glasbey"


@pytest.mark.parametrize("palette_name", SettingsController.COLOR_PALETTES)
def test_palette_preference_reads_correct_name_without_writing(
    monkeypatch, palette_name
) -> None:
    key = settings_module.SettingKeys.color_palette
    values = {key: palette_name}
    saved = []
    monkeypatch.setattr(
        SettingsController,
        "get_setting",
        lambda self, key, default=None: values.get(key, default),
    )
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.append((key, value)),
    )
    controller = SettingsController()
    assert controller.get_color_palette() == palette_name
    assert saved == []


def test_palette_state_validates_and_persists_once(monkeypatch) -> None:
    state = AppState()
    values = {}
    saved = []
    changed = []
    state.viewport.colorPaletteChanged.connect(changed.append)
    monkeypatch.setattr(
        SettingsController,
        "get_setting",
        lambda self, key, default=None: values.get(key, default),
    )

    def save(self, key, value):
        values[key] = value
        saved.append((key, value))

    monkeypatch.setattr(SettingsController, "save_setting", save)
    controller = SettingsController()
    controller.wire_display_settings_bindings(state)
    controller.wire_display_settings_bindings(state)
    state.viewport.color_palette = "glasbey-cool"
    state.viewport.color_palette = "glasbey-cool"
    with pytest.raises(ValueError):
        state.viewport.color_palette = "unknown"
    assert changed == ["glasbey-cool"]
    assert saved == [(settings_module.SettingKeys.color_palette, "glasbey-cool")]


def test_palette_restores_into_live_state_without_rewriting(monkeypatch) -> None:
    _app = QApplication.instance() or QApplication([])
    state = AppState()
    saved = []
    monkeypatch.setattr(
        SettingsController,
        "get_setting",
        lambda self, key, default=None: (
            "glasbey-dark"
            if key == settings_module.SettingKeys.color_palette
            else default
        ),
    )
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.append((key, value)),
    )
    controller = SettingsController()
    controller.wire_display_settings_bindings(state)
    window = QMainWindow()
    controller.restore_application_settings(window, state)
    assert state.viewport.color_palette == "glasbey-dark"
    assert not any(
        key == settings_module.SettingKeys.color_palette for key, value in saved
    )
    window.deleteLater()


def test_tool_sizes_persist_immediately_without_duplicate_bindings(monkeypatch) -> None:
    saved: list[tuple[str, object]] = []
    isolated_state = AppState()
    controller = SettingsController()
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.append((key, value)),
    )
    controller.wire_display_settings_bindings(isolated_state)
    controller.wire_display_settings_bindings(isolated_state)

    isolated_state.tool.brush_size_px = 40
    isolated_state.tool.eraser_size_px = 60
    isolated_state.tool.brush_size_px = 40

    assert saved == [
        (settings_module.SettingKeys.brush_size, 40),
        (settings_module.SettingKeys.eraser_size, 60),
    ]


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


@pytest.mark.parametrize("explicitly_hidden", [False, True])
@pytest.mark.parametrize(
    ("dock_name", "visibility_key"),
    [
        ("mediaDockWidget", settings_module.SettingKeys.dock_media_visible),
        ("classesDockWidget", settings_module.SettingKeys.dock_classes_visible),
        (
            "annotationsDockController",
            settings_module.SettingKeys.dock_annotations_visible,
        ),
        ("samDockController", settings_module.SettingKeys.dock_sam_visible),
    ],
)
def test_save_window_settings_preserves_dock_visibility_when_parent_hidden(
    monkeypatch, explicitly_hidden: bool, dock_name: str, visibility_key: str
) -> None:
    app = QApplication.instance() or QApplication([])
    saved: dict[str, object] = {}
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.__setitem__(key, value),
    )
    window = QMainWindow()
    dock = QDockWidget("Media", window)
    dock.setObjectName(dock_name)
    window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
    try:
        window.show()
        app.processEvents()
        dock.setVisible(not explicitly_hidden)
        window.hide()

        SettingsController().save_window_settings(window)

        assert saved[visibility_key] is (not explicitly_hidden)
    finally:
        window.close()
        window.deleteLater()


@pytest.mark.parametrize(
    ("dock_attribute", "action_attribute", "visibility_key"),
    [
        (
            "mediaDockWidget",
            "actionShowMedia",
            settings_module.SettingKeys.dock_media_visible,
        ),
        (
            "classesDockWidget",
            "actionShowClasses",
            settings_module.SettingKeys.dock_classes_visible,
        ),
        (
            "annotationsDockController",
            "actionShowAnnotations",
            settings_module.SettingKeys.dock_annotations_visible,
        ),
        (
            "samDockController",
            "actionShowSAM",
            settings_module.SettingKeys.dock_sam_visible,
        ),
    ],
)
def test_dock_menu_binding_preserves_visibility_when_parent_hidden(
    tmp_path, dock_attribute: str, action_attribute: str, visibility_key: str
) -> None:
    from visverity.ui.main_window.ui_main_window import Ui_MainWindow

    app = QApplication.instance() or QApplication([])
    window = QMainWindow()
    ui = Ui_MainWindow()
    ui.setupUi(window)
    dock = getattr(ui, dock_attribute)
    action = getattr(ui, action_attribute)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    controller = SettingsController()
    try:
        window.show()
        app.processEvents()
        assert dock.isVisible()
        window.hide()
        assert not dock.isHidden()
        window.show()
        app.processEvents()
        assert dock.isVisible()
        assert action.isChecked()

        action.trigger()
        assert dock.isHidden()
        window.hide()
        window.show()
        app.processEvents()
        assert dock.isHidden()
        assert not action.isChecked()

        action.trigger()
        assert dock.isVisible()
        assert action.isChecked()

        for visible in (False, True):
            settings.setValue(visibility_key, visible)
            controller._restore_explicit_dock_visibility(window, settings)
            assert dock.isVisible() is visible
            assert action.isChecked() is visible
    finally:
        window.close()
        window.deleteLater()


def test_restore_or_apply_default_dock_layout_restores_saved_state_when_present() -> (
    None
):
    controller = SettingsController()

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

    controller._restore_or_apply_default_dock_layout(window, _FakeSettings())

    assert len(window.restore_calls) == 1


def test_restore_or_apply_default_dock_layout_applies_defaults_when_no_state() -> None:
    controller = SettingsController()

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
                "classesDockWidget": _FakeDock("classes"),
                "annotationsDockController": _FakeDock("annotations"),
                "samDockController": _FakeDock("sam"),
            }
            self.add_calls: list[tuple[object, str]] = []
            self.split_calls: list[tuple[str, str, object]] = []

        def restoreState(self, _state: object, _version: int = 0) -> bool:
            return False

        def findChild(self, _child_type, object_name: str):
            return self.docks.get(object_name)

        def addDockWidget(self, area: object, dock: _FakeDock) -> None:
            self.add_calls.append((area, dock.name))

        def splitDockWidget(
            self, first: _FakeDock, second: _FakeDock, orientation: object
        ) -> None:
            self.split_calls.append((first.name, second.name, orientation))

    window = _FakeWindow()

    controller._restore_or_apply_default_dock_layout(window, _FakeSettings())

    assert ("media", "classes") == window.split_calls[0][:2]
    assert ("annotations", "sam") == window.split_calls[1][:2]
    assert window.docks["mediaDockWidget"].visible_values == [True]
    assert window.docks["classesDockWidget"].visible_values == [True]
    assert window.docks["annotationsDockController"].visible_values == [True]
    assert window.docks["samDockController"].visible_values == [True]


def test_restore_or_apply_default_dock_layout_applies_defaults_when_schema_changes() -> (
    None
):
    controller = SettingsController()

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

    original = SettingsController._apply_default_dock_layout
    try:
        SettingsController._apply_default_dock_layout = lambda _self, _window: (
            called.__setitem__("defaults", called["defaults"] + 1)
        )
        controller._restore_or_apply_default_dock_layout(_FakeWindow(), _FakeSettings())
    finally:
        SettingsController._apply_default_dock_layout = original

    assert called["defaults"] == 1


def test_wire_display_settings_bindings_persists_sam_selection_signals(
    monkeypatch,
) -> None:
    saved: list[tuple[str, object]] = []
    isolated_state = AppState()
    settings_controller = SettingsController()
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.append((key, value)),
    )

    settings_controller.wire_display_settings_bindings(isolated_state)

    isolated_state.sam.sam_model_id = "sam3.0"
    isolated_state.sam.sam_input_mode = "box"
    isolated_state.sam.sam_point_label = "neg"
    isolated_state.sam.sam_prompt = "find lung nodules"

    assert saved == [
        (settings_module.SettingKeys.sam_model, "sam3.0"),
        (settings_module.SettingKeys.sam_input_mode, "box"),
        (settings_module.SettingKeys.sam_point_label, "neg"),
    ]


def test_wire_display_settings_bindings_is_idempotent(monkeypatch) -> None:
    saved: list[tuple[str, object]] = []
    isolated_state = AppState()

    settings_controller = SettingsController()
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.append((key, value)),
    )

    settings_controller.wire_display_settings_bindings(isolated_state)
    settings_controller.wire_display_settings_bindings(isolated_state)

    new_model = "sam3.0"
    isolated_state.sam.sam_model_id = new_model

    assert saved.count((settings_module.SettingKeys.sam_model, new_model)) == 1


@pytest.mark.parametrize(
    "model_id", ["sam2.1_hiera_tiny", "sam3.0", "", "unavailable-model"]
)
def test_sam_model_id_persistence_round_trip_without_catalog(
    monkeypatch, qapp, model_id
) -> None:
    values = {}

    class MemorySettings:
        def value(self, key, default=None, type=None):
            return values.get(key, default)

        def setValue(self, key, value):
            values[key] = value

        def sync(self):
            pass

        def contains(self, key):
            return key in values

    monkeypatch.setattr(settings_controller_module, "QSettings", MemorySettings)
    state = AppState()
    state.sam.sam_model_id = "previous-model"
    state.sam.sam_variant_id = "previous-variant"
    controller = SettingsController()
    controller.wire_display_settings_bindings(state)
    state.sam.sam_model_id = model_id
    state.sam.sam_variant_id = "tiny"
    assert values[settings_module.SettingKeys.sam_model] == model_id
    assert values[settings_module.SettingKeys.sam_model_variant] == "tiny"
    restored_state = AppState()
    window = QMainWindow()
    try:
        controller.restore_application_settings(window, restored_state)
        assert restored_state.sam.sam_model_id == model_id
        assert restored_state.sam.sam_variant_id == "tiny"
        assert controller.get_sam_model_id() == model_id
        assert controller.get_sam_model_variant_id() == "tiny"
        assert values[settings_module.SettingKeys.sam_model] == model_id
        assert not hasattr(controller, "model_id_for_name")
        assert not hasattr(controller, "model_name_for_id")
    finally:
        window.deleteLater()


class _FakeOxenView:
    def __init__(self) -> None:
        self.applied: list[dict] = []

    def view_settings(self) -> dict:
        return {
            "graph_expanded": True,
            "branches_expanded": False,
            "history_column_widths": [300, 90, 80, 60],
        }

    def apply_view_settings(self, settings: dict) -> None:
        self.applied.append(dict(settings))


def test_save_window_settings_persists_oxen_view_state(monkeypatch) -> None:
    saved: list[tuple[str, object]] = []
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.append((key, value)),
    )
    oxen_view = _FakeOxenView()

    class _FakeWindow:
        def width(self) -> int:
            return 1

        def height(self) -> int:
            return 1

        def saveState(self, _version: int = 0) -> bytes:
            return b""

        def findChild(self, _child_type, object_name: str):
            return oxen_view if object_name == "oxenController" else None

    SettingsController().save_window_settings(_FakeWindow())

    assert ("oxen/graph_expanded", True) in saved
    assert ("oxen/branches_expanded", False) in saved
    assert ("oxen/history_column_widths", "300,90,80,60") in saved


def test_restore_oxen_view_settings_passes_saved_values_to_the_view() -> None:
    oxen_view = _FakeOxenView()

    class _FakeWindow:
        def findChild(self, _child_type, object_name: str):
            return oxen_view if object_name == "oxenController" else None

    class _FakeSettings:
        def value(self, key: str, default: object = None, type: object = None):
            del type
            return {
                "oxen/graph_expanded": True,
                "oxen/branches_expanded": False,
                "oxen/history_column_widths": "300,90,80,60",
            }.get(key, default)

    SettingsController()._restore_oxen_view_settings(_FakeWindow(), _FakeSettings())

    assert oxen_view.applied == [
        {
            "graph_expanded": True,
            "branches_expanded": False,
            "history_column_widths": "300,90,80,60",
        }
    ]


def test_restore_oxen_view_settings_without_an_oxen_view_does_nothing() -> None:
    class _FakeWindow:
        def findChild(self, _child_type, _object_name: str):
            return None

    SettingsController()._restore_oxen_view_settings(_FakeWindow(), object())  # type: ignore[arg-type]
