"""Application runtime state for Visverity."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from visverity.project import Project


@dataclass
class AppState:
    """Holds non-persistent runtime state for the application."""

    current_project: Project | None = None
    selected_image_path: Path | None = None
    selected_annotation_path: Path | None = None
    selected_image_info: dict[str, Any] | None = None
    selected_image_annotations: list[dict[str, Any]] | None = None
    selected_annotation_key: str | None = None
    annotation_visibility: dict[str, bool] | None = None
    annotation_render_entries: list[dict[str, Any]] | None = None
    annotation_render_index_by_key: dict[str, int] | None = None
    categories: list[dict[str, Any]] | None = None
    category_visibility: dict[int, bool] | None = None
    category_colors: dict[int, str] | None = None
    modality_visibility: dict[str, bool] | None = None
    current_tool_mode: str = "pan_zoom"
    brush_size_px: int = 24
    eraser_size_px: int = 24
    sam_model: str = "No model selected"
    sam_input_mode: str = "point"
    sam_point_label: str = "pos"
    sam_point_prompts: list[tuple[float, float, str]] | None = None
    sam_box_prompt: tuple[float, float, float, float] | None = None
    sam_current_mask: Any | None = None
    sam_current_score: float | None = None
    sam_prompt: str = ""
    is_dirty: bool = False
