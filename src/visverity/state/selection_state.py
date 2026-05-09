"""Selection state for the current image and annotation."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

if TYPE_CHECKING:
    pass


class SelectionState(QObject):
    """Reactive selection state with Qt signals for state changes."""

    selectedImagePathChanged = Signal(object)  # Path | None
    selectedAnnotationKeyChanged = Signal(object)  # str | None
    changed = Signal(str)

    def __init__(
        self,
        selected_image_path: Path | None = None,
        selected_annotation_key: str | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._selected_image_path = selected_image_path
        self._selected_annotation_key = selected_annotation_key

    @property
    def selected_image_path(self) -> Path | None:
        return self._selected_image_path

    @selected_image_path.setter
    def selected_image_path(self, value: Path | None) -> None:
        if value == self._selected_image_path:
            return
        self._selected_image_path = value
        self.selectedImagePathChanged.emit(value)
        self.changed.emit("selected_image_path")

    @property
    def selected_annotation_key(self) -> str | None:
        return self._selected_annotation_key

    @selected_annotation_key.setter
    def selected_annotation_key(self, value: str | None) -> None:
        if value == self._selected_annotation_key:
            return
        self._selected_annotation_key = value
        self.selectedAnnotationKeyChanged.emit(value)
        self.changed.emit("selected_annotation_key")
