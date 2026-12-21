from __future__ import annotations

from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QMenu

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
    IS_DELETED_ROLE,
    MediaListViewController,
)
from visverity.ui.main_window.view_controllers import media_listview_controller


class _SynchronousProjectProvider(ProjectWorkspaceDatasetProvider):
    pass


def test_project_page_queries_are_async_and_coalesce_filters(
    tmp_path: Path, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/alpha.png")
        index.upsert_media(rel_path="media/beta.png")
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    controller = MediaListViewController(workspace_dataset_view=view, page_size=1)
    qtbot.addWidget(controller)
    original = ProjectWorkspaceDatasetProvider.get_media_page
    original_count = ProjectWorkspaceDatasetProvider.count_media
    entered, release = Event(), Event()
    calls = []
    count_calls = []
    counts = []
    controller.mediaCountChanged.connect(
        lambda count, total: counts.append((count, total))
    )

    def count(provider, *, query):
        count_calls.append((query.search_text, query.include_deleted, get_ident()))
        return original_count(provider, query=query)

    def blocked(provider, *, limit, offset, query):
        calls.append((query.search_text, offset, get_ident()))
        if query.search_text == "alpha":
            entered.set()
            assert release.wait(5)
        return original(provider, limit=limit, offset=offset, query=query)

    monkeypatch.setattr(ProjectWorkspaceDatasetProvider, "get_media_page", blocked)
    monkeypatch.setattr(ProjectWorkspaceDatasetProvider, "count_media", count)
    main_thread = get_ident()
    published = []
    view.mediaPageChanged.connect(published.append)
    controller.set_project(project)
    qtbot.waitUntil(lambda: not controller._is_loading)
    controller.load_next_page()
    qtbot.waitUntil(lambda: not controller._is_loading)
    assert controller.model().rowCount() == 2
    assert [(text, offset) for text, offset, _ in calls] == [(None, 0), (None, 1)]
    assert [(text, deleted) for text, deleted, _ in count_calls] == [
        (None, False),
        (None, False),
    ]
    assert counts == [(None, None), (2, 2)]

    view.update_active_query(search_text="alpha")
    try:
        qtbot.waitUntil(entered.is_set)
        responsive = []
        QTimer.singleShot(0, lambda: responsive.append(True))
        qtbot.waitUntil(lambda: bool(responsive))
        view.update_active_query(search_text="missing")
        view.update_active_query(search_text="beta")
        assert controller._loading_message == "Filtering media..."
    finally:
        release.set()
    qtbot.waitUntil(lambda: not controller._is_loading)
    assert controller.model().rowCount() == 1
    assert controller.model().item(0).text() == "beta.png"
    assert [(text, offset) for text, offset, _ in calls] == [
        (None, 0),
        (None, 1),
        ("alpha", 0),
        ("beta", 0),
    ]
    assert all(thread != main_thread for _, _, thread in calls)
    assert all(thread != main_thread for _, _, thread in count_calls)
    assert [(text, deleted) for text, deleted, _ in count_calls] == [
        (None, False),
        (None, False),
        ("beta", False),
        (None, False),
    ]
    assert [value for value in counts if value[0] is not None] == [(2, 2), (1, 2)]
    assert len(published) == 2
    view.update_active_query(search_text="alpha")
    qtbot.waitUntil(lambda: not controller._is_loading)
    assert [(text, offset) for text, offset, _ in calls].count(("alpha", 0)) == 2
    assert len(published) == 3


def test_stale_media_count_is_discarded(
    tmp_path: Path, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        for name in ("alpha", "beta-1", "beta-2"):
            index.upsert_media(rel_path=f"media/{name}.png")
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    controller = MediaListViewController(workspace_dataset_view=view)
    qtbot.addWidget(controller)
    original = ProjectWorkspaceDatasetProvider.count_media
    entered, release = Event(), Event()
    counts = []
    controller.mediaCountChanged.connect(
        lambda count, total: counts.append((count, total))
    )

    def blocked(provider, *, query):
        result = original(provider, query=query)
        if query.search_text == "alpha":
            entered.set()
            assert release.wait(5)
        return result

    monkeypatch.setattr(ProjectWorkspaceDatasetProvider, "count_media", blocked)
    controller.set_project(project)
    qtbot.waitUntil(lambda: not controller._is_loading)
    view.update_active_query(search_text="alpha")
    try:
        qtbot.waitUntil(entered.is_set)
        view.update_active_query(search_text="beta")
    finally:
        release.set()
    qtbot.waitUntil(lambda: not controller._is_loading)
    assert [value for value in counts if value[0] is not None] == [(3, 3), (2, 3)]
    controller.clear()
    assert counts[-1] == (0, 0)
    qtbot.waitUntil(lambda: not controller._runtime_jobs.active_jobs())


def test_page_failure_is_reported_and_destroyed_view_ignores_completion(
    tmp_path: Path, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    controller = MediaListViewController(workspace_dataset_view=view)
    failures, loading = [], []
    controller.loadFailed.connect(failures.append)
    controller.loadingChanged.connect(lambda busy, text: loading.append((busy, text)))

    def fail(_provider, *, limit, offset, query):
        raise ValueError("query failed")

    monkeypatch.setattr(ProjectWorkspaceDatasetProvider, "get_media_page", fail)
    controller.set_project(project)
    qtbot.waitUntil(lambda: bool(failures))
    assert failures == ["query failed"]
    assert loading[-1] == (False, "")

    entered, release = Event(), Event()

    def blocked(_provider, *, limit, offset, query):
        entered.set()
        assert release.wait(5)
        return []

    monkeypatch.setattr(ProjectWorkspaceDatasetProvider, "get_media_page", blocked)
    controller.refresh()
    try:
        qtbot.waitUntil(entered.is_set)
        controller.deleteLater()
        qtbot.waitUntil(
            lambda: not media_listview_controller.shiboken6.isValid(controller)
        )
    finally:
        release.set()
    qtbot.waitUntil(lambda: not controller._runtime_jobs.active_jobs())
    assert not view._media_page_refresh_managed


def test_suspension_and_project_switch_discard_inflight_page(
    tmp_path: Path, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = Project.create(tmp_path / "first")
    second = Project.create(tmp_path / "second")
    for project, name in ((first, "first.png"), (second, "second.png")):
        index = project.get_index()
        try:
            index.upsert_media(rel_path=f"media/{name}")
        finally:
            index.close()
    view = WorkspaceDatasetView(provider=ProjectWorkspaceDatasetProvider(project=first))
    controller = MediaListViewController(workspace_dataset_view=view)
    qtbot.addWidget(controller)
    original = ProjectWorkspaceDatasetProvider.get_media_page
    entered, release = Event(), Event()

    def blocked(provider, *, limit, offset, query):
        if provider.project is first:
            entered.set()
            assert release.wait(5)
        return original(provider, limit=limit, offset=offset, query=query)

    monkeypatch.setattr(ProjectWorkspaceDatasetProvider, "get_media_page", blocked)
    controller.set_project(first)
    try:
        qtbot.waitUntil(entered.is_set)
        view.set_suspended(True)
        view.set_provider(ProjectWorkspaceDatasetProvider(project=second))
        controller.set_project(second)
        view.set_suspended(False)
    finally:
        release.set()
    qtbot.waitUntil(lambda: controller.model().rowCount() == 1)
    assert controller.model().item(0).text() == "second.png"
    qtbot.waitUntil(lambda: not controller._runtime_jobs.active_jobs())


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


def test_deleted_media_is_visible_only_when_requested_and_offers_restore(
    tmp_path: Path, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    image = project.media_dir / "deleted.png"
    image.write_bytes(b"image")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/deleted.png")
    finally:
        index.close()
    annotation = project.annotation_path_for_image(image)
    annotation.write_bytes(b'{"caption":"kept"}\n')
    project.delete_image(image)
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    controller = MediaListViewController(workspace_dataset_view=view)
    qtbot.addWidget(controller)
    controller.set_project(project)
    qtbot.waitUntil(lambda: not controller._is_loading)
    assert controller.model().rowCount() == 0

    view.update_active_query(include_deleted=True)
    qtbot.waitUntil(lambda: not controller._is_loading)
    assert controller.model().rowCount() == 1
    item = controller.model().item(0)
    assert item.text() == "deleted.png (deleted)"
    assert item.data(IS_DELETED_ROLE) is True
    restored = []
    controller.restoreDeletedMedia.connect(restored.append)
    controller.show()
    qtbot.waitExposed(controller)
    position = controller.visualRect(controller.model().index(0, 0)).center()

    def menu_factory(parent):
        menu = QMenu(parent)
        monkeypatch.setattr(menu, "exec", lambda _position: menu.actions()[0])
        return menu

    monkeypatch.setattr(media_listview_controller, "QMenu", menu_factory)
    controller.contextMenuEvent(
        QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, position, controller.mapToGlobal(position)
        )
    )
    assert restored == [media_id]
    assert annotation.read_bytes() == b'{"caption":"kept"}\n'
    assert project.restore_deleted_media(media_id) is False
    controller.refresh()
    qtbot.waitUntil(lambda: not controller._is_loading)
    assert controller.model().item(0).text() == "deleted.png"


def test_remove_image_path_removes_selected_row_and_keeps_neighbor_selected(
    tmp_path: Path,
) -> None:
    _ensure_app()

    class _FakeIndex:
        def count_media(self, query) -> int:
            return 3

        def query_media(self, query, *, limit: int, offset: int):
            del query, limit, offset
            return [
                SimpleNamespace(
                    id=1,
                    rel_path="image-a.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    is_deleted=False,
                    import_id=None,
                ),
                SimpleNamespace(
                    id=2,
                    rel_path="image-b.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    is_deleted=False,
                    import_id=None,
                ),
                SimpleNamespace(
                    id=3,
                    rel_path="image-c.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    is_deleted=False,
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
        provider=_SynchronousProjectProvider(project=project)
    )
    controller = MediaListViewController(workspace_dataset_view=data_view)
    counts = []
    controller.mediaCountChanged.connect(
        lambda count, total: counts.append((count, total))
    )
    controller.set_project(project)
    controller.setCurrentIndex(controller.model().index(1, 0))

    selection_changed = controller.remove_image_path(str(tmp_path / "image-b.png"))

    assert selection_changed is True
    assert controller.model().rowCount() == 2
    assert counts == [(None, None), (3, 3), (2, 2)]
    current_path = controller.model().data(controller.currentIndex(), IMAGE_PATH_ROLE)
    assert Path(current_path) == tmp_path / "image-c.png"


def test_restore_image_path_inserts_row_in_media_id_order(tmp_path: Path) -> None:
    _ensure_app()

    class _FakeIndex:
        def count_media(self, query) -> int:
            return 3 if query.include_deleted else 2

        def query_media(self, query, *, limit: int, offset: int):
            del query, limit, offset
            return [
                SimpleNamespace(
                    id=1,
                    rel_path="image-a.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    is_deleted=False,
                    import_id=None,
                ),
                SimpleNamespace(
                    id=3,
                    rel_path="image-c.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    is_deleted=False,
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
                    id=2,
                    rel_path="image-b.png",
                    import_id=None,
                    is_linked=False,
                    is_deleted=False,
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
        provider=_SynchronousProjectProvider(project=project)
    )
    controller = MediaListViewController(workspace_dataset_view=data_view)
    counts = []
    controller.mediaCountChanged.connect(
        lambda count, total: counts.append((count, total))
    )
    controller.set_project(project)

    inserted = controller.restore_image_path(str(tmp_path / "image-b.png"))

    assert inserted is False
    assert controller.model().rowCount() == 3
    assert counts == [(None, None), (2, 2), (3, 3)]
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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot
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
    qtbot.addWidget(controller)
    controller.set_project(project)
    qtbot.waitUntil(lambda: not controller._is_loading)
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
