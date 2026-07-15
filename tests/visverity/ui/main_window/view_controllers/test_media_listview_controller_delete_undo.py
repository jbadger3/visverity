from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from visverity.dataset.project_workspace_dataset_provider import ProjectWorkspaceDatasetProvider
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.ui.main_window.view_controllers._shared import IMAGE_PATH_ROLE
from visverity.ui.main_window.view_controllers.media_listview_controller import MediaListViewController


def _ensure_app() -> None:
    app = QApplication.instance()
    if app is None:
        QApplication([])


def test_remove_image_path_removes_selected_row_and_keeps_neighbor_selected() -> None:
    _ensure_app()

    class _FakeIndex:
        def list_assets(self, *, status=None, limit: int, offset: int):
            del status, limit, offset
            return [
                    SimpleNamespace(id=1, rel_path=None, source_path="/tmp/image-a.png", width=None, height=None),
                    SimpleNamespace(id=2, rel_path=None, source_path="/tmp/image-b.png", width=None, height=None),
                    SimpleNamespace(id=3, rel_path=None, source_path="/tmp/image-c.png", width=None, height=None),
            ]

        def get_annotation_states(self, asset_ids: list[int]) -> dict[int, object]:
            del asset_ids
            return {}

        def close(self) -> None:
            return None

    class _FakeProject:
        def __init__(self) -> None:
            self.path = Path("/tmp/project")
            self._index = _FakeIndex()

        def get_index(self) -> _FakeIndex:
            return self._index

    project = _FakeProject()
    data_view = WorkspaceDatasetView(provider=ProjectWorkspaceDatasetProvider(project=project))
    controller = MediaListViewController(workspace_dataset_view=data_view)
    controller.set_project(project)
    controller.setCurrentIndex(controller.model().index(1, 0))

    selection_changed = controller.remove_image_path("/tmp/image-b.png")

    assert selection_changed is True
    assert controller.model().rowCount() == 2
    current_path = controller.model().data(controller.currentIndex(), IMAGE_PATH_ROLE)
    assert current_path == "/tmp/image-c.png"


def test_restore_image_path_inserts_row_in_asset_id_order() -> None:
    _ensure_app()

    class _FakeIndex:
        def list_assets(self, *, status=None, limit: int, offset: int):
            del status, limit, offset
            return [
                    SimpleNamespace(id=1, rel_path=None, source_path="/tmp/image-a.png", width=None, height=None),
                    SimpleNamespace(id=3, rel_path=None, source_path="/tmp/image-c.png", width=None, height=None),
            ]

        def get_annotation_states(self, asset_ids: list[int]) -> dict[int, object]:
            del asset_ids
            return {}

        def find_asset_by_rel_path(self, rel_path: str):
            del rel_path
            return None

        def find_asset_by_source_path(self, source_path: str):
            if source_path == str(Path("/tmp/image-b.png").resolve()):
                return SimpleNamespace(id=2, rel_path=None, source_path="/tmp/image-b.png")
            return None

        def close(self) -> None:
            return None

    class _FakeProject:
        def __init__(self) -> None:
            self.path = Path("/tmp/project")
            self._index = _FakeIndex()

        def get_index(self) -> _FakeIndex:
            return self._index

    project = _FakeProject()
    data_view = WorkspaceDatasetView(provider=ProjectWorkspaceDatasetProvider(project=project))
    controller = MediaListViewController(workspace_dataset_view=data_view)
    controller.set_project(project)

    inserted = controller.restore_image_path("/tmp/image-b.png")

    assert inserted is False
    assert controller.model().rowCount() == 3
    paths = [
        controller.model().data(controller.model().index(row, 0), IMAGE_PATH_ROLE)
        for row in range(controller.model().rowCount())
    ]
    assert paths == ["/tmp/image-a.png", "/tmp/image-b.png", "/tmp/image-c.png"]
