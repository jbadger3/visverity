"""Application runtime state for Visverity."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from visverity.state import ProjectState, SAMState, SelectionState, ToolState, ViewportState


@dataclass
class AppState:
    """Holds runtime state for the application."""

    project: ProjectState = field(default_factory=ProjectState)
    tool: ToolState = field(default_factory=ToolState)
    sam: SAMState = field(default_factory=SAMState)
    selection: SelectionState = field(default_factory=SelectionState)
    viewport: ViewportState = field(default_factory=ViewportState)

    # Selection compatibility properties (forward to reactive SelectionState)
    @property
    def selected_image_path(self) -> Path | None:
        return self.selection.selected_image_path

    @selected_image_path.setter
    def selected_image_path(self, value: Path | None) -> None:
        self.selection.selected_image_path = value

    @property
    def selected_annotation_key(self) -> str | None:
        return self.selection.selected_annotation_key

    @selected_annotation_key.setter
    def selected_annotation_key(self, value: str | None) -> None:
        self.selection.selected_annotation_key = value

    # Tool compatibility properties
    @property
    def current_tool_mode(self) -> str:
        return self.tool.current_tool_mode

    @current_tool_mode.setter
    def current_tool_mode(self, value: str) -> None:
        self.tool.current_tool_mode = str(value)

    @property
    def brush_size_px(self) -> int:
        return self.tool.brush_size_px

    @brush_size_px.setter
    def brush_size_px(self, value: int) -> None:
        self.tool.brush_size_px = int(value)

    @property
    def eraser_size_px(self) -> int:
        return self.tool.eraser_size_px

    @eraser_size_px.setter
    def eraser_size_px(self, value: int) -> None:
        self.tool.eraser_size_px = int(value)

    # SAM compatibility properties
    @property
    def sam_model(self) -> str:
        return self.sam.sam_model

    @sam_model.setter
    def sam_model(self, value: str) -> None:
        self.sam.sam_model = str(value)

    @property
    def sam_input_mode(self) -> str:
        return self.sam.sam_input_mode

    @sam_input_mode.setter
    def sam_input_mode(self, value: str) -> None:
        self.sam.sam_input_mode = str(value)

    @property
    def sam_point_label(self) -> str:
        return self.sam.sam_point_label

    @sam_point_label.setter
    def sam_point_label(self, value: str) -> None:
        self.sam.sam_point_label = str(value)

    @property
    def sam_point_prompts(self) -> list[tuple[float, float, str]]:
        return self.sam.sam_point_prompts

    @sam_point_prompts.setter
    def sam_point_prompts(self, value: list[tuple[float, float, str]] | None) -> None:
        self.sam.sam_point_prompts = list(value or [])

    @property
    def sam_box_prompt(self) -> tuple[float, float, float, float] | None:
        return self.sam.sam_box_prompt

    @sam_box_prompt.setter
    def sam_box_prompt(self, value: tuple[float, float, float, float] | None) -> None:
        self.sam.sam_box_prompt = value

    @property
    def sam_current_mask(self) -> Any | None:
        return self.sam.sam_current_mask

    @sam_current_mask.setter
    def sam_current_mask(self, value: Any | None) -> None:
        self.sam.sam_current_mask = value

    @property
    def sam_current_score(self) -> float | None:
        return self.sam.sam_current_score

    @sam_current_score.setter
    def sam_current_score(self, value: float | None) -> None:
        self.sam.sam_current_score = value

    @property
    def sam_prompt(self) -> str:
        return self.sam.sam_prompt

    @sam_prompt.setter
    def sam_prompt(self, value: str) -> None:
        self.sam.sam_prompt = str(value)

    # Viewport compatibility properties
    @property
    def show_category_names(self) -> bool:
        return self.viewport.show_category_names

    @show_category_names.setter
    def show_category_names(self, value: bool) -> None:
        self.viewport.show_category_names = value

    @property
    def show_annotation_ids(self) -> bool:
        return self.viewport.show_annotation_ids

    @show_annotation_ids.setter
    def show_annotation_ids(self, value: bool) -> None:
        self.viewport.show_annotation_ids = value

    @property
    def marker_opacity(self) -> int:
        return self.viewport.marker_opacity

    @marker_opacity.setter
    def marker_opacity(self, value: int) -> None:
        self.viewport.marker_opacity = int(value)