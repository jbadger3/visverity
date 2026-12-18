from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget

from visverity.projects.project import Project
from visverity.ui.main_window.view_controllers.media_listview_controller import (
    MediaListViewController,
)
from visverity.ui.main_window.view_controllers.ui_media_view_widget import (
    Ui_MediaViewWidgetController,
)

SEARCH_DEBOUNCE_MS = 250


class MediaViewWidgetController(QWidget):
    """Wraps the media list view for use as a segment page in MediaDockController."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = Ui_MediaViewWidgetController()
        self.ui.setupUi(self)
        self._workspace_dataset_view: Any | None = None
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DEBOUNCE_MS)
        self._search_timer.timeout.connect(self._apply_search_text)
        self.ui.searchLineEdit.textChanged.connect(self._search_timer.start)
        self.ui.showDeletedCheckBox.toggled.connect(self._set_show_deleted)

    @property
    def media_list_view(self) -> MediaListViewController:
        return self.ui.mediaListViewController

    def set_project(self, project: Project | None) -> None:
        self._reset_search()
        self.media_list_view.set_project(project)

    def set_workspace_dataset_view(self, workspace_dataset_view: Any) -> None:
        self._workspace_dataset_view = workspace_dataset_view
        self.media_list_view.set_workspace_dataset_view(workspace_dataset_view)

    def clear(self) -> None:
        self._reset_search()
        self.media_list_view.clear()

    def _apply_search_text(self) -> None:
        if self._workspace_dataset_view is None:
            return
        self._workspace_dataset_view.update_active_query(
            search_text=self.ui.searchLineEdit.text()
        )

    def _set_show_deleted(self, checked: bool) -> None:
        if self._workspace_dataset_view is not None:
            self._workspace_dataset_view.update_active_query(include_deleted=checked)

    def _reset_search(self) -> None:
        self._search_timer.stop()
        self.ui.searchLineEdit.blockSignals(True)
        self.ui.searchLineEdit.clear()
        self.ui.searchLineEdit.blockSignals(False)
        if self._workspace_dataset_view is not None:
            self._workspace_dataset_view.update_active_query(search_text=None)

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
