"""Project-domain state for Visverity."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from visverity.projects.project import Project


@dataclass
class ProjectState:
    """Persistent and project-scoped runtime state."""

    current_project: Project | None = None
    selected_annotation_path: Path | None = None
    selected_image_info: dict[str, Any] | None = None
    selected_image_annotations: list[dict[str, Any]] = field(default_factory=list)
    annotation_visibility: dict[str, bool] = field(default_factory=dict)
    annotation_render_entries: list[dict[str, Any]] | None = None
    annotation_render_index_by_key: dict[str, int] | None = None
    categories: list[dict[str, Any]] = field(default_factory=list)
    category_visibility: dict[int, bool] = field(default_factory=dict)
    category_colors: dict[int, str] = field(default_factory=dict)
    modality_visibility: dict[str, bool] = field(default_factory=dict)
    is_dirty: bool = False
