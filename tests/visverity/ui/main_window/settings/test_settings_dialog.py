from __future__ import annotations

import pytest
import qdarktheme
from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt, SIGNAL
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox
from shiboken6 import isValid

from visverity.annotation.shared.class_colors import palette_colors
from visverity.services.settings.settings_controller import SettingsController
import visverity.services.settings.settings_controller as settings_module
from visverity.state.app_state import AppState
from visverity.ui.settings.settings_dialog import SettingsDialog
from visverity.app_support.logging_runtime import (
    LoggingConfig,
    configure_logging,
    shutdown_logging,
)
from visverity.services.runtime_jobs import RuntimeJobsService
import visverity.ui.settings.settings_dialog as dialog_module


@pytest.fixture
def preferences(monkeypatch):
    _app = QApplication.instance() or QApplication([])
    state = AppState()
    saved: list[tuple[str, object]] = []
    monkeypatch.setattr(
        SettingsController,
        "get_setting",
        lambda self, key, default=None: dict(saved).get(key, default),
    )
    monkeypatch.setattr(
        SettingsController,
        "save_setting",
        lambda self, key, value: saved.append((key, value)),
    )
    settings = SettingsController(pytorch_available=True)
    monkeypatch.setattr(dialog_module, "SettingsController", lambda: settings)
    settings.wire_display_settings_bindings(state)
    dialog = SettingsDialog(tool_state=state.tool, viewport_state=state.viewport)
    yield state, dialog, saved
    if isValid(dialog):
        dialog.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_stub_defaults_and_new_category_navigation(preferences) -> None:
    state, dialog, saved = preferences
    ui = dialog.ui
    assert ui.onnxRadioButton.isChecked()
    assert not ui.pytorchRadioButton.isChecked()
    assert ui.glasbeyRadioButton.isChecked()
    assert not ui.resetBackendButton.isEnabled()
    assert not ui.resetPaletteButton.isEnabled()
    ui.categoryTree.setCurrentItem(ui.categoryTree.topLevelItem(1))
    assert ui.settingsPages.currentWidget() is ui.backendPage
    ui.categoryTree.setCurrentItem(ui.categoryTree.topLevelItem(2))
    assert ui.categoryTree.currentItem().text(0) == "User"
    assert ui.settingsPages.currentWidget() is ui.oxenUserPage
    assert saved == []


def test_base_pytorch_choice_shows_pro_message_without_saving(
    preferences, monkeypatch
) -> None:
    state, dialog, saved = preferences
    messages = []
    dialog._settings_controller.pytorch_available = False
    monkeypatch.setattr(
        dialog_module.QMessageBox, "information", lambda *args: messages.append(args)
    )
    dialog.ui.pytorchRadioButton.setChecked(True)
    assert len(messages) == 1
    assert "VisVerity Pro" in messages[0][2]
    assert dialog.ui.onnxRadioButton.isChecked()
    assert not dialog.ui.pytorchRadioButton.isChecked()
    assert saved == []


def test_diagnostics_navigation_debug_persistence_and_reset(preferences):
    _state, dialog, saved = preferences
    dialog.ui.categoryTree.setCurrentItem(dialog.ui.categoryTree.topLevelItem(3))
    assert dialog.ui.settingsPages.currentWidget() is dialog.ui.diagnosticsPage
    assert not dialog.ui.debugLoggingCheckBox.isChecked()
    dialog.ui.debugLoggingCheckBox.setChecked(True)
    assert saved[-1] == ("diagnostics/debug_logging", True)
    dialog.ui.resetDebugLoggingButton.click()
    assert saved[-1] == ("diagnostics/debug_logging", False)
    assert not dialog.ui.includeCrashTracesCheckBox.isChecked()


def test_oxen_versioning_setting_navigation_persistence_and_reset(preferences):
    state, dialog, saved = preferences
    oxen = dialog.ui.categoryTree.topLevelItem(2)
    dialog.ui.categoryTree.setCurrentItem(oxen.child(1))
    assert dialog.ui.settingsPages.currentWidget() is dialog.ui.oxenGeneralPage
    checkbox = dialog.ui.versionNewDatasetsUsingOxenCheckBox
    reset = dialog.ui.resetVersionNewDatasetsUsingOxenButton
    assert not checkbox.isChecked()
    assert not reset.isEnabled()
    checkbox.setChecked(True)
    assert saved[-1] == ("oxen/version_new_datasets_using_oxen", True)
    assert reset.isEnabled()

    reopened = SettingsDialog(tool_state=state.tool, viewport_state=state.viewport)
    try:
        assert reopened.ui.versionNewDatasetsUsingOxenCheckBox.isChecked()
        assert reopened.ui.resetVersionNewDatasetsUsingOxenButton.isEnabled()
        reopened.ui.resetVersionNewDatasetsUsingOxenButton.click()
        assert saved[-1] == ("oxen/version_new_datasets_using_oxen", False)
        assert not reopened.ui.versionNewDatasetsUsingOxenCheckBox.isChecked()
        assert not reopened.ui.resetVersionNewDatasetsUsingOxenButton.isEnabled()
    finally:
        reopened.deleteLater()


def test_diagnostics_actions_cancel_and_tracked_export(
    preferences, tmp_path, monkeypatch
):
    state, _dialog, _saved = preferences
    runtime = configure_logging(LoggingConfig(tmp_path / "logs"))

    class Jobs:
        def submit_worker(self, **kwargs):
            self.submitted = kwargs

    jobs = Jobs()
    dialog = SettingsDialog(
        tool_state=state.tool, viewport_state=state.viewport, runtime_jobs=jobs
    )
    opened = []
    monkeypatch.setattr(
        dialog_module.QDesktopServices,
        "openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )
    monkeypatch.setattr(
        dialog_module.QFileDialog, "getSaveFileName", lambda *args: ("", "")
    )
    try:
        dialog.ui.openLogsButton.click()
        assert opened == [str(runtime.config.log_dir)]
        dialog.ui.exportDiagnosticsButton.click()
        assert not hasattr(jobs, "submitted")
        monkeypatch.setattr(
            dialog_module.QFileDialog,
            "getSaveFileName",
            lambda *args: (str(tmp_path / "report.zip"), ""),
        )
        dialog.ui.exportDiagnosticsButton.click()
        assert dialog._exporting
        assert not jobs.submitted["worker"].cancelable
        dialog.show()
        dialog.reject()
        assert dialog.isVisible()
        worker = jobs.submitted["worker"]
        worker.finished.connect(jobs.submitted["on_finished"])
        worker.run()
        assert not dialog._exporting
        assert (tmp_path / "report.zip").exists()
        assert dialog.ui.diagnosticsStatusLabel.text() == "Exported report.zip"
    finally:
        dialog.deleteLater()
        shutdown_logging()


def test_diagnostics_crash_confirmation_failure_and_live_debug(
    preferences, tmp_path, monkeypatch
):
    state, _dialog, saved = preferences
    runtime = configure_logging(LoggingConfig(tmp_path / "logs"))

    class Jobs:
        submitted = None

        def submit_worker(self, **kwargs):
            self.submitted = kwargs

    jobs = Jobs()
    dialog = SettingsDialog(
        tool_state=state.tool, viewport_state=state.viewport, runtime_jobs=jobs
    )
    warnings = []
    monkeypatch.setattr(
        dialog_module.QFileDialog,
        "getSaveFileName",
        lambda *args: (str(tmp_path / "report.zip"), ""),
    )
    monkeypatch.setattr(
        dialog_module.QMessageBox,
        "question",
        lambda *args: dialog_module.QMessageBox.StandardButton.No,
    )
    monkeypatch.setattr(
        dialog_module.QMessageBox, "warning", lambda *args: warnings.append(args)
    )
    try:
        dialog.ui.debugLoggingCheckBox.setChecked(True)
        assert runtime.level == "DEBUG"
        assert saved[-1] == ("diagnostics/debug_logging", True)
        dialog.ui.includeCrashTracesCheckBox.setChecked(True)
        dialog.ui.exportDiagnosticsButton.click()
        assert jobs.submitted is None
        monkeypatch.setattr(
            dialog_module.QMessageBox,
            "question",
            lambda *args: dialog_module.QMessageBox.StandardButton.Yes,
        )
        dialog.ui.exportDiagnosticsButton.click()
        jobs.submitted["on_failed"]("disk error token=secret")
        assert not dialog._exporting
        assert dialog.ui.exportDiagnosticsButton.isEnabled()
        assert warnings and "secret" not in warnings[-1][-1]
    finally:
        dialog.deleteLater()
        shutdown_logging()


def test_real_diagnostics_export_uses_tracked_background_job(
    preferences, tmp_path, monkeypatch
):
    from PySide6.QtCore import QEventLoop, QThread, QTimer

    state, _dialog, _saved = preferences
    runtime = configure_logging(LoggingConfig(tmp_path / "logs"))
    jobs = RuntimeJobsService()
    loop = QEventLoop()
    provider_threads = []
    runtime.register_provider(
        "visverity.pro",
        "thread",
        lambda: provider_threads.append(QThread.currentThread()) or {"version": "1.0"},
    )
    dialog = SettingsDialog(
        tool_state=state.tool, viewport_state=state.viewport, runtime_jobs=jobs
    )
    original_finished = dialog._export_finished

    def finished(payload):
        original_finished(payload)
        loop.quit()

    dialog._export_finished = finished
    monkeypatch.setattr(
        dialog_module.QFileDialog,
        "getSaveFileName",
        lambda *args: (str(tmp_path / "real.zip"), ""),
    )
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    try:
        dialog.ui.exportDiagnosticsButton.click()
        assert len(jobs.active_jobs()) == 1
        assert not jobs.active_jobs()[0].worker.cancelable
        timeout.start(10000)
        loop.exec()
        assert not dialog._exporting
        assert jobs.active_jobs() == []
        assert (tmp_path / "real.zip").exists()
        assert (
            provider_threads and provider_threads[0] != QApplication.instance().thread()
        )
    finally:
        timeout.stop()
        dialog.deleteLater()
        shutdown_logging()


@pytest.mark.parametrize(
    "control,value,key",
    [
        ("pytorchRadioButton", "torch", "backend/engine"),
        ("glasbeyCoolRadioButton", "glasbey-cool", "display/color_palette"),
        ("glasbeyWarmRadioButton", "glasbey-warm", "display/color_palette"),
        ("glasbeyDarkRadioButton", "glasbey-dark", "display/color_palette"),
        ("glasbeyLightRadioButton", "glasbey-light", "display/color_palette"),
    ],
)
def test_choices_save_without_unrelated_runtime_changes(
    preferences, control, value, key
) -> None:
    state, dialog, saved = preferences
    sam_model_id = state.sam.sam_model_id
    getattr(dialog.ui, control).setChecked(True)
    assert saved == [(key, value)]
    if key == "display/color_palette":
        assert state.viewport.color_palette == value
    assert state.sam.sam_model_id == sam_model_id
    assert state.viewport.show_class_names is True
    assert state.viewport.marker_opacity == 80
    assert state.tool.current_tool_mode == "pan_zoom"
    assert sum(button.isChecked() for button in dialog._backend_buttons.values()) == 1
    assert sum(button.isChecked() for button in dialog._palette_buttons.values()) == 1
    assert dialog.ui.onnxRadioButton.isChecked() == (key != "backend/engine")


def test_stub_choices_restore_and_reset_independently(preferences) -> None:
    state, dialog, saved = preferences
    dialog.ui.pytorchRadioButton.setChecked(True)
    dialog.ui.glasbeyDarkRadioButton.setChecked(True)
    reopened = SettingsDialog(tool_state=state.tool, viewport_state=state.viewport)
    assert reopened.ui.pytorchRadioButton.isChecked()
    assert reopened.ui.glasbeyDarkRadioButton.isChecked()
    assert len(saved) == 2
    reopened.ui.resetBackendButton.click()
    assert reopened.ui.onnxRadioButton.isChecked()
    assert reopened.ui.glasbeyDarkRadioButton.isChecked()
    reopened.ui.resetPaletteButton.click()
    assert reopened.ui.glasbeyRadioButton.isChecked()
    assert state.viewport.color_palette == "glasbey"
    assert saved[-2:] == [
        ("backend/engine", "onnx"),
        ("display/color_palette", "glasbey"),
    ]
    reopened.deleteLater()


def test_initial_values_and_navigation_do_not_save(preferences) -> None:
    state, dialog, saved = preferences
    ui = dialog.ui
    assert dialog.isModal()
    assert ui.showClassNamesCheckBox.isChecked()
    assert not ui.showAnnotationIdsCheckBox.isChecked()
    assert ui.markerOpacitySpinBox.value() == 80
    assert ui.bboxBorderWidthSpinBox.value() == 2.0
    assert ui.bboxBorderWidthSpinBox.minimum() == 0.5
    assert ui.bboxBorderWidthSpinBox.maximum() == 4.0
    assert ui.bboxBorderWidthSpinBox.singleStep() == 0.5
    assert ui.showMaskBordersCheckBox.isChecked()
    assert not ui.resetMaskBordersButton.isEnabled()
    assert ui.maskBorderWidthSpinBox.value() == 4.0
    assert ui.maskBorderWidthSpinBox.minimum() == 1.0
    assert ui.maskBorderWidthSpinBox.maximum() == 8.0
    assert ui.maskBorderWidthSpinBox.singleStep() == 0.5
    assert not ui.resetMaskBorderWidthButton.isEnabled()
    assert ui.markerOpacitySlider.maximum() == 99
    assert ui.brushSizeSpinBox.value() == ui.eraserSizeSpinBox.value() == 24
    assert ui.brushSizeSpinBox.minimum() == 1
    assert ui.brushSizeSpinBox.maximum() == 120
    root = ui.categoryTree.topLevelItem(0)
    ui.categoryTree.setCurrentItem(root.child(1))
    assert ui.settingsPages.currentWidget() is ui.toolsPage
    ui.categoryTree.setCurrentItem(root)
    assert ui.settingsPages.currentWidget() is ui.displayPage
    assert saved == []


def test_map_classes_button_is_disabled_without_classes(preferences) -> None:
    state, dialog, saved = preferences
    requests = []
    dialog.mapClassesToPaletteRequested.connect(lambda: requests.append(True))
    assert dialog.ui.mapClassesToPaletteButton.text() == "Map classes to palette"
    assert not dialog.ui.mapClassesToPaletteButton.isEnabled()
    assert not dialog.ui.mapClassesToPaletteButton.autoDefault()
    dialog.ui.mapClassesToPaletteButton.click()
    assert requests == []
    assert saved == []


def test_map_classes_button_emits_request_only_when_clicked(preferences) -> None:
    state, dialog, saved = preferences
    enabled_dialog = SettingsDialog(
        tool_state=state.tool,
        viewport_state=state.viewport,
        can_map_classes=True,
    )
    requests = []
    enabled_dialog.mapClassesToPaletteRequested.connect(
        lambda: requests.append(state.viewport.color_palette)
    )
    enabled_dialog.ui.glasbeyCoolRadioButton.setChecked(True)
    assert requests == []
    enabled_dialog.ui.mapClassesToPaletteButton.click()
    assert requests == ["glasbey-cool"]
    assert saved == [("display/color_palette", "glasbey-cool")]
    enabled_dialog.deleteLater()


@pytest.mark.parametrize(
    "control,method,value,key",
    [
        ("showClassNamesCheckBox", "setChecked", False, "display/show_class_names"),
        (
            "showAnnotationIdsCheckBox",
            "setChecked",
            True,
            "display/show_annotation_ids",
        ),
        ("showMaskBordersCheckBox", "setChecked", False, "display/show_mask_borders"),
        ("markerOpacitySlider", "setValue", 35, "display/marker_opacity"),
        ("markerOpacitySpinBox", "setValue", 42, "display/marker_opacity"),
        ("bboxBorderWidthSpinBox", "setValue", 0.5, "display/bbox_border_width"),
        ("bboxBorderWidthSpinBox", "setValue", 4.0, "display/bbox_border_width"),
        ("maskBorderWidthSpinBox", "setValue", 1.0, "display/mask_border_width"),
        ("maskBorderWidthSpinBox", "setValue", 8.0, "display/mask_border_width"),
        ("brushSizeSpinBox", "setValue", 120, "tools/brush_size"),
        ("eraserSizeSpinBox", "setValue", 1, "tools/eraser_size"),
    ],
)
def test_edits_save_once_immediately(preferences, control, method, value, key) -> None:
    state, dialog, saved = preferences
    getattr(getattr(dialog.ui, control), method)(value)
    assert saved == [(key, value)]
    if key == "display/marker_opacity":
        assert state.viewport.marker_opacity == value
        assert dialog.ui.markerOpacitySpinBox.value() == value
        assert dialog.ui.markerOpacitySlider.value() == value


def test_bbox_border_width_changes_sync_reset_and_reopen(preferences) -> None:
    state, dialog, saved = preferences
    state.viewport.bbox_border_width = 3.5
    assert dialog.ui.bboxBorderWidthSpinBox.value() == 3.5
    assert dialog.ui.resetBboxBorderWidthButton.isEnabled()
    reopened = SettingsDialog(tool_state=state.tool, viewport_state=state.viewport)
    assert reopened.ui.bboxBorderWidthSpinBox.value() == 3.5
    reopened.ui.resetBboxBorderWidthButton.click()
    assert state.viewport.bbox_border_width == 2.0
    assert dialog.ui.bboxBorderWidthSpinBox.value() == 2.0
    assert not reopened.ui.resetBboxBorderWidthButton.isEnabled()
    assert saved == [
        ("display/bbox_border_width", 3.5),
        ("display/bbox_border_width", 2.0),
    ]
    reopened.deleteLater()


def test_mask_border_width_changes_sync_reopen_and_reset(preferences) -> None:
    state, dialog, saved = preferences
    state.viewport.mask_border_width = 3.5
    assert dialog.ui.maskBorderWidthSpinBox.value() == 3.5
    reopened = SettingsDialog(tool_state=state.tool, viewport_state=state.viewport)
    assert reopened.ui.maskBorderWidthSpinBox.value() == 3.5
    reopened.ui.resetMaskBorderWidthButton.click()
    assert state.viewport.mask_border_width == 4.0
    assert dialog.ui.maskBorderWidthSpinBox.value() == 4.0
    assert saved == [
        ("display/mask_border_width", 3.5),
        ("display/mask_border_width", 4.0),
    ]
    reopened.deleteLater()


def test_mask_border_changes_sync_reopen_and_reset(preferences) -> None:
    state, dialog, saved = preferences
    state.viewport.show_mask_borders = False
    assert not dialog.ui.showMaskBordersCheckBox.isChecked()
    assert dialog.ui.resetMaskBordersButton.isEnabled()
    reopened = SettingsDialog(tool_state=state.tool, viewport_state=state.viewport)
    assert not reopened.ui.showMaskBordersCheckBox.isChecked()
    reopened.ui.resetMaskBordersButton.click()
    assert state.viewport.show_mask_borders
    assert dialog.ui.showMaskBordersCheckBox.isChecked()
    assert saved == [
        ("display/show_mask_borders", False),
        ("display/show_mask_borders", True),
    ]
    reopened.deleteLater()


def test_external_changes_sync_and_reopen_uses_live_state(preferences) -> None:
    state, dialog, saved = preferences
    state.viewport.show_class_names = False
    state.viewport.show_annotation_ids = True
    state.viewport.marker_opacity = 99
    state.tool.brush_size_px = 55
    state.tool.eraser_size_px = 70
    assert not dialog.ui.showClassNamesCheckBox.isChecked()
    assert dialog.ui.showAnnotationIdsCheckBox.isChecked()
    assert dialog.ui.markerOpacitySpinBox.value() == 99
    assert dialog.ui.brushSizeSpinBox.value() == 55
    assert dialog.ui.eraserSizeSpinBox.value() == 70
    assert len(saved) == 5
    dialog.reject()
    saved.clear()
    reopened = SettingsDialog(tool_state=state.tool, viewport_state=state.viewport)
    assert reopened.ui.markerOpacitySlider.value() == 99
    assert reopened.ui.brushSizeSpinBox.value() == 55
    assert saved == []
    reopened.deleteLater()


def test_reset_defaults_preserves_unrelated_preferences(preferences) -> None:
    state, dialog, saved = preferences
    state.viewport.show_class_names = False
    state.viewport.show_annotation_ids = True
    state.viewport.marker_opacity = 10
    state.tool.brush_size_px = 100
    state.tool.eraser_size_px = 90
    sam_model_id = state.sam.sam_model_id
    saved.clear()
    buttons = (
        dialog.ui.resetClassNamesButton,
        dialog.ui.resetAnnotationIdsButton,
        dialog.ui.resetOpacityButton,
        dialog.ui.resetBrushSizeButton,
        dialog.ui.resetEraserSizeButton,
    )
    for button in buttons:
        assert button.isEnabled()
        assert not button.icon().isNull()
        assert button.accessibleName()
        button.click()
        assert not button.isEnabled()
    assert saved == [
        ("display/show_class_names", True),
        ("display/show_annotation_ids", False),
        ("display/marker_opacity", 80),
        ("tools/brush_size", 24),
        ("tools/eraser_size", 24),
    ]
    assert state.sam.sam_model_id == sam_model_id


def test_deleting_dialog_disconnects_state_receivers(preferences) -> None:
    state, dialog, saved = preferences
    signal = SIGNAL("markerOpacityChanged(int)")
    initial_receivers = state.viewport.receivers(signal)
    for iteration in range(3):
        temporary = SettingsDialog(tool_state=state.tool, viewport_state=state.viewport)
        assert state.viewport.receivers(signal) == initial_receivers + 1
        temporary.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert state.viewport.receivers(signal) == initial_receivers
    state.viewport.marker_opacity = 20
    assert saved == [("display/marker_opacity", 20)]


@pytest.mark.parametrize("close_method", ["button", "escape", "window"])
def test_close_paths_keep_immediately_saved_changes(preferences, close_method) -> None:
    state, dialog, saved = preferences
    dialog.show()
    dialog.ui.markerOpacitySpinBox.setValue(30)
    if close_method == "button":
        dialog.ui.buttonBox.button(QDialogButtonBox.StandardButton.Close).click()
    elif close_method == "escape":
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
    else:
        dialog.close()
    assert not dialog.isVisible()
    assert state.viewport.marker_opacity == 30
    assert saved == [("display/marker_opacity", 30)]


def test_preferences_restore_from_isolated_settings_file(monkeypatch, tmp_path) -> None:
    from visverity.ui.main_window.main_window_controller import MainWindowController

    _app = QApplication.instance() or QApplication([])
    settings_path = str(tmp_path / "preferences.ini")
    monkeypatch.setattr(
        settings_module,
        "QSettings",
        lambda: QSettings(settings_path, QSettings.Format.IniFormat),
    )
    state = AppState()
    settings = SettingsController(pytorch_available=True)
    settings.wire_display_settings_bindings(state)
    dialog = SettingsDialog(
        tool_state=state.tool,
        viewport_state=state.viewport,
        settings_controller=settings,
    )
    dialog.ui.showClassNamesCheckBox.setChecked(False)
    dialog.ui.showAnnotationIdsCheckBox.setChecked(True)
    dialog.ui.markerOpacitySpinBox.setValue(45)
    dialog.ui.bboxBorderWidthSpinBox.setValue(3.5)
    dialog.ui.showMaskBordersCheckBox.setChecked(False)
    dialog.ui.maskBorderWidthSpinBox.setValue(2.5)
    dialog.ui.brushSizeSpinBox.setValue(60)
    dialog.ui.eraserSizeSpinBox.setValue(90)
    dialog.ui.pytorchRadioButton.setChecked(True)
    dialog.ui.glasbeyLightRadioButton.setChecked(True)
    dialog.close()

    restored_state = AppState()
    window = MainWindowController(restored_state)
    settings.restore_application_settings(window, restored_state)
    assert restored_state.viewport.show_class_names is False
    assert restored_state.viewport.show_annotation_ids is True
    assert restored_state.viewport.marker_opacity == 45
    assert restored_state.viewport.bbox_border_width == 3.5
    assert restored_state.viewport.show_mask_borders is False
    assert restored_state.viewport.mask_border_width == 2.5
    assert restored_state.tool.brush_size_px == 60
    assert restored_state.tool.eraser_size_px == 90
    assert SettingsController(pytorch_available=True).get_backend() == "torch"
    assert SettingsController().get_color_palette() == "glasbey-light"
    assert restored_state.viewport.color_palette == "glasbey-light"
    dialog.deleteLater()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("size", [(936, 380), (1056, 540)])
def test_resized_dialog_keeps_controls_visible(preferences, size) -> None:
    state, dialog, saved = preferences
    dialog.resize(*size)
    dialog.show()
    QApplication.processEvents()
    for category in range(2):
        dialog.ui.categoryTree.setCurrentItem(
            dialog.ui.categoryTree.topLevelItem(0).child(category)
        )
        QApplication.processEvents()
        assert dialog.ui.settingsPages.currentWidget().width() > 250
        controls = (
            [
                dialog.ui.markerOpacitySpinBox,
                dialog.ui.resetOpacityButton,
                dialog.ui.bboxBorderWidthSpinBox,
                dialog.ui.resetBboxBorderWidthButton,
                dialog.ui.maskBorderWidthSpinBox,
                dialog.ui.resetMaskBorderWidthButton,
            ]
            if category == 0
            else [dialog.ui.brushSizeSpinBox, dialog.ui.eraserSizeSpinBox]
        )
        for control in controls:
            assert control.isVisible()
            assert control.width() >= control.minimumSizeHint().width()
    assert saved == []
    dialog.close()


def test_palette_previews_show_every_color_without_gaps(preferences) -> None:
    state, dialog, saved = preferences
    assert len(dialog._palette_previews) == 5
    for palette_name, preview in dialog._palette_previews.items():
        image = preview.pixmap().toImage()
        ratio = preview.devicePixelRatioF()
        assert (image.width(), image.height()) == (
            round(512 * ratio),
            round(30 * ratio),
        )
        assert preview.size() == image.deviceIndependentSize().toSize()
        assert preview.accessibleName()
        for index, color_hex in enumerate(palette_colors(palette_name)):
            for height in range(image.height()):
                for offset in range(round(2 * ratio)):
                    assert (
                        image.pixelColor(round(index * 2 * ratio) + offset, height)
                        .name()
                        .upper()
                        == color_hex
                    )
    assert saved == []


def test_external_palette_changes_sync_without_duplicate_saves(preferences) -> None:
    state, dialog, saved = preferences
    state.viewport.color_palette = "glasbey-light"
    assert dialog.ui.glasbeyLightRadioButton.isChecked()
    assert dialog.ui.resetPaletteButton.isEnabled()
    assert saved == [("display/color_palette", "glasbey-light")]
    assert sum(button.isChecked() for button in dialog._palette_buttons.values()) == 1
    dialog.ui.resetPaletteButton.click()
    assert dialog.ui.glasbeyRadioButton.isChecked()
    assert not dialog.ui.resetPaletteButton.isEnabled()
    assert saved[-1] == ("display/color_palette", "glasbey")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_themed_previews_render_every_stripe_without_padding(
    preferences, theme
) -> None:
    state, dialog, saved = preferences
    app = QApplication.instance()
    previous_stylesheet = app.styleSheet()
    previous_palette = app.palette()
    try:
        app.setStyleSheet(qdarktheme.load_stylesheet(theme))
        app.setPalette(qdarktheme.load_palette(theme))
        dialog.resize(dialog.minimumSize())
        dialog.show()
        app.processEvents()
        assert dialog.ui.displayScrollArea.horizontalScrollBar().maximum() == 0
        for palette_name, preview in dialog._palette_previews.items():
            image = preview.grab().toImage()
            ratio = preview.devicePixelRatioF()
            assert preview.contentsRect() == preview.rect()
            for index, color_hex in enumerate(palette_colors(palette_name)):
                for height in (0, image.height() - 1):
                    for offset in range(round(2 * ratio)):
                        assert (
                            image.pixelColor(round(index * 2 * ratio) + offset, height)
                            .name()
                            .upper()
                            == color_hex
                        )
    finally:
        dialog.close()
        app.setStyleSheet(previous_stylesheet)
        app.setPalette(previous_palette)
