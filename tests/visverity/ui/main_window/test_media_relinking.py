from types import SimpleNamespace
from uuid import uuid4

import orjson
import pytest
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QMenu, QMessageBox

from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.importers.coco import CocoImportWorker
from visverity.importers.raw import RawImportWorker
from visverity.projects import media_roots
from visverity.projects.media_roots import MediaRootMappingUncertain, MediaRoots
from visverity.projects.project import Project, ProjectAccessMode
from visverity.state.app_state import AppState
from visverity.ui.main_window import main_window_controller as main_module
from visverity.ui.main_window.main_window_controller import MainWindowController
from visverity.ui.main_window.view_controllers import media_listview_controller
from visverity.ui.main_window.view_controllers.media_listview_controller import (
    IMAGE_PATH_ROLE,
)


@pytest.fixture
def relink_window(tmp_path, monkeypatch, qtbot):
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    project = Project.create(tmp_path / "project")
    import_id = uuid4()
    index = project.get_index()
    try:
        first = index.insert_imported_media(
            import_id=import_id, logical_path="train/dog.jpg", is_linked=True
        )
        second = index.insert_imported_media(
            import_id=import_id, logical_path="train/cat.jpg", is_linked=True
        )
        copied = index.insert_imported_media(
            import_id=uuid4(), logical_path="val/dog.jpg", is_linked=False
        )
    finally:
        index.close()
    new_root = tmp_path / "moved"
    (new_root / "train").mkdir(parents=True)
    (new_root / "train/dog.jpg").write_bytes(b"dog")
    (new_root / "train/cat.jpg").write_bytes(b"cat")
    state = AppState()
    state.workspace_dataset_view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    state.project.current_project = project
    window = MainWindowController(state)
    qtbot.addWidget(window)
    clears = []
    window._services = SimpleNamespace(
        undo_manager=SimpleNamespace(clear=lambda: clears.append(True))
    )
    view = window.ui.mediaDockWidget.media_list_view
    view.set_workspace_dataset_view(state.workspace_dataset_view)
    view.set_project(project)
    qtbot.waitUntil(lambda: not view._is_loading)
    window.resize(800, 600)
    window.show()
    qtbot.waitExposed(window)
    return SimpleNamespace(
        project=project,
        import_id=import_id,
        first=first,
        second=second,
        copied=copied,
        new_root=new_root,
        state=state,
        window=window,
        view=view,
        clears=clears,
    )


def _choose_folder(monkeypatch, path, *, confirm=QMessageBox.StandardButton.Yes):
    monkeypatch.setattr(
        main_module.QFileDialog, "getExistingDirectory", lambda *args: str(path)
    )
    monkeypatch.setattr(main_module.QMessageBox, "question", lambda *args: confirm)


@pytest.mark.parametrize("kind", ["raw", "coco"])
@pytest.mark.parametrize("split", [None, "train"])
def test_relink_selects_original_import_folder(
    tmp_path, monkeypatch, qtbot, kind, split
) -> None:
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    project = Project.create(tmp_path / "project")
    folder_name = "photos" if split else "train2017"
    logical_prefix = split or folder_name
    original = tmp_path / "original" / folder_name
    replacement = tmp_path / "replacement" / folder_name
    for folder in (original, replacement):
        (folder / "nested").mkdir(parents=True)
        (folder / "one.jpg").write_bytes(b"one")
        (folder / "nested" / "two.jpg").write_bytes(b"two")
    if kind == "raw":
        worker = RawImportWorker(project, original, split=split)
    else:
        annotations = tmp_path / "annotations.json"
        annotations.write_bytes(
            orjson.dumps(
                {
                    "images": [
                        {"id": 1, "file_name": "one.jpg"},
                        {"id": 2, "file_name": "nested/two.jpg"},
                    ]
                }
            )
        )
        worker = CocoImportWorker(project, annotations, original, split=split)
    failures = []
    worker.failed.connect(failures.append)
    worker.run()
    assert failures == []
    index = project.get_index()
    try:
        first = index.find_media_by_logical_path(f"{logical_prefix}/one.jpg")
        second = index.find_media_by_logical_path(f"{logical_prefix}/nested/two.jpg")
        assert first is not None and second is not None
    finally:
        index.close()

    state = AppState()
    state.project.current_project = project
    state.workspace_dataset_view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    window = MainWindowController(state)
    qtbot.addWidget(window)
    window._services = SimpleNamespace(undo_manager=SimpleNamespace(clear=lambda: None))
    view = window.ui.mediaDockWidget.media_list_view
    view.set_workspace_dataset_view(state.workspace_dataset_view)
    view.set_project(project)
    qtbot.waitUntil(lambda: not view._is_loading)
    warnings = []
    monkeypatch.setattr(
        main_module.QMessageBox, "warning", lambda *args: warnings.append(args[2])
    )
    _choose_folder(monkeypatch, replacement)
    window._relink_media_source(first.id)

    assert warnings == []
    assert project.resolve_media_path(first) == replacement / "one.jpg"
    assert project.resolve_media_path(second) == replacement / "nested/two.jpg"
    assert project.find_media_by_path(replacement / "nested/two.jpg").id == second.id
    assert {
        view.model().index(row, 0).data(IMAGE_PATH_ROLE)
        for row in range(view.model().rowCount())
    } == {str(replacement / "one.jpg"), str(replacement / "nested/two.jpg")}


def test_context_menu_relinks_unmapped_source_and_preserves_selection(
    relink_window, monkeypatch
) -> None:
    data = relink_window
    data.view.setCurrentIndex(data.view.model().index(1, 0))
    assert data.state.selection.selected_image_path is None
    assert data.view.model().index(0, 0).data().startswith("dog.jpg (")
    assert data.view.model().index(0, 0).data().endswith(" ⚠️")
    assert data.view.model().index(1, 0).data() == "cat.jpg ⚠️"
    annotation = data.project.annotation_path_for_media(data.second)
    annotation.parent.mkdir(parents=True)
    annotation.write_bytes(b"keep")
    _choose_folder(monkeypatch, data.new_root / "train")

    def create_menu(parent):
        menu = QMenu(parent)
        menu.exec = lambda position: menu.actions()[0]
        return menu

    monkeypatch.setattr(media_listview_controller, "QMenu", create_menu)
    index = data.view.model().index(1, 0)
    position = data.view.visualRect(index).center()
    event = QContextMenuEvent(
        QContextMenuEvent.Reason.Mouse,
        position,
        data.view.viewport().mapToGlobal(position),
    )
    data.view.contextMenuEvent(event)

    assert data.clears == [True]
    assert data.state.selection.selected_image_path == data.new_root / "train/cat.jpg"
    assert data.view.currentIndex().row() == 1
    assert data.view.model().index(0, 0).data(IMAGE_PATH_ROLE) == str(
        data.new_root / "train/dog.jpg"
    )
    assert data.view.model().index(1, 0).data(IMAGE_PATH_ROLE) == str(
        data.new_root / "train/cat.jpg"
    )
    assert data.view.model().index(0, 0).data().startswith("dog.jpg (")
    assert data.view.model().index(1, 0).data() == "cat.jpg"
    assert data.view.model().index(2, 0).data(IMAGE_PATH_ROLE) == str(
        data.project.path / data.copied.rel_path
    )
    assert annotation.read_bytes() == b"keep"
    assert (
        MediaRoots(data.project.uuid).load()[data.import_id] == data.new_root / "train"
    )


@pytest.mark.parametrize("renamed", [False, True])
def test_relink_rejects_wrong_source_folder(
    relink_window, monkeypatch, tmp_path, renamed
) -> None:
    data = relink_window
    folder = tmp_path / "wrong" / ("renamed" if renamed else "train")
    folder.mkdir(parents=True)
    if renamed:
        (folder / "dog.jpg").write_bytes(b"dog")
    warnings = []
    monkeypatch.setattr(
        main_module.QMessageBox, "warning", lambda *args: warnings.append(args[2])
    )
    _choose_folder(monkeypatch, folder)
    data.window._relink_media_source(data.first.id)

    if renamed:
        assert warnings == []
        assert MediaRoots(data.project.uuid).load()[data.import_id] == folder
        assert data.clears == [True]
    else:
        assert len(warnings) == 1
        assert str(folder / "dog.jpg") in warnings[0]
        assert data.import_id not in MediaRoots(data.project.uuid).load()
        assert data.clears == []


@pytest.mark.parametrize("same_mapping", [False, True])
def test_relink_confirmation_displays_selected_folder(
    relink_window, monkeypatch, same_mapping
) -> None:
    data = relink_window
    if same_mapping:
        MediaRoots(data.project.uuid).set(data.import_id, data.new_root)
    folder = data.new_root / "train"
    _choose_folder(monkeypatch, folder)
    messages = []
    monkeypatch.setattr(
        main_module.QMessageBox,
        "question",
        lambda *args: messages.append(args[2]) or QMessageBox.StandardButton.No,
    )

    data.window._relink_media_source(data.first.id)

    assert messages == [
        "Relink images from this import?\n\n"
        f"Relink all images from original import to:\n\n{folder}"
    ]


@pytest.mark.parametrize("outcome", ["wrong", "declined", "cancelled", "stale"])
def test_relink_handles_cancel_error_and_concurrent_mapping_change(
    relink_window, monkeypatch, tmp_path, outcome
) -> None:
    data = relink_window
    roots = MediaRoots(data.project.uuid)
    old = tmp_path / "old"
    roots.set(data.import_id, old)
    warnings = []
    monkeypatch.setattr(
        main_module.QMessageBox, "warning", lambda *args: warnings.append(args[2])
    )
    if outcome == "wrong":
        _choose_folder(monkeypatch, tmp_path)
    elif outcome == "declined":
        _choose_folder(
            monkeypatch, data.new_root / "train", confirm=QMessageBox.StandardButton.No
        )
    elif outcome == "cancelled":
        _choose_folder(monkeypatch, "")
    else:
        _choose_folder(monkeypatch, data.new_root / "train")
        monkeypatch.setattr(data.window, "_refresh_project_access_ui", lambda: None)

        def change_during_dialog(*args):
            roots.set(data.import_id, tmp_path / "other")
            return QMessageBox.StandardButton.Yes

        monkeypatch.setattr(main_module.QMessageBox, "question", change_during_dialog)

    data.window._relink_media_source(data.first.id)

    assert roots.load()[data.import_id] == (
        tmp_path / "other" if outcome == "stale" else old
    )
    assert data.clears == ([True] if outcome == "stale" else [])
    assert bool(warnings) == (outcome in {"wrong", "stale"})
    if outcome == "stale":
        assert data.project.access_mode is ProjectAccessMode.BLOCKED


def test_same_mapping_reloads_current_image_without_clearing_undo(
    relink_window, monkeypatch
) -> None:
    data = relink_window
    MediaRoots(data.project.uuid).set(data.import_id, data.new_root)
    data.view.refresh_linked_source(data.import_id)
    calls = []
    monkeypatch.setattr(
        data.window,
        "_handle_selected_image_path_changed",
        lambda path, **_kwargs: calls.append(path),
    )
    _choose_folder(monkeypatch, data.new_root / "train")
    data.window._relink_media_source(data.first.id)
    assert data.clears == []
    assert calls == [data.new_root / "train/dog.jpg"]


def test_uncertain_mapping_blocks_editing(relink_window, monkeypatch) -> None:
    data = relink_window
    _choose_folder(monkeypatch, data.new_root / "train")
    monkeypatch.setattr(
        MediaRoots,
        "replace_if_unchanged",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            MediaRootMappingUncertain("mapping could not be restored")
        ),
    )
    warnings = []
    monkeypatch.setattr(
        main_module.QMessageBox, "warning", lambda *args: warnings.append(args[2])
    )
    monkeypatch.setattr(data.window, "_refresh_project_access_ui", lambda: None)
    data.window._relink_media_source(data.first.id)
    assert data.project.access_mode is ProjectAccessMode.BLOCKED
    assert data.state.selection.selected_image_path is None
    assert data.clears == [True]
    assert warnings and "could not be restored" in warnings[0]
