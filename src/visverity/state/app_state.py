"""Application runtime state for Visverity."""

from __future__ import annotations


from PySide6.QtCore import QObject

from visverity.state import ProjectState, SAMState, SelectionState, ToolState, ViewportState


class AppState(QObject):
    """ A singleton for the runtime state of the application."""

    project: ProjectState = None
    tool: ToolState = None
    sam: SAMState = None
    selection: SelectionState = None
    viewport: ViewportState = None

    def __init__(self):
        super().__init__()
        self.project = ProjectState()
        self.tool = ToolState()
        self.sam = SAMState()
        self.selection = SelectionState()
        self.viewport = ViewportState()

app_state = AppState()