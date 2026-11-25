"""Viewport and display preference state for Visverity."""

from __future__ import annotations

from math import isfinite

from PySide6.QtCore import QObject, Signal

from visverity.services.settings.settings_defaults import (
    BBOX_BORDER_WIDTH,
    BBOX_BORDER_WIDTH_MIN,
    BBOX_BORDER_WIDTH_MAX,
    COLOR_PALETTE,
    COLOR_PALETTES,
    MARKER_OPACITY,
    SHOW_ANNOTATION_IDS,
    SHOW_CLASS_NAMES,
    SHOW_MASK_BORDERS,
    MASK_BORDER_WIDTH,
    MASK_BORDER_WIDTH_MIN,
    MASK_BORDER_WIDTH_MAX,
)


class ViewportState(QObject):
    """Reactive viewport/display preference state with Qt signals."""

    showClassNamesChanged = Signal(bool)
    showAnnotationIdsChanged = Signal(bool)
    markerOpacityChanged = Signal(int)
    colorPaletteChanged = Signal(str)
    bboxBorderWidthChanged = Signal(float)
    showMaskBordersChanged = Signal(bool)
    maskBorderWidthChanged = Signal(float)
    changed = Signal(str)

    def __init__(
        self,
        show_class_names: bool = SHOW_CLASS_NAMES,
        show_annotation_ids: bool = SHOW_ANNOTATION_IDS,
        marker_opacity: int = MARKER_OPACITY,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._show_class_names = bool(show_class_names)
        self._show_annotation_ids = bool(show_annotation_ids)
        self._marker_opacity = int(marker_opacity)
        self._color_palette = COLOR_PALETTE
        self._bbox_border_width = BBOX_BORDER_WIDTH
        self._show_mask_borders = SHOW_MASK_BORDERS
        self._mask_border_width = MASK_BORDER_WIDTH

    @property
    def mask_border_width(self) -> float:
        return self._mask_border_width

    @mask_border_width.setter
    def mask_border_width(self, value: float) -> None:
        normalized = float(value)
        if not isfinite(normalized):
            raise ValueError("Mask border width must be finite")
        normalized = max(MASK_BORDER_WIDTH_MIN, min(MASK_BORDER_WIDTH_MAX, normalized))
        if normalized == self._mask_border_width:
            return
        self._mask_border_width = normalized
        self.maskBorderWidthChanged.emit(normalized)
        self.changed.emit("mask_border_width")

    @property
    def show_mask_borders(self) -> bool:
        return self._show_mask_borders

    @show_mask_borders.setter
    def show_mask_borders(self, value: bool) -> None:
        normalized = bool(value)
        if normalized == self._show_mask_borders:
            return
        self._show_mask_borders = normalized
        self.showMaskBordersChanged.emit(normalized)
        self.changed.emit("show_mask_borders")

    @property
    def bbox_border_width(self) -> float:
        return self._bbox_border_width

    @bbox_border_width.setter
    def bbox_border_width(self, value: float) -> None:
        normalized = float(value)
        if not isfinite(normalized):
            raise ValueError("Bounding-box border width must be finite")
        normalized = max(BBOX_BORDER_WIDTH_MIN, min(BBOX_BORDER_WIDTH_MAX, normalized))
        if normalized == self._bbox_border_width:
            return
        self._bbox_border_width = normalized
        self.bboxBorderWidthChanged.emit(normalized)
        self.changed.emit("bbox_border_width")

    @property
    def color_palette(self) -> str:
        return self._color_palette

    @color_palette.setter
    def color_palette(self, value: str) -> None:
        if value not in COLOR_PALETTES:
            raise ValueError(f"Unsupported color palette: {value}")
        if value == self._color_palette:
            return
        self._color_palette = value
        self.colorPaletteChanged.emit(value)
        self.changed.emit("color_palette")

    @property
    def show_class_names(self) -> bool:
        """Whether to display class names on annotations."""
        return self._show_class_names

    @show_class_names.setter
    def show_class_names(self, value: bool) -> None:
        normalized = bool(value)
        if normalized == self._show_class_names:
            return
        self._show_class_names = normalized
        self.showClassNamesChanged.emit(normalized)
        self.changed.emit("show_class_names")

    @property
    def show_annotation_ids(self) -> bool:
        """Whether to display annotation IDs on annotations."""
        return self._show_annotation_ids

    @show_annotation_ids.setter
    def show_annotation_ids(self, value: bool) -> None:
        normalized = bool(value)
        if normalized == self._show_annotation_ids:
            return
        self._show_annotation_ids = normalized
        self.showAnnotationIdsChanged.emit(normalized)
        self.changed.emit("show_annotation_ids")

    @property
    def marker_opacity(self) -> int:
        """Opacity level for annotation markers (0-100)."""
        return self._marker_opacity

    @marker_opacity.setter
    def marker_opacity(self, value: int) -> None:
        normalized = int(value)
        if normalized == self._marker_opacity:
            return
        self._marker_opacity = normalized
        self.markerOpacityChanged.emit(normalized)
        self.changed.emit("marker_opacity")
