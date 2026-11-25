from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication

from visverity.dataset.domain import DatasetMediaItem, DatasetQuery
from visverity.dataset.empty_workspace_dataset_provider import (
    EmptyWorkspaceDatasetProvider,
)
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.ui.main_window.view_controllers.media_view_widget_controller import (
    MediaViewWidgetController,
)


class _SearchProvider(EmptyWorkspaceDatasetProvider):
    def get_media_page(
        self, *, limit: int, offset: int, query: DatasetQuery
    ) -> list[DatasetMediaItem]:
        del limit
        if offset:
            return []
        names = ["cat.png", "dog.png"]
        if query.search_text:
            names = [name for name in names if name.startswith(query.search_text)]
        return [
            DatasetMediaItem(media_id=i, absolute_path=Path("/tmp") / name)
            for i, name in enumerate(names, 1)
        ]


def _ensure_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_search_text_filters_rows_and_clearing_restores_them() -> None:
    _ensure_app()
    view = WorkspaceDatasetView(provider=_SearchProvider())
    widget = MediaViewWidgetController()
    widget.set_workspace_dataset_view(view)
    widget.set_project(object())  # type: ignore[arg-type]
    model = widget.media_list_view.model()
    assert model.rowCount() == 2

    widget.ui.searchLineEdit.setText("cat")
    widget._search_timer.timeout.emit()
    assert model.rowCount() == 1

    widget.ui.searchLineEdit.clear()
    widget._search_timer.timeout.emit()
    assert model.rowCount() == 2
