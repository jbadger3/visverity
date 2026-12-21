"""Project-domain state for Visverity."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from visverity.annotation.types import Annotation
from visverity.projects.index_models import MediaRecord
from visverity.projects.project import Project


class ProjectState(QObject):
    """Persistent and project-scoped runtime state."""

    classesChanged = Signal(list)
    operationActiveChanged = Signal(bool)

    def __init__(
        self,
        current_project: Project | None = None,
        selected_annotation_path: Path | None = None,
        selected_image_info: MediaRecord | None = None,
        selected_image_annotations: list[Annotation] | None = None,
        annotation_visibility: dict[str, bool] | None = None,
        classes: list[dict[str, Any]] | None = None,
        class_visibility: dict[int, bool] | None = None,
        class_colors: dict[int, str] | None = None,
        is_dirty: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.current_project = current_project
        self.selected_annotation_path = selected_annotation_path
        self.selected_image_info = selected_image_info
        self.selected_image_annotations = list(selected_image_annotations or [])
        self.annotation_visibility = dict(annotation_visibility or {})
        self.show_archived_annotations = False
        self._classes: list[dict[str, Any]] = []
        self.classes = list(classes or [])
        self.class_visibility = dict(class_visibility or {})
        self.class_colors = dict(class_colors or {})
        self.is_dirty = bool(is_dirty)
        self._operation_active = False

    @property
    def operation_active(self) -> bool:
        """Whether a project-wide operation currently restricts access."""
        return self._operation_active

    @operation_active.setter
    def operation_active(self, value: bool) -> None:
        active = bool(value)
        if active == self._operation_active:
            return
        self._operation_active = active
        self.operationActiveChanged.emit(active)

    @property
    def classes(self) -> list[dict[str, Any]]:
        return self._classes

    @classes.setter
    def classes(self, value: list[dict[str, Any]] | None) -> None:
        normalized = list(value or [])
        if normalized == self._classes:
            return
        self._classes = normalized
        self.classesChanged.emit(list(normalized))
