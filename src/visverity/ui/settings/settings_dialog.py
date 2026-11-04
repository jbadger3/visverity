from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QDialog, QStyle, QToolButton, QWidget

from visverity.annotation.shared.class_colors import palette_colors
from visverity.services.settings.settings_controller import SettingsController
from visverity.services.settings import settings_defaults as defaults
from visverity.state.tool_state import ToolState
from visverity.state.viewport_state import ViewportState
from visverity.ui.settings.ui_settings_dialog import Ui_SettingsDialog


class SettingsDialog(QDialog):
    mapClassesToPaletteRequested = Signal()

    def __init__(
        self,
        *,
        tool_state: ToolState,
        viewport_state: ViewportState,
        settings_controller: SettingsController | None = None,
        can_map_classes: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._tool_state = tool_state
        self._viewport_state = viewport_state
        self._settings_controller = settings_controller or SettingsController()
        self.ui = Ui_SettingsDialog()
        self.ui.setupUi(self)
        self.ui.mapClassesToPaletteButton.setEnabled(can_map_classes)
        self.ui.mapClassesToPaletteButton.clicked.connect(self.mapClassesToPaletteRequested.emit)
        self.ui.settingsSplitter.setStretchFactor(0, 0)
        self.ui.settingsSplitter.setStretchFactor(1, 1)
        self.ui.settingsSplitter.setSizes([190, 570])

        root = self.ui.categoryTree.topLevelItem(0)
        root.child(0).setData(0, Qt.ItemDataRole.UserRole, "displayPage")
        root.child(1).setData(0, Qt.ItemDataRole.UserRole, "toolsPage")
        self.ui.categoryTree.topLevelItem(1).setData(0, Qt.ItemDataRole.UserRole, "backendPage")
        self.ui.categoryTree.topLevelItem(2).child(0).setData(0, Qt.ItemDataRole.UserRole, "oxenUserPage")
        self.ui.categoryTree.expandAll()
        self.ui.categoryTree.currentItemChanged.connect(self._select_category)
        self.ui.categoryTree.setCurrentItem(root.child(0))

        reset_specs = (
            (self.ui.resetClassNamesButton, viewport_state, "show_class_names", defaults.SHOW_CLASS_NAMES, "class names"),
            (self.ui.resetAnnotationIdsButton, viewport_state, "show_annotation_ids", defaults.SHOW_ANNOTATION_IDS, "annotation IDs"),
            (self.ui.resetOpacityButton, viewport_state, "marker_opacity", defaults.MARKER_OPACITY, "marker opacity"),
            (self.ui.resetBboxBorderWidthButton, viewport_state, "bbox_border_width", defaults.BBOX_BORDER_WIDTH, "bounding-box border width"),
            (self.ui.resetMaskBordersButton, viewport_state, "show_mask_borders", defaults.SHOW_MASK_BORDERS, "mask borders"),
            (self.ui.resetMaskBorderWidthButton, viewport_state, "mask_border_width", defaults.MASK_BORDER_WIDTH, "mask border width"),
            (self.ui.resetBrushSizeButton, tool_state, "brush_size_px", defaults.BRUSH_SIZE, "brush size"),
            (self.ui.resetEraserSizeButton, tool_state, "eraser_size_px", defaults.ERASER_SIZE, "eraser size"),
        )
        for button, state, attribute, value, label in reset_specs:
            self._configure_reset_button(button, label, value)
            button.clicked.connect(
                lambda checked=False, state=state, attribute=attribute, value=value: setattr(state, attribute, value)
            )

        self._backend_buttons = {
            "ONNX": self.ui.onnxRadioButton,
            "PyTorch": self.ui.pytorchRadioButton,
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
                round(preview_width * ratio), round(preview_height * ratio),
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            image.setDevicePixelRatio(ratio)
            preview.setPixmap(QPixmap.fromImage(image))
            preview.setFixedSize(preview_width, preview_height)
            preview.setStyleSheet("padding: 0; border: 0; border-radius: 0;")
            preview.setAccessibleName(f"{self._palette_buttons[value].text()} color palette preview")
        self._configure_reset_button(
            self.ui.resetBackendButton, "backend", defaults.BACKEND,
        )
        self._configure_reset_button(
            self.ui.resetPaletteButton, "color palette", defaults.COLOR_PALETTE,
        )
        self._sync_backend()
        self._sync_palette()
        viewport_state.colorPaletteChanged.connect(self._sync_palette)
        for value, button in self._backend_buttons.items():
            button.toggled.connect(lambda checked, value=value: self._set_backend(value) if checked else None)
        for value, button in self._palette_buttons.items():
            button.toggled.connect(lambda checked, value=value: self._set_palette(value) if checked else None)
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

    def _configure_reset_button(self, button: QToolButton, label: str, value: object) -> None:
        button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DialogResetButton))
        text = f"Reset {label} to default ({value})"
        button.setToolTip(text)
        button.setAccessibleName(text)

    def _set_backend(self, value: str) -> None:
        self._settings_controller.set_backend(value)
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
            self.ui.categoryTree.setCurrentItem(item.child(0))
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
        self.ui.resetClassNamesButton.setEnabled(state.show_class_names != defaults.SHOW_CLASS_NAMES)
        self.ui.resetAnnotationIdsButton.setEnabled(state.show_annotation_ids != defaults.SHOW_ANNOTATION_IDS)
        self.ui.resetOpacityButton.setEnabled(state.marker_opacity != defaults.MARKER_OPACITY)
        self.ui.resetBboxBorderWidthButton.setEnabled(state.bbox_border_width != defaults.BBOX_BORDER_WIDTH)
        self.ui.resetMaskBordersButton.setEnabled(state.show_mask_borders != defaults.SHOW_MASK_BORDERS)
        self.ui.resetMaskBorderWidthButton.setEnabled(state.mask_border_width != defaults.MASK_BORDER_WIDTH)

    @Slot()
    def _sync_tools(self) -> None:
        state = self._tool_state
        with QSignalBlocker(self.ui.brushSizeSpinBox):
            self.ui.brushSizeSpinBox.setValue(state.brush_size_px)
        with QSignalBlocker(self.ui.eraserSizeSpinBox):
            self.ui.eraserSizeSpinBox.setValue(state.eraser_size_px)
        self.ui.resetBrushSizeButton.setEnabled(state.brush_size_px != defaults.BRUSH_SIZE)
        self.ui.resetEraserSizeButton.setEnabled(state.eraser_size_px != defaults.ERASER_SIZE)