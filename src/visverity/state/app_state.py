"""Application runtime state for Visverity."""

from __future__ import annotations


from PySide6.QtCore import QObject

from visverity.dataset.empty_workspace_dataset_provider import (
    EmptyWorkspaceDatasetProvider,
)
from visverity.dataset.empty_workspace_dataset_writer import EmptyWorkspaceDatasetWriter
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView

from visverity.state import (
    ProjectState,
    SAMState,
    SelectionState,
    ToolState,
    ViewportState,
)


class AppState(QObject):
    """A singleton for the runtime state of the application."""

    project: ProjectState
    tool: ToolState
    sam: SAMState
    selection: SelectionState
    viewport: ViewportState
    workspace_dataset_view: WorkspaceDatasetView
    display_name: str = "VisVerity"

    def __init__(self):
        super().__init__()
        self.project = ProjectState()
        self.tool = ToolState()
        self.sam = SAMState()
        self.selection = SelectionState()
        self.viewport = ViewportState()
        self.workspace_dataset_view = WorkspaceDatasetView(
            provider=EmptyWorkspaceDatasetProvider(),
            writer=EmptyWorkspaceDatasetWriter(),
        )


app_state = AppState()
