"""Viewport and display preference state for Visverity."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class ViewportState(QObject):
    """Reactive viewport/display preference state with Qt signals."""

    showCategoryNamesChanged = Signal(bool)
    showAnnotationIdsChanged = Signal(bool)
    markerOpacityChanged = Signal(int)
    changed = Signal(str)

    def __init__(
        self,
        show_category_names: bool = True,
        show_annotation_ids: bool = False,
        marker_opacity: int = 80,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._show_category_names = bool(show_category_names)
        self._show_annotation_ids = bool(show_annotation_ids)
        self._marker_opacity = int(marker_opacity)

    @property
    def show_category_names(self) -> bool:
        """Whether to display category names on annotations."""
        return self._show_category_names

    @show_category_names.setter
    def show_category_names(self, value: bool) -> None:
        normalized = bool(value)
        if normalized == self._show_category_names:
            return
        self._show_category_names = normalized
        self.showCategoryNamesChanged.emit(normalized)
        self.changed.emit("show_category_names")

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
