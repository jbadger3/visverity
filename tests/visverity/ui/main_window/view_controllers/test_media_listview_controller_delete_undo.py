from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PySide6.QtWidgets import QApplication

from visverity.dataset.domain import DatasetMediaItem
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.projects import media_roots
from visverity.projects.media_roots import MediaRoots
from visverity.projects.project import Project
from visverity.services.undo.undo_commands import DeleteProjectImageCommand
from visverity.ui.main_window.view_controllers.media_listview_controller import (
    IMAGE_PATH_ROLE,
    MediaListViewController,
)


def _ensure_app() -> None:
    app = QApplication.instance()
    if app is None:
        QApplication([])


def test_unmapped_linked_media_remains_visible() -> None:
    _ensure_app()
    controller = MediaListViewController()
    media = DatasetMediaItem(
        media_id=7, absolute_path=None, rel_path="train/images/dog.jpg"
    )

    item = controller._create_item_from_media_item(media)

    assert item.text() == "dog.jpg"
    assert item.data(IMAGE_PATH_ROLE) is None
    assert "not mapped" in item.toolTip()


def test_remove_image_path_removes_selected_row_and_keeps_neighbor_selected(
    tmp_path: Path,
) -> None:
    _ensure_app()

    class _FakeIndex:
        def query_media(self, query, *, limit: int, offset: int):
            del query, limit, offset
            return [
                SimpleNamespace(
                    id=1,
                    rel_path="image-a.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    import_id=None,
                ),
                SimpleNamespace(
                    id=2,
                    rel_path="image-b.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    import_id=None,
                ),
                SimpleNamespace(
                    id=3,
                    rel_path="image-c.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    import_id=None,
                ),
            ]

        def get_annotation_states(self, media_ids: list[int]) -> dict[int, object]:
            del media_ids
            return {}

        def duplicate_filenames(self, filenames: list[str]) -> set[str]:
            return set()

        def close(self) -> None:
            return None

    class _FakeProject:
        def __init__(self) -> None:
            self.path = tmp_path
            self._index = _FakeIndex()

        def get_index(self) -> _FakeIndex:
            return self._index

        def resolve_media_path(self, media, *, roots=None) -> Path:
            return self.path / media.rel_path

    project = _FakeProject()
    data_view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    controller = MediaListViewController(workspace_dataset_view=data_view)
    controller.set_project(project)
    controller.setCurrentIndex(controller.model().index(1, 0))

    selection_changed = controller.remove_image_path(str(tmp_path / "image-b.png"))

    assert selection_changed is True
    assert controller.model().rowCount() == 2
    current_path = controller.model().data(controller.currentIndex(), IMAGE_PATH_ROLE)
    assert Path(current_path) == tmp_path / "image-c.png"


def test_restore_image_path_inserts_row_in_media_id_order(tmp_path: Path) -> None:
    _ensure_app()

    class _FakeIndex:
        def query_media(self, query, *, limit: int, offset: int):
            del query, limit, offset
            return [
                SimpleNamespace(
                    id=1,
                    rel_path="image-a.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    import_id=None,
                ),
                SimpleNamespace(
                    id=3,
                    rel_path="image-c.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    import_id=None,
                ),
            ]

        def get_annotation_states(self, media_ids: list[int]) -> dict[int, object]:
            del media_ids
            return {}

        def duplicate_filenames(self, filenames: list[str]) -> set[str]:
            return set()

        def find_media_by_rel_path(self, rel_path: str):
            if rel_path == "image-b.png":
                return SimpleNamespace(
                    id=2, rel_path="image-b.png", import_id=None, is_linked=False
                )
            return None

        def close(self) -> None:
            return None

    class _FakeProject:
        def __init__(self) -> None:
            self.path = tmp_path
            self._index = _FakeIndex()

        def get_index(self) -> _FakeIndex:
            return self._index

        def resolve_media_path(self, media, *, roots=None) -> Path:
            return self.path / media.rel_path

        def find_media_by_path(self, path: str):
            relative = Path(path).relative_to(self.path).as_posix()
            return self._index.find_media_by_rel_path(relative)

    project = _FakeProject()
    data_view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    controller = MediaListViewController(workspace_dataset_view=data_view)
    controller.set_project(project)

    inserted = controller.restore_image_path(str(tmp_path / "image-b.png"))

    assert inserted is False
    assert controller.model().rowCount() == 3
    paths = [
        controller.model().data(controller.model().index(row, 0), IMAGE_PATH_ROLE)
        for row in range(controller.model().rowCount())
    ]
    assert [Path(path) for path in paths] == [
        tmp_path / "image-a.png",
        tmp_path / "image-b.png",
        tmp_path / "image-c.png",
    ]


def test_linked_image_undo_restores_the_original_list_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ensure_app()
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    project = Project.create(tmp_path / "project")
    root = tmp_path / "source"
    image = root / "train/dog.jpg"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"image")
    import_id = uuid4()
    MediaRoots(project.uuid).set(import_id, root)
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="train/dog.jpg")
        index._get_connection().execute(
            "UPDATE media SET import_id = ?, is_linked = 1 WHERE id = ?",
            (str(import_id), media_id),
        )
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    controller = MediaListViewController(workspace_dataset_view=view)
    controller.set_project(project)
    command = DeleteProjectImageCommand(project=project, image_path=image)

    command.redo()
    controller.remove_image_path(str(image))
    command.undo()
    controller.restore_image_path(str(image))

    assert controller.model().rowCount() == 1
    restored_path = controller.model().data(
        controller.model().index(0, 0), IMAGE_PATH_ROLE
    )
    assert Path(restored_path) == image
    assert image.read_bytes() == b"image"
