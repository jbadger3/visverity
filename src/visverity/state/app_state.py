"""Application runtime state for Visverity."""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QObject

from visverity.state import ProjectState, SAMState, SelectionState, ToolState, ViewportState


@dataclass
class AppState(QObject):
    """ A singleton that holds the runtime state for the application."""

    _instance = None
    _initialized = False

    project: ProjectState = field(default_factory=ProjectState)
    tool: ToolState = field(default_factory=ToolState)
    sam: SAMState = field(default_factory=SAMState)
    selection: SelectionState = field(default_factory=SelectionState)
    viewport: ViewportState = field(default_factory=ViewportState)

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls, *args, **kwargs)
        return cls._instance

    def __init__(self):
        if hasattr(self, "_initialized") and self._initialized:
            return
        super().__init__()
        self.project = ProjectState()
        self.tool = ToolState()
        self.sam = SAMState()
        self.selection = SelectionState()
        self.viewport = ViewportState()
        self._initialized = True
