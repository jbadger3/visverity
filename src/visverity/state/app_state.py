"""Application runtime state for Visverity."""

from __future__ import annotations


from PySide6.QtCore import QObject

from visverity.dataset.empty_workspace_dataset_provider import (
    EmptyWorkspaceDatasetProvider,
)
from visverity.dataset.empty_workspace_dataset_writer import EmptyWorkspaceDatasetWriter
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView

from visverity.state import (
    DatasetState,
    SAMState,
    SelectionState,
    ToolState,
    ViewportState,
)


class AppState(QObject):
    """A singleton for the runtime state of the application."""

    dataset: DatasetState
    tool: ToolState
    sam: SAMState
    selection: SelectionState
    viewport: ViewportState
    workspace_dataset_view: WorkspaceDatasetView
    display_name: str = "VisVerity"

    def __init__(self):
        super().__init__()
        self.dataset = DatasetState()
        self.tool = ToolState()
        self.sam = SAMState()
        self.selection = SelectionState()
        self.viewport = ViewportState()
        self.workspace_dataset_view = WorkspaceDatasetView(
            provider=EmptyWorkspaceDatasetProvider(),
            writer=EmptyWorkspaceDatasetWriter(),
        )

    def selected_annotation_media_id(self) -> int | None:
        """Return the selected annotation media ID, including provider snapshots."""
        selected_image = self.dataset.selected_image_info
        if selected_image is not None:
            return selected_image.id
        snapshot = self.workspace_dataset_view.annotations_snapshot
        if (
            snapshot is not None
            and self.selection.selected_image_path is not None
            and snapshot.media_path == self.selection.selected_image_path
            and snapshot.media_id == self.workspace_dataset_view.selected_media_id
        ):
            return snapshot.media_id
        return None


app_state = AppState()
