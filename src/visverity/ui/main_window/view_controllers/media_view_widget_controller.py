from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QWidget

from visverity.projects.project import Project
from visverity.ui.main_window.view_controllers.media_listview_controller import MediaListViewController
from visverity.ui.main_window.view_controllers.ui_media_view_widget import Ui_MediaViewWidgetController


class MediaViewWidgetController(QWidget):
    """Wraps the media list view for use as a segment page in MediaDockController."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = Ui_MediaViewWidgetController()
        self.ui.setupUi(self)

    @property
    def media_list_view(self) -> MediaListViewController:
        return self.ui.mediaListViewController

    def set_project(self, project: Project | None) -> None:
        self.media_list_view.set_project(project)

    def set_workspace_dataset_view(self, workspace_dataset_view: Any) -> None:
        self.media_list_view.set_workspace_dataset_view(workspace_dataset_view)

    def clear(self) -> None:
        self.media_list_view.clear()

    def remove_image_path(self, path_value: str) -> bool:
        return self.media_list_view.remove_image_path(path_value)

    def restore_image_path(self, path_value: str) -> bool:
        return self.media_list_view.restore_image_path(path_value)

    def capture_view_state(self) -> dict[str, Any]:
        # TODO: capture scroll position/current selection for restore on segment switch-back.
        return {}

    def restore_view_state(self, state: dict[str, Any]) -> None:
        # TODO: re-apply scroll position/current selection captured by capture_view_state().
        pass
