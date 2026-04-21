"""Application runtime state for SimplyLabel."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from simplylabel.project import Project


@dataclass
class AppState:
    """Holds non-persistent runtime state for the application."""

    current_project: Project | None = None
    selected_image_path: Path | None = None
    selected_annotation_path: Path | None = None
    is_dirty: bool = False
