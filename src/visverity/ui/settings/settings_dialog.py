from __future__ import annotations

from pathlib import Path
from datetime import datetime
from typing import cast
from PySide6.QtCore import QSignalBlocker, Qt, Signal, Slot, QUrl
from PySide6.QtGui import QColor, QImage, QPixmap, QDesktopServices, QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QStyle,
    QToolButton,
    QWidget,
    QFileDialog,
    QMessageBox,
    QRadioButton,
)

from visverity.inference.backend_ids import BackendId, ONNX_BACKEND_ID, TORCH_BACKEND_ID
from visverity.app_support.logging_runtime import get_logging_runtime
from visverity.app_support.diagnostics_export import (
    export_diagnostics,
    sanitize_support_text,
)
from visverity.services.runtime_jobs import BaseWorker, RuntimeJobsService
from visverity.annotation.shared.class_colors import palette_colors
from visverity.services.settings.settings_controller import SettingsController
from visverity.services.settings import settings_defaults as defaults
from visverity.state.tool_state import ToolState
from visverity.state.viewport_state import ViewportState
from visverity.ui.settings.ui_settings_dialog import Ui_SettingsDialog


class SettingsDialog(QDialog):
    mapClassesToPaletteRequested = Signal()

    def showEvent(self, event: QShowEvent) -> None:
        scroll = self.ui.displayScrollArea
        margins = self.ui.displayPageLayout.contentsMargins()
        self.ui.settingsPages.setMinimumWidth(
            self.ui.displayContents.minimumSizeHint().width()
            + scroll.verticalScrollBar().sizeHint().width()
            + 2 * scroll.frameWidth()
            + 2 * self.ui.settingsPages.frameWidth()
            + margins.left()
            + margins.right()
        )
        super().showEvent(event)

    def __init__(
        self,
        *,
        tool_state: ToolState,
        viewport_state: ViewportState,
        settings_controller: SettingsController | None = None,
        can_map_classes: bool = False,
        runtime_jobs: RuntimeJobsService | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._tool_state = tool_state
        self._viewport_state = viewport_state
        self._settings_controller = settings_controller or SettingsController()
        self._runtime_jobs = runtime_jobs
        self._exporting = False
        try:
            self._logging_runtime = get_logging_runtime()
        except RuntimeError:
            self._logging_runtime = None
        self.ui = Ui_SettingsDialog()
        self.ui.setupUi(self)
        self.ui.mapClassesToPaletteButton.setEnabled(can_map_classes)
        self.ui.mapClassesToPaletteButton.clicked.connect(
            self.mapClassesToPaletteRequested.emit
        )
        self.ui.settingsSplitter.setStretchFactor(0, 0)
        self.ui.settingsSplitter.setStretchFactor(1, 1)
        self.ui.settingsSplitter.setSizes([190, 570])

        root = self.ui.categoryTree.topLevelItem(0)
        backend = self.ui.categoryTree.topLevelItem(1)
        oxen = self.ui.categoryTree.topLevelItem(2)
        diagnostics = self.ui.categoryTree.topLevelItem(3)
        assert root is not None and backend is not None and oxen is not None
        assert diagnostics is not None
        display = root.child(0)
        tools = root.child(1)
        oxen_user = oxen.child(0)
        oxen_general = oxen.child(1)
        assert display is not None and tools is not None and oxen_user is not None
        assert oxen_general is not None
        display.setData(0, Qt.ItemDataRole.UserRole, "displayPage")
        tools.setData(0, Qt.ItemDataRole.UserRole, "toolsPage")
        backend.setData(0, Qt.ItemDataRole.UserRole, "backendPage")
        oxen_user.setData(0, Qt.ItemDataRole.UserRole, "oxenUserPage")
        oxen_general.setData(0, Qt.ItemDataRole.UserRole, "oxenGeneralPage")
        diagnostics.setData(0, Qt.ItemDataRole.UserRole, "diagnosticsPage")
        self.ui.categoryTree.expandAll()
        self.ui.categoryTree.currentItemChanged.connect(self._select_category)
        self.ui.categoryTree.setCurrentItem(display)

        reset_specs = (
            (
                self.ui.resetClassNamesButton,
                viewport_state,
                "show_class_names",
                defaults.SHOW_CLASS_NAMES,
                "class names",
            ),
            (
                self.ui.resetAnnotationIdsButton,
                viewport_state,
                "show_annotation_ids",
                defaults.SHOW_ANNOTATION_IDS,
                "annotation IDs",
            ),
            (
                self.ui.resetOpacityButton,
                viewport_state,
                "marker_opacity",
                defaults.MARKER_OPACITY,
                "marker opacity",
            ),
            (
                self.ui.resetBboxBorderWidthButton,
                viewport_state,
                "bbox_border_width",
                defaults.BBOX_BORDER_WIDTH,
                "bounding-box border width",
            ),
            (
                self.ui.resetMaskBordersButton,
                viewport_state,
                "show_mask_borders",
                defaults.SHOW_MASK_BORDERS,
                "mask borders",
            ),
            (
                self.ui.resetMaskBorderWidthButton,
                viewport_state,
                "mask_border_width",
                defaults.MASK_BORDER_WIDTH,
                "mask border width",
            ),
            (
                self.ui.resetBrushSizeButton,
                tool_state,
                "brush_size_px",
                defaults.BRUSH_SIZE,
                "brush size",
            ),
            (
                self.ui.resetEraserSizeButton,
                tool_state,
                "eraser_size_px",
                defaults.ERASER_SIZE,
                "eraser size",
            ),
        )
        for button, state, attribute, value, label in reset_specs:
            self._configure_reset_button(button, label, value)
            button.clicked.connect(
                lambda checked=False, state=state, attribute=attribute, value=value: (
                    setattr(state, attribute, value)
                )
            )

        self._backend_buttons: dict[BackendId, QRadioButton] = {
            ONNX_BACKEND_ID: self.ui.onnxRadioButton,
            TORCH_BACKEND_ID: self.ui.pytorchRadioButton,
        }
        self._palette_buttons = {
            "glasbey": self.ui.glasbeyRadioButton,
            "glasbey-cool": self.ui.glasbeyCoolRadioButton,
            "glasbey-warm": self.ui.glasbeyWarmRadioButton,
            "glasbey-dark": self.ui.glasbeyDarkRadioButton,
            "glasbey-light": self.ui.glasbeyLightRadioButton,
        }
        self._palette_previews = {
            "glasbey": self.ui.glasbeyPreview,
            "glasbey-cool": self.ui.glasbeyCoolPreview,
            "glasbey-warm": self.ui.glasbeyWarmPreview,
            "glasbey-dark": self.ui.glasbeyDarkPreview,
            "glasbey-light": self.ui.glasbeyLightPreview,
        }
        for value, preview in self._palette_previews.items():
            colors = palette_colors(value)
            image = QImage(len(colors), 1, QImage.Format.Format_RGB32)
            for index, color in enumerate(colors):
                image.setPixelColor(index, 0, QColor(color))
            ratio = self.devicePixelRatioF()
            preview_width = len(colors) * 2
            preview_height = 30
            image = image.scaled(
                round(preview_width * ratio),
                round(preview_height * ratio),
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            image.setDevicePixelRatio(ratio)
            preview.setPixmap(QPixmap.fromImage(image))
            preview.setFixedSize(preview_width, preview_height)
            preview.setStyleSheet("padding: 0; border: 0; border-radius: 0;")
            preview.setAccessibleName(
                f"{self._palette_buttons[value].text()} color palette preview"
            )
        self._configure_reset_button(
            self.ui.resetBackendButton,
            "backend",
            defaults.BACKEND,
        )
        self._configure_reset_button(
            self.ui.resetPaletteButton,
            "color palette",
            defaults.COLOR_PALETTE,
        )
        self._sync_backend()
        self._sync_palette()
        viewport_state.colorPaletteChanged.connect(self._sync_palette)
        for backend_id, button in self._backend_buttons.items():
            button.toggled.connect(
                lambda checked, backend_id=backend_id: (
                    self._set_backend(cast(BackendId, backend_id)) if checked else None
                )
            )
        for value, button in self._palette_buttons.items():
            button.toggled.connect(
                lambda checked, value=value: (
                    self._set_palette(value) if checked else None
                )
            )
        self.ui.resetBackendButton.clicked.connect(
            lambda: self._set_backend(defaults.BACKEND)
        )
        self.ui.resetPaletteButton.clicked.connect(
            lambda: self._set_palette(defaults.COLOR_PALETTE)
        )
        self._sync_display()
        self._sync_tools()
        self.ui.showClassNamesCheckBox.toggled.connect(self._set_class_names)
        self.ui.showAnnotationIdsCheckBox.toggled.connect(self._set_annotation_ids)
        self.ui.showMaskBordersCheckBox.toggled.connect(self._set_mask_borders)
        self.ui.markerOpacitySlider.valueChanged.connect(self._set_opacity)
        self.ui.markerOpacitySpinBox.valueChanged.connect(self._set_opacity)
        self.ui.bboxBorderWidthSpinBox.valueChanged.connect(self._set_bbox_border_width)
        self.ui.maskBorderWidthSpinBox.valueChanged.connect(self._set_mask_border_width)
        self.ui.brushSizeSpinBox.valueChanged.connect(self._set_brush_size)
        self.ui.eraserSizeSpinBox.valueChanged.connect(self._set_eraser_size)
        viewport_state.showClassNamesChanged.connect(self._sync_display)
        viewport_state.showAnnotationIdsChanged.connect(self._sync_display)
        viewport_state.showMaskBordersChanged.connect(self._sync_display)
        viewport_state.markerOpacityChanged.connect(self._sync_display)
        viewport_state.bboxBorderWidthChanged.connect(self._sync_display)
        viewport_state.maskBorderWidthChanged.connect(self._sync_display)
        tool_state.brushSizeChanged.connect(self._sync_tools)
        tool_state.eraserSizeChanged.connect(self._sync_tools)
        self.ui.buttonBox.rejected.connect(self.reject)
        self._configure_reset_button(
            self.ui.resetVersionNewDatasetsUsingOxenButton,
            "versioning new datasets using Oxen",
            defaults.VERSION_NEW_DATASETS_USING_OXEN,
        )
        version_new_datasets = (
            self._settings_controller.get_version_new_datasets_using_oxen()
        )
        self.ui.versionNewDatasetsUsingOxenCheckBox.setChecked(version_new_datasets)
        self.ui.resetVersionNewDatasetsUsingOxenButton.setEnabled(
            version_new_datasets != defaults.VERSION_NEW_DATASETS_USING_OXEN
        )
        self.ui.versionNewDatasetsUsingOxenCheckBox.toggled.connect(
            self._set_version_new_datasets_using_oxen
        )
        self.ui.resetVersionNewDatasetsUsingOxenButton.clicked.connect(
            lambda: self.ui.versionNewDatasetsUsingOxenCheckBox.setChecked(
                defaults.VERSION_NEW_DATASETS_USING_OXEN
            )
        )
        self._configure_reset_button(
            self.ui.resetDebugLoggingButton, "debug logging", defaults.DEBUG_LOGGING
        )
        debug_enabled = (
            self._logging_runtime.level == "DEBUG"
            if self._logging_runtime is not None
            else self._settings_controller.get_debug_logging()
        )
        self.ui.debugLoggingCheckBox.setChecked(debug_enabled)
        self.ui.resetDebugLoggingButton.setEnabled(
            debug_enabled != defaults.DEBUG_LOGGING
        )
        self.ui.debugLoggingCheckBox.toggled.connect(self._set_debug_logging)
        self.ui.resetDebugLoggingButton.clicked.connect(
            lambda: self.ui.debugLoggingCheckBox.setChecked(defaults.DEBUG_LOGGING)
        )
        self.ui.includeCrashTracesCheckBox.setChecked(
            defaults.DIAGNOSTICS_INCLUDE_CRASHES
        )
        self.ui.openLogsButton.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon)
        )
        self.ui.exportDiagnosticsButton.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton)
        )
        self.ui.openLogsButton.setEnabled(self._logging_runtime is not None)
        self.ui.exportDiagnosticsButton.setEnabled(
            self._logging_runtime is not None and runtime_jobs is not None
        )
        self.ui.includeCrashTracesCheckBox.setEnabled(
            self.ui.exportDiagnosticsButton.isEnabled()
        )
        self.ui.openLogsButton.clicked.connect(self._open_logs)
        self.ui.exportDiagnosticsButton.clicked.connect(self._export_diagnostics)

    @Slot(bool)
    def _set_version_new_datasets_using_oxen(self, enabled: bool) -> None:
        self._settings_controller.set_version_new_datasets_using_oxen(enabled)
        self.ui.resetVersionNewDatasetsUsingOxenButton.setEnabled(
            enabled != defaults.VERSION_NEW_DATASETS_USING_OXEN
        )

    @Slot(bool)
    def _set_debug_logging(self, enabled: bool) -> None:
        self._settings_controller.set_debug_logging(enabled)
        self.ui.resetDebugLoggingButton.setEnabled(enabled != defaults.DEBUG_LOGGING)

    @Slot()
    def _open_logs(self) -> None:
        if self._logging_runtime is None:
            return
        directory = self._logging_runtime.config.log_dir
        try:
            directory.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory))):
                raise OSError("Could not open the logs folder")
        except OSError as exc:
            QMessageBox.warning(self, "Unable to Open Logs", str(exc))

    @Slot()
    def _export_diagnostics(self) -> None:
        runtime = self._logging_runtime
        jobs = self._runtime_jobs
        if runtime is None or jobs is None or self._exporting:
            return
        filename, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export Diagnostics",
            f"VisVerity-diagnostics-{datetime.now():%Y%m%d-%H%M%S}.zip",
            "ZIP archives (*.zip)",
        )
        if not filename:
            return
        include_crashes = self.ui.includeCrashTracesCheckBox.isChecked()
        if (
            include_crashes
            and QMessageBox.question(
                self,
                "Include Crash Traces",
                "Include sanitized native stack traces? Review the archive before sharing.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        destination = Path(filename)
        if destination.suffix.lower() != ".zip":
            destination = destination.with_suffix(".zip")
            if (
                destination.exists()
                and QMessageBox.question(
                    self,
                    "Replace Diagnostics Archive",
                    "Replace the existing diagnostics archive?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
        worker = BaseWorker(
            cancelable=False,
            task=lambda _progress: {
                "path": str(
                    export_diagnostics(
                        runtime, destination, include_crashes=include_crashes
                    )
                ),
            },
        )
        self._set_exporting(True)
        self.ui.diagnosticsStatusLabel.setText("Exporting...")
        try:
            jobs.submit_worker(
                worker=worker,
                category="diagnostics_export",
                on_finished=self._export_finished,
                on_failed=self._export_failed,
            )
        except Exception as exc:
            self._export_failed(str(exc))

    def _set_exporting(self, active: bool) -> None:
        self._exporting = active
        self.ui.exportDiagnosticsButton.setEnabled(not active)
        self.ui.includeCrashTracesCheckBox.setEnabled(not active)
        self.ui.buttonBox.setEnabled(not active)

    def _export_finished(self, payload: dict) -> None:
        self._set_exporting(False)
        self.ui.diagnosticsStatusLabel.setText(f"Exported {Path(payload['path']).name}")

    def _export_failed(self, message: str) -> None:
        self._set_exporting(False)
        self.ui.diagnosticsStatusLabel.setText("Export failed")
        QMessageBox.warning(
            self, "Unable to Export Diagnostics", sanitize_support_text(message)
        )

    def reject(self) -> None:
        if not self._exporting:
            super().reject()

    def closeEvent(self, event) -> None:
        if self._exporting:
            event.ignore()
        else:
            super().closeEvent(event)

    def _configure_reset_button(
        self, button: QToolButton, label: str, value: object
    ) -> None:
        button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogResetButton)
        )
        text = f"Reset {label} to default ({value})"
        button.setToolTip(text)
        button.setAccessibleName(text)

    def _set_backend(self, value: BackendId) -> None:
        try:
            self._settings_controller.set_backend(value)
        except PermissionError as exc:
            QMessageBox.information(self, "VisVerity Pro", str(exc))
        self._sync_backend()

    def _set_palette(self, value: str) -> None:
        self._viewport_state.color_palette = value

    def _sync_backend(self) -> None:
        backend = self._settings_controller.get_backend()
        for value, button in self._backend_buttons.items():
            with QSignalBlocker(button):
                button.setChecked(value == backend)
        self.ui.resetBackendButton.setEnabled(backend != defaults.BACKEND)

    @Slot()
    def _sync_palette(self) -> None:
        palette = self._viewport_state.color_palette
        for value, button in self._palette_buttons.items():
            with QSignalBlocker(button):
                button.setChecked(value == palette)
        self.ui.resetPaletteButton.setEnabled(palette != defaults.COLOR_PALETTE)

    @Slot()
    def _select_category(self) -> None:
        item = self.ui.categoryTree.currentItem()
        if item is None:
            return
        if item.childCount():
            child = item.child(0)
            if child is not None:
                self.ui.categoryTree.setCurrentItem(child)
            return
        page = self.findChild(QWidget, item.data(0, Qt.ItemDataRole.UserRole))
        if page is not None:
            self.ui.settingsPages.setCurrentWidget(page)

    @Slot(bool)
    def _set_class_names(self, value: bool) -> None:
        self._viewport_state.show_class_names = value

    @Slot(bool)
    def _set_annotation_ids(self, value: bool) -> None:
        self._viewport_state.show_annotation_ids = value

    @Slot(int)
    def _set_opacity(self, value: int) -> None:
        self._viewport_state.marker_opacity = value

    @Slot(bool)
    def _set_mask_borders(self, value: bool) -> None:
        self._viewport_state.show_mask_borders = value

    @Slot(float)
    def _set_bbox_border_width(self, value: float) -> None:
        self._viewport_state.bbox_border_width = value

    @Slot(float)
    def _set_mask_border_width(self, value: float) -> None:
        self._viewport_state.mask_border_width = value

    @Slot(int)
    def _set_brush_size(self, value: int) -> None:
        self._tool_state.brush_size_px = value

    @Slot(int)
    def _set_eraser_size(self, value: int) -> None:
        self._tool_state.eraser_size_px = value

    @Slot()
    def _sync_display(self) -> None:
        state = self._viewport_state
        with QSignalBlocker(self.ui.showClassNamesCheckBox):
            self.ui.showClassNamesCheckBox.setChecked(state.show_class_names)
        with QSignalBlocker(self.ui.showAnnotationIdsCheckBox):
            self.ui.showAnnotationIdsCheckBox.setChecked(state.show_annotation_ids)
        with QSignalBlocker(self.ui.showMaskBordersCheckBox):
            self.ui.showMaskBordersCheckBox.setChecked(state.show_mask_borders)
        with QSignalBlocker(self.ui.markerOpacitySlider):
            self.ui.markerOpacitySlider.setValue(state.marker_opacity)
        with QSignalBlocker(self.ui.markerOpacitySpinBox):
            self.ui.markerOpacitySpinBox.setValue(state.marker_opacity)
        with QSignalBlocker(self.ui.bboxBorderWidthSpinBox):
            self.ui.bboxBorderWidthSpinBox.setValue(state.bbox_border_width)
        with QSignalBlocker(self.ui.maskBorderWidthSpinBox):
            self.ui.maskBorderWidthSpinBox.setValue(state.mask_border_width)
        self.ui.resetClassNamesButton.setEnabled(
            state.show_class_names != defaults.SHOW_CLASS_NAMES
        )
        self.ui.resetAnnotationIdsButton.setEnabled(
            state.show_annotation_ids != defaults.SHOW_ANNOTATION_IDS
        )
        self.ui.resetOpacityButton.setEnabled(
            state.marker_opacity != defaults.MARKER_OPACITY
        )
        self.ui.resetBboxBorderWidthButton.setEnabled(
            state.bbox_border_width != defaults.BBOX_BORDER_WIDTH
        )
        self.ui.resetMaskBordersButton.setEnabled(
            state.show_mask_borders != defaults.SHOW_MASK_BORDERS
        )
        self.ui.resetMaskBorderWidthButton.setEnabled(
            state.mask_border_width != defaults.MASK_BORDER_WIDTH
        )

    @Slot()
    def _sync_tools(self) -> None:
        state = self._tool_state
        with QSignalBlocker(self.ui.brushSizeSpinBox):
            self.ui.brushSizeSpinBox.setValue(state.brush_size_px)
        with QSignalBlocker(self.ui.eraserSizeSpinBox):
            self.ui.eraserSizeSpinBox.setValue(state.eraser_size_px)
        self.ui.resetBrushSizeButton.setEnabled(
            state.brush_size_px != defaults.BRUSH_SIZE
        )
        self.ui.resetEraserSizeButton.setEnabled(
            state.eraser_size_px != defaults.ERASER_SIZE
        )
