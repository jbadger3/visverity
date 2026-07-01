"""Project-domain state for Visverity."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from visverity.projects.project import Project


class ProjectState(QObject):
    """Persistent and project-scoped runtime state."""

    categoriesChanged = Signal(list)

    def __init__(
        self,
        current_project: Project | None = None,
        selected_annotation_path: Path | None = None,
        selected_image_info: dict[str, Any] | None = None,
        selected_image_annotations: list[dict[str, Any]] | None = None,
        annotation_visibility: dict[str, bool] | None = None,
        categories: list[dict[str, Any]] | None = None,
        category_visibility: dict[int, bool] | None = None,
        category_colors: dict[int, str] | None = None,
        is_dirty: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.current_project = current_project
        self.selected_annotation_path = selected_annotation_path
        self.selected_image_info = selected_image_info
        self.selected_image_annotations = list(selected_image_annotations or [])
        self.annotation_visibility = dict(annotation_visibility or {})
        self._categories: list[dict[str, Any]] = []
        self.categories = list(categories or [])
        self.category_visibility = dict(category_visibility or {})
        self.category_colors = dict(category_colors or {})
        self.is_dirty = bool(is_dirty)

    @property
    def categories(self) -> list[dict[str, Any]]:
        return self._categories

    @categories.setter
    def categories(self, value: list[dict[str, Any]] | None) -> None:
        normalized = list(value or [])
        if normalized == self._categories:
            return
        self._categories = normalized
        self.categoriesChanged.emit(list(normalized))
