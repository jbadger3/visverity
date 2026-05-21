"""Application runtime state for Visverity."""

from __future__ import annotations

from dataclasses import dataclass, field

from visverity.state import ProjectState, SAMState, SelectionState, ToolState, ViewportState


@dataclass
class AppState:
    """Holds runtime state for the application."""

    project: ProjectState = field(default_factory=ProjectState)
    tool: ToolState = field(default_factory=ToolState)
    sam: SAMState = field(default_factory=SAMState)
    selection: SelectionState = field(default_factory=SelectionState)
    viewport: ViewportState = field(default_factory=ViewportState)