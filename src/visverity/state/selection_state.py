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
    selectedAnnotationKeysChanged = Signal(object)  # list[str]

    def __init__(
        self,
        selected_image_path: Path | None = None,
        selected_annotation_keys: list[str] = [],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._selected_image_path = selected_image_path
        self._selected_annotation_keys = selected_annotation_keys

    @property
    def selected_image_path(self) -> Path | None:
        return self._selected_image_path

    @selected_image_path.setter
    def selected_image_path(self, value: Path | None) -> None:
        if value == self._selected_image_path:
            return
        self._selected_image_path = value
        self.selectedImagePathChanged.emit(value)

    @property
    def selected_annotation_keys(self) -> list[str]:
        return self._selected_annotation_keys

    @selected_annotation_keys.setter
    def selected_annotation_keys(self, value: list[str]) -> None:
        if value == self._selected_annotation_keys:
            return
        self._selected_annotation_keys = value
        self.selectedAnnotationKeysChanged.emit(value)
       
