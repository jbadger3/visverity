from pathlib import Path
from threading import Event, Thread
from uuid import UUID

import orjson
import pytest

from visverity.annotation.types import BBoxAnnotation
from visverity.dataset.domain import DatasetQuery
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.importers.base import ImportBatch, ImportWorkerBase
import visverity.importers.base as import_base
from visverity.importers.coco import CocoImportWorker
from visverity.importers import import_wizard
from visverity.importers.import_wizard import (
    DirectorySelectionDialog,
    ImportWizard,
    ImportWizardDialog,
)
from visverity.importers.raw import RawImportWorker
from visverity.importers.source import ImportClass, ImportImage
from visverity.projects.media_roots import MediaRoots
from visverity.projects.project import Project
from visverity.projects.project_index import ImportedClassCountBatch
from visverity.services.undo.undo_commands import DeleteProjectImageCommand


@pytest.fixture(autouse=True)
def isolate_media_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "visverity.projects.media_roots.get_app_data_dir", lambda: tmp_path / "app-data"
    )


def run_worker(worker):
    completed, failures = [], []
    worker.finished.connect(completed.append)
    worker.failed.connect(failures.append)
    worker.run()
    return completed, failures


@pytest.mark.parametrize("first_copy", [False, True])
@pytest.mark.parametrize("second_copy", [False, True])
def test_duplicate_source_confirmation_preserves_distinct_samples(
    tmp_path: Path, first_copy: bool, second_copy: bool
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    root.mkdir()
    (root / "dog.jpg").write_bytes(b"dog")
    assert run_worker(RawImportWorker(project, root, copy_media=first_copy))[1] == []

    worker = RawImportWorker(project, root, copy_media=second_copy)
    worker.duplicate_confirmation_enabled = True
    requested = []
    worker.duplicateSourcesFound.connect(
        lambda paths: (requested.extend(paths), worker.respond_to_duplicates(True))
    )
    completed, failures = run_worker(worker)
    assert failures == []
    assert completed[0]["imported_count"] == 1
    assert requested == [str((root / "dog.jpg").resolve())]
    index = project.get_index()
    try:
        records = index.query_media(DatasetQuery())
        assert len(records) == 2
        assert records[0].id != records[1].id
        assert records[0].rel_path != records[1].rel_path
        first = project.annotation_path_for_media(records[0])
        second = project.annotation_path_for_media(records[1])
        assert first != second
        provider = ProjectWorkspaceDatasetProvider(project=project)
        first_page = provider.get_media_page(limit=1, offset=0, query=DatasetQuery())
        second_page = provider.get_media_page(limit=1, offset=1, query=DatasetQuery())
        assert first_page[0].display_name != second_page[0].display_name
        assert first_page[0].display_name.startswith("dog.jpg (")
        assert second_page[0].display_name.startswith("dog.jpg (")
        first.write_bytes(b"first")
        second.write_bytes(b"second")
        project.delete_image(
            project.resolve_media_path(records[1]), media_id=records[1].id
        )
        assert first.read_bytes() == b"first"
        assert second.read_bytes() == b"second"
    finally:
        index.close()


def test_declining_duplicate_source_leaves_import_unchanged(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    root.mkdir()
    (root / "dog.jpg").write_bytes(b"dog")
    assert run_worker(RawImportWorker(project, root))[1] == []
    roots = MediaRoots(project.uuid).load()
    worker = RawImportWorker(project, root)
    worker.duplicate_confirmation_enabled = True
    worker.duplicateSourcesFound.connect(
        lambda _paths: worker.respond_to_duplicates(False)
    )
    completed, failures = run_worker(worker)
    assert failures == []
    assert completed[0]["canceled"]
    assert MediaRoots(project.uuid).load() == roots
    index = project.get_index()
    try:
        assert index.total_media() == 1
    finally:
        index.close()


@pytest.mark.parametrize("copy_media", [False, True])
def test_raw_import_preserves_split_and_recovers(
    tmp_path: Path, copy_media: bool
) -> None:
    project = Project.create(tmp_path / "project")
    split = tmp_path / "source" / "train"
    image = split / "images" / "dog.jpg"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"dog")

    completed, failures = run_worker(
        RawImportWorker(project, split, copy_media=copy_media)
    )
    assert failures == []
    assert completed[0]["copied_count"] == int(copy_media)
    index = project.get_index()
    try:
        record = index.find_media_by_logical_path("train/images/dog.jpg")
        assert record is not None
        import_id = UUID(record.import_id)
        assert record.is_linked is not copy_media
        assert project.annotation_path_for_media(record).read_bytes() == b""
        resolved = project.resolve_media_path(record)
        assert resolved is not None and resolved.read_bytes() == b"dog"
        if copy_media:
            assert record.rel_path == f"media/imports/{import_id}/train/images/dog.jpg"
            assert resolved != image
        else:
            assert record.rel_path == f".visverity-linked/{import_id}/images/dog.jpg"
            assert resolved == image
        assert MediaRoots(project.uuid).load()[import_id] == split
    finally:
        index.close()
    project.archive_project_index()
    project.rehydrate_project_index()
    index = project.get_index()
    try:
        recovered = index.find_media_by_logical_path("train/images/dog.jpg")
        assert recovered is not None
        assert recovered.import_id == str(import_id)
        assert recovered.is_linked is not copy_media
        assert project.annotation_path_for_media(recovered).exists()
    finally:
        index.close()


def test_import_wizard_defaults_to_linking_and_separates_choices(qtbot) -> None:
    dialog = ImportWizardDialog()
    qtbot.addWidget(dialog)
    assert dialog.import_type == "raw_images"
    assert not dialog.copy_media
    assert dialog.split is None
    assert "folder containing your images" in dialog.guidance.text()
    dialog._coco_radio.setChecked(True)
    dialog._copy_radio.setChecked(True)
    dialog._split_radios["val"].setChecked(True)
    assert dialog.import_type == "coco"
    assert dialog.copy_media
    assert dialog.split == "val"
    assert "folder containing your images" in dialog.guidance.text()
    dialog._raw_images_radio.setChecked(True)
    assert "folder containing your images" in dialog.guidance.text()


@pytest.mark.parametrize("outcome", ["selected", "cancelled", "empty", "blank"])
def test_coco_file_picker_guidance_and_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot, outcome: str
) -> None:
    from PySide6.QtWidgets import QDialog, QFileDialog, QMainWindow

    project = Project.create(tmp_path / "project")
    monkeypatch.setattr(import_wizard.app_state.project, "current_project", project)
    window = QMainWindow()
    qtbot.addWidget(window)
    annotation = tmp_path / "annotations.json"
    split = tmp_path / "train"
    dialogs = []
    directory_titles = []
    jobs = []
    failures = []
    started = []

    class TestFileDialog(QFileDialog):
        def __init__(self, *args):
            super().__init__(*args)
            dialogs.append(self)

        def exec(self):
            return (
                QDialog.DialogCode.Rejected
                if outcome == "cancelled"
                else QDialog.DialogCode.Accepted
            )

        def selectedFiles(self):
            if outcome == "empty":
                return []
            return ["" if outcome == "blank" else str(annotation)]

    class TestDirectoryDialog:
        def __init__(self, parent, *, title, initial_dir, accept_label=None):
            directory_titles.append((title, initial_dir, accept_label))

        def exec(self):
            return QDialog.DialogCode.Accepted

        def selected_directory(self):
            return str(split)

    monkeypatch.setattr(import_wizard, "QFileDialog", TestFileDialog)
    monkeypatch.setattr(import_wizard, "DirectorySelectionDialog", TestDirectoryDialog)
    monkeypatch.setattr(
        import_wizard, "run_import_worker", lambda *args: jobs.append(args[2])
    )
    wizard = ImportWizard(window, object())
    wizard.importFailed.connect(failures.append)
    wizard.importStarted.connect(lambda: started.append(True))
    wizard._import_coco_dataset(copy_media=True, split="train")

    assert len(dialogs) == 1
    dialog = dialogs[0]
    assert dialog.labelText(QFileDialog.DialogLabel.Accept) == "Select COCO JSON"
    assert dialog.fileMode() == QFileDialog.FileMode.ExistingFile
    assert dialog.nameFilters() == ["JSON Files (*.json)"]
    assert not dialog.testOption(QFileDialog.Option.DontUseNativeDialog)
    if outcome == "selected":
        assert failures == []
        assert started == [True]
        assert len(jobs) == 1
        assert jobs[0]._coco_json_path == annotation
        assert jobs[0]._split_root == split
        assert jobs[0]._images_root == split
        assert jobs[0]._copy_media is True
        assert jobs[0]._split == "train"
        assert [(title, label) for title, _, label in directory_titles] == [
            ("Select Images Folder", "Select Images Folder"),
        ]
    else:
        assert jobs == []
        assert started == []
        assert directory_titles == []
        assert bool(failures) == (outcome in {"empty", "blank"})


@pytest.mark.parametrize("accepted", [False, True])
def test_image_folder_picker_label_and_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot, accepted: bool
) -> None:
    from PySide6.QtWidgets import QDialog, QFileDialog

    dialogs = []

    class TestFileDialog(QFileDialog):
        def __init__(self, *args):
            super().__init__(*args)
            dialogs.append(self)

        def exec(self):
            return (
                QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected
            )

        def selectedFiles(self):
            return [str(tmp_path)]

    monkeypatch.setattr(import_wizard, "QFileDialog", TestFileDialog)
    dialog = DirectorySelectionDialog(
        initial_dir=str(tmp_path), accept_label="Select Images Folder"
    )
    qtbot.addWidget(dialog)
    assert (dialog.exec() == QDialog.DialogCode.Accepted) is accepted
    picker = dialogs[0]
    assert picker.labelText(QFileDialog.DialogLabel.Accept) == "Select Images Folder"
    assert picker.fileMode() == QFileDialog.FileMode.Directory
    assert picker.testOption(QFileDialog.Option.ShowDirsOnly)
    assert not picker.testOption(QFileDialog.Option.DontUseNativeDialog)
    assert dialog.selected_directory() == (str(tmp_path) if accepted else "")


@pytest.mark.parametrize(
    ("split", "expected_label"),
    [
        (None, "Select Images Folder"),
        ("train", "Select Images Folder"),
        ("test", "Select Images Folder"),
        ("val", "Select Images Folder"),
    ],
)
def test_raw_import_requests_image_folder_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot, split, expected_label
) -> None:
    from PySide6.QtWidgets import QDialog, QMainWindow

    project = Project.create(tmp_path / "project")
    monkeypatch.setattr(import_wizard.app_state.project, "current_project", project)
    labels = []

    class TestDirectoryDialog:
        def __init__(self, parent, *, title, initial_dir, accept_label):
            labels.append(accept_label)

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(import_wizard, "DirectorySelectionDialog", TestDirectoryDialog)
    window = QMainWindow()
    qtbot.addWidget(window)
    ImportWizard(window, object())._import_raw_images(copy_media=False, split=split)
    assert labels == [expected_label]


def test_wizard_passes_selected_split_to_import(monkeypatch, qtbot) -> None:
    from PySide6.QtWidgets import QDialog, QMainWindow

    class AcceptedWizard(ImportWizardDialog):
        def exec(self):
            self._coco_radio.setChecked(True)
            self._copy_radio.setChecked(True)
            self._split_radios["val"].setChecked(True)
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(import_wizard, "ImportWizardDialog", AcceptedWizard)
    window = QMainWindow()
    qtbot.addWidget(window)
    wizard = ImportWizard(window, object())
    calls = []
    monkeypatch.setattr(
        wizard, "_import_coco_dataset", lambda **kwargs: calls.append(kwargs)
    )
    wizard.run_import_wizard()
    assert calls == [{"copy_media": True, "split": "val"}]


@pytest.mark.parametrize("kind", ["raw", "coco"])
@pytest.mark.parametrize("copy_media", [False, True])
@pytest.mark.parametrize("split", [None, "train", "test", "val"])
def test_import_split_membership_and_paths_survive_recovery(
    tmp_path: Path, kind: str, copy_media: bool, split: str | None
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "source" / "photos"
    image = root / "images" / "nested" / "dog.jpg"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"dog")
    if kind == "raw":
        worker = RawImportWorker(project, root, copy_media=copy_media, split=split)
    else:
        coco = tmp_path / "annotations.json"
        coco.write_bytes(orjson.dumps({"images": [{"id": 1, "file_name": "dog.jpg"}]}))
        worker = CocoImportWorker(
            project, coco, root, copy_media=copy_media, split=split
        )
    completed, failures = run_worker(worker)
    assert failures == []
    assert completed[0]["imported_count"] == 1
    logical = f"{split or 'photos'}/images/nested/dog.jpg"

    def check_index() -> None:
        index = project.get_index()
        try:
            record = index.find_media_by_logical_path(logical)
            assert record is not None
            assert project.resolve_media_path(record).read_bytes() == b"dog"
            assert (
                project.find_media_by_path(project.resolve_media_path(record)).id
                == record.id
            )
            assert [
                item.id
                for item in index.query_media(
                    DatasetQuery(search_text=split or "photos")
                )
            ] == [record.id]
            rows = (
                index._get_connection()
                .execute(
                    "SELECT split FROM dataset_splits WHERE media_id = ?", (record.id,)
                )
                .fetchall()
            )
            assert [row[0] for row in rows] == ([split] if split else [])
            if not copy_media:
                assert project.resolve_media_path(record) == image
                item = ProjectWorkspaceDatasetProvider(project=project).resolve_media(
                    media_id=record.id
                )
                assert item is not None and item.rel_path == logical
        finally:
            index.close()

    check_index()
    project.archive_project_index()
    project.rehydrate_project_index()
    check_index()


def test_split_linked_imports_keep_physical_paths_and_relink(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    for split, folder in (("train", "first"), ("test", "second")):
        source = tmp_path / folder / "photos"
        source.mkdir(parents=True)
        (source / "dog.jpg").write_bytes(folder.encode())
        assert run_worker(RawImportWorker(project, source, split=split))[1] == []
    index = project.get_index()
    try:
        train = index.find_media_by_logical_path("train/dog.jpg")
        test = index.find_media_by_logical_path("test/dog.jpg")
        assert train is not None and test is not None
        assert train.rel_path != test.rel_path
        assert project.resolve_media_path(train).read_bytes() == b"first"
        assert project.resolve_media_path(test).read_bytes() == b"second"
        assert (
            project.find_media_by_path(tmp_path / "first/photos/dog.jpg").id == train.id
        )
        assert (
            project.find_media_by_path(tmp_path / "second/photos/dog.jpg").id == test.id
        )
    finally:
        index.close()

    moved = tmp_path / "moved"
    (moved / "photos").mkdir(parents=True)
    (moved / "photos/dog.jpg").write_bytes(b"first")
    project.relink_media_source(
        train.id, moved / "photos", expected_root=tmp_path / "first/photos"
    )
    assert project.resolve_media_path(train) == moved / "photos/dog.jpg"
    assert project.find_media_by_path(moved / "photos/dog.jpg").id == train.id


def test_linking_same_image_twice_is_rejected_even_with_different_splits(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "photos"
    root.mkdir()
    (root / "dog.jpg").write_bytes(b"dog")
    assert run_worker(RawImportWorker(project, root, split="train"))[1] == []
    completed, failures = run_worker(RawImportWorker(project, root, split="test"))
    assert completed == []
    assert failures and "require confirmation" in failures[0]
    index = project.get_index()
    try:
        assert index.total_media() == 1
        assert index.find_media_by_logical_path("test/dog.jpg") is None
    finally:
        index.close()


def test_relink_rejects_overlap_with_other_import(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    first = tmp_path / "first"
    second = tmp_path / "second"
    for root in (first, second):
        (root / "photos").mkdir(parents=True)
        (root / "photos/dog.jpg").write_bytes(b"dog")
    assert (
        run_worker(RawImportWorker(project, first / "photos", split="train"))[1] == []
    )
    (first / "photos/cat.jpg").write_bytes(b"cat")
    (second / "photos/cat.jpg").write_bytes(b"cat")
    assert (
        run_worker(RawImportWorker(project, second / "photos", split="test"))[1] == []
    )
    index = project.get_index()
    try:
        cat = index.find_media_by_logical_path("test/cat.jpg")
        assert cat is not None
    finally:
        index.close()
    with pytest.raises(ValueError, match="another import"):
        project.relink_media_source(
            cat.id, first / "photos", expected_root=second / "photos"
        )
    assert MediaRoots(project.uuid).load()[UUID(cat.import_id)] == second / "photos"


def test_coco_ambiguous_basename_aborts_before_writing(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "train"
    for directory in ("images/a", "images/b"):
        folder = root / directory
        folder.mkdir(parents=True)
        (folder / "dog.jpg").write_bytes(b"dog")
    coco = tmp_path / "annotations.json"
    coco.write_bytes(orjson.dumps({"images": [{"id": 1, "file_name": "dog.jpg"}]}))
    completed, failures = run_worker(
        CocoImportWorker(project, coco, root, split="train")
    )
    assert completed == []
    assert failures and "Ambiguous COCO image path" in failures[0]
    index = project.get_index()
    try:
        assert index.total_media() == 0
        assert (
            index._get_connection()
            .execute("SELECT count(*) FROM dataset_splits")
            .fetchone()[0]
            == 0
        )
    finally:
        index.close()
    assert MediaRoots(project.uuid).load() == {}

    coco.write_bytes(orjson.dumps({"images": [{"id": 1, "file_name": "a/dog.jpg"}]}))
    assert run_worker(CocoImportWorker(project, coco, root, split="train"))[1] == []


def test_raw_import_keeps_selected_symlink_folder_name(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    actual = tmp_path / "actual"
    actual.mkdir()
    (actual / "dog.jpg").write_bytes(b"dog")
    split = tmp_path / "train"
    try:
        split.symlink_to(actual, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"Directory symlinks are unavailable: {exc}")

    completed, failures = run_worker(RawImportWorker(project, split))
    assert failures == []
    assert completed
    index = project.get_index()
    try:
        record = index.find_media_by_logical_path("train/dog.jpg")
        assert record is not None
        assert project.resolve_media_path(record) == split / "dog.jpg"
        assert (
            project.find_media_by_path(split / "dog.jpg", index=index).id == record.id
        )
    finally:
        index.close()
    command = DeleteProjectImageCommand(project=project, image_path=split / "dog.jpg")
    command.redo()
    assert (actual / "dog.jpg").read_bytes() == b"dog"
    command.undo()
    index = project.get_index()
    try:
        assert index.find_media_by_logical_path("train/dog.jpg") is not None
    finally:
        index.close()


def test_separate_split_imports_have_distinct_ids_and_keep_names(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    for split_name, copy_media in (("train", False), ("val", True)):
        split = tmp_path / split_name
        split.mkdir()
        (split / "dog.jpg").write_bytes(split_name.encode())
        completed, failures = run_worker(
            RawImportWorker(project, split, copy_media=copy_media)
        )
        assert failures == []
        assert completed
    index = project.get_index()
    try:
        train = index.find_media_by_logical_path("train/dog.jpg")
        val = index.find_media_by_logical_path("val/dog.jpg")
        assert train is not None and val is not None
        assert train.import_id != val.import_id
        assert project.resolve_media_path(train).read_bytes() == b"train"
        assert project.resolve_media_path(val).read_bytes() == b"val"
    finally:
        index.close()


@pytest.mark.parametrize("existing_copy", [False, True])
@pytest.mark.parametrize("archived", [False, True])
def test_duplicate_import_modes_preserve_or_reimport_records(
    tmp_path: Path, existing_copy: bool, archived: bool
) -> None:
    project = Project.create(tmp_path / "project")
    split = tmp_path / "train"
    split.mkdir()
    (split / "dog.jpg").write_bytes(b"original")
    assert (
        run_worker(RawImportWorker(project, split, copy_media=existing_copy))[1] == []
    )
    index = project.get_index()
    try:
        record = index.find_media_by_logical_path("train/dog.jpg")
        assert record is not None
        annotation_path = project.annotation_path_for_media(record)
        annotation_path.write_bytes(b"existing annotation")
        if archived:
            index._get_connection().execute(
                "UPDATE media SET is_deleted = 1 WHERE id = ?", (record.id,)
            )
    finally:
        index.close()
    (split / "new.jpg").write_bytes(b"new")
    before_roots = MediaRoots(project.uuid).load()

    worker = RawImportWorker(project, split, copy_media=not existing_copy)
    if archived:
        worker.duplicate_confirmation_enabled = True
        worker.deletedSourcesFound.connect(
            lambda _paths, _overwrites: worker.respond_to_deleted_sources("reimport")
        )
    completed, failures = run_worker(worker)
    if archived:
        assert failures == []
        assert completed[0]["imported_count"] == 2
        assert completed[0]["reimported_count"] == 1
    else:
        assert completed == []
        assert len(failures) == 1 and "require confirmation" in failures[0]
    if archived:
        assert not annotation_path.exists()
        assert MediaRoots(project.uuid).load() != before_roots
    else:
        assert annotation_path.read_bytes() == b"existing annotation"
        assert MediaRoots(project.uuid).load() == before_roots
    index = project.get_index()
    try:
        assert (
            index.find_media_by_logical_path("train/new.jpg") is not None
        ) is archived
        if archived:
            restored = index.find_media_by_logical_path("train/dog.jpg")
            assert restored is not None and restored.id == record.id
            assert not restored.is_deleted
            assert not project.annotation_path_for_media(restored).read_bytes()
        else:
            assert (
                index.find_media_by_rel_path(record.rel_path, include_deleted=True)
                is not None
            )
    finally:
        index.close()


def test_skip_deleted_sources_leaves_records_and_annotations_untouched(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    root.mkdir()
    image = root / "dog.jpg"
    image.write_bytes(b"dog")
    assert run_worker(RawImportWorker(project, root))[1] == []
    index = project.get_index()
    try:
        original = index.find_media_by_logical_path("images/dog.jpg")
        assert original is not None
        annotation_path = project.annotation_path_for_media(original)
        annotation_path.write_bytes(b"preserve these annotations\n")
    finally:
        index.close()
    project.delete_image(image, media_id=original.id)
    (root / "new.jpg").write_bytes(b"new")

    worker = RawImportWorker(project, root)
    worker.duplicate_confirmation_enabled = True
    requested = []
    worker.deletedSourcesFound.connect(
        lambda paths, replaces: (
            requested.append((paths, replaces)),
            worker.respond_to_deleted_sources("skip"),
        )
    )
    completed, failures = run_worker(worker)

    assert failures == []
    assert completed[0]["imported_count"] == 1
    assert completed[0]["skipped_deleted_count"] == 1
    assert requested == [([str(image.resolve())], True)]
    assert annotation_path.read_bytes() == b"preserve these annotations\n"
    index = project.get_index()
    try:
        deleted = index.get_media(original.id, include_deleted=True)
        assert deleted is not None and deleted.is_deleted
        assert index.find_media_by_logical_path("images/dog.jpg") is None
        assert index.find_media_by_logical_path("images/new.jpg") is not None
    finally:
        index.close()


@pytest.mark.parametrize("old_copy", [False, True])
@pytest.mark.parametrize("reimport_copy", [False, True])
def test_reimport_all_restores_all_matching_records_in_selected_storage_mode(
    tmp_path: Path, old_copy: bool, reimport_copy: bool
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    root.mkdir()
    image = root / "dog.jpg"
    image.write_bytes(b"dog")
    assert run_worker(RawImportWorker(project, root, copy_media=old_copy))[1] == []
    second = RawImportWorker(project, root, copy_media=old_copy)
    second.duplicate_confirmation_enabled = True
    second.duplicateSourcesFound.connect(
        lambda _paths: second.respond_to_duplicates(True)
    )
    assert run_worker(second)[1] == []

    index = project.get_index()
    try:
        index.upsert_class(class_id=1, name="dog", color=None)
        old_records = index.query_media(DatasetQuery())
        assert len(old_records) == 2
        old_paths = []
        old_annotation_paths = []
        for record in old_records:
            index.replace_media_class_counts(record.id, {("bbox", 1): 1})
            index.set_annotation_state(record.id, status="review")
            annotation_path = project.annotation_path_for_media(record)
            annotation_path.write_bytes(f"old {record.id}\n".encode())
            old_annotation_paths.append(annotation_path)
            old_paths.append(
                project.resolve_media_path(record) if not record.is_linked else None
            )
    finally:
        index.close()
    for record in old_records:
        project.delete_image(project.resolve_media_path(record), media_id=record.id)

    worker = RawImportWorker(project, root, copy_media=reimport_copy)
    worker.duplicate_confirmation_enabled = True
    worker.deletedSourcesFound.connect(
        lambda _paths, replaces: (
            worker.respond_to_deleted_sources("reimport")
            if replaces
            else worker.respond_to_deleted_sources("cancel")
        )
    )
    completed, failures = run_worker(worker)

    assert failures == []
    assert completed[0]["imported_count"] == 2
    assert completed[0]["reimported_count"] == 2
    index = project.get_index()
    try:
        restored = index.query_media(DatasetQuery())
        assert {record.id for record in restored} == {
            record.id for record in old_records
        }
        assert all(record.is_linked is not reimport_copy for record in restored)
        assert all(record.annotation_status == "unstarted" for record in restored)
        assert all(record.annotation_count == 0 for record in restored)
        assert all(
            index._get_connection()
            .execute(
                "SELECT COUNT(*) FROM media_class_counts WHERE media_id = ?",
                (record.id,),
            )
            .fetchone()[0]
            == 0
            for record in restored
        )
        roots = MediaRoots(project.uuid).load()
        assert all(roots[UUID(record.import_id)] == root for record in restored)
    finally:
        index.close()
    assert all(not path.exists() for path in old_annotation_paths)
    assert all(path is None or not path.exists() for path in old_paths)
    assert all(
        project.annotation_path_for_media(record).read_bytes() == b""
        for record in restored
    )


@pytest.mark.parametrize("copy_media", [False, True])
def test_failed_reimport_leaves_deleted_media_and_annotations_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, copy_media: bool
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    root.mkdir()
    image = root / "dog.jpg"
    image.write_bytes(b"dog")
    assert run_worker(RawImportWorker(project, root))[1] == []
    index = project.get_index()
    try:
        record = index.find_media_by_logical_path("images/dog.jpg")
        assert record is not None
        annotation_path = project.annotation_path_for_media(record)
        annotation_path.write_bytes(b"preserve on failure\n")
    finally:
        index.close()
    project.delete_image(image, media_id=record.id)
    roots_before = MediaRoots(project.uuid).load()

    def fail_write(*_args, **_kwargs):
        raise OSError("simulated reimport write failure")

    monkeypatch.setattr(
        import_base,
        "_copy_import_media" if copy_media else "_write_import_annotations",
        fail_write,
    )
    worker = RawImportWorker(project, root, copy_media=copy_media)
    worker.duplicate_confirmation_enabled = True
    worker.deletedSourcesFound.connect(
        lambda _paths, _overwrites: worker.respond_to_deleted_sources("reimport")
    )
    completed, failures = run_worker(worker)

    assert completed == []
    assert len(failures) == 1 and "simulated reimport write failure" in failures[0]
    assert annotation_path.read_bytes() == b"preserve on failure\n"
    assert MediaRoots(project.uuid).load() == roots_before
    index = project.get_index()
    try:
        deleted = index.get_media(record.id, include_deleted=True)
        assert deleted is not None and deleted.is_deleted
    finally:
        index.close()


@pytest.mark.parametrize("copy_media", [False, True])
def test_coco_reimport_replaces_deleted_media_annotations(
    tmp_path: Path, copy_media: bool
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    root.mkdir()
    image = root / "dog.jpg"
    image.write_bytes(b"dog")
    assert run_worker(RawImportWorker(project, root))[1] == []
    index = project.get_index()
    try:
        record = index.find_media_by_logical_path("images/dog.jpg")
        assert record is not None
        annotation_path = project.annotation_path_for_media(record)
        annotation_path.write_bytes(b"retained\n")
    finally:
        index.close()
    project.delete_image(image, media_id=record.id)
    coco_path = tmp_path / "data.json"
    coco_path.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "dog.jpg", "width": 1, "height": 1}],
                "annotations": [
                    {
                        "id": 1,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [0, 0, 1, 1],
                    }
                ],
                "categories": [{"id": 1, "name": "dog"}],
            }
        )
    )

    worker = CocoImportWorker(project, coco_path, root, copy_media=copy_media)
    worker.duplicate_confirmation_enabled = True
    requested = []
    worker.deletedSourcesFound.connect(
        lambda paths, replaces: (
            requested.append((paths, replaces)),
            worker.respond_to_deleted_sources("reimport"),
        )
    )
    completed, failures = run_worker(worker)

    assert failures == []
    assert completed[0]["reimported_count"] == 1
    assert requested == [([str(image.resolve())], False)]
    assert not annotation_path.exists()
    index = project.get_index()
    try:
        restored = index.get_media(record.id)
        assert restored is not None and not restored.is_deleted
        assert restored.is_linked is not copy_media
        assert restored.annotation_count == 1
        assert restored.annotation_status == "done"
        annotations = (
            project.annotation_path_for_media(restored).read_text().splitlines()
        )
        assert len(annotations) == 1
        assert orjson.loads(annotations[0])["annotation_type"] == "bbox"
        assert index.total_media() == 1
    finally:
        index.close()


def test_import_revalidates_duplicate_sources_after_confirmation(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    root.mkdir()
    (root / "a.jpg").write_bytes(b"a")
    assert run_worker(RawImportWorker(project, root))[1] == []
    (root / "b.jpg").write_bytes(b"b")
    worker = RawImportWorker(project, root)
    worker.duplicate_confirmation_enabled = True

    def add_conflict(_paths):
        import_id = UUID("8d4a39a4-56b4-4a46-8780-1ddc2b9c9b8a")
        index = project.get_index()
        try:
            index.insert_imported_media(
                import_id=import_id,
                logical_path="images/b.jpg",
                is_linked=True,
                source_relative_path="b.jpg",
            )
        finally:
            index.close()
        MediaRoots(project.uuid).set(import_id, root)
        worker.respond_to_duplicates(True)

    worker.duplicateSourcesFound.connect(add_conflict)
    completed, failures = run_worker(worker)
    assert completed == []
    assert failures and "sources changed" in failures[0]
    index = project.get_index()
    try:
        assert index.total_media() == 2
    finally:
        index.close()


@pytest.mark.parametrize("copy_media", [False, True])
def test_coco_split_paths_and_class_id_remapping(
    tmp_path: Path, copy_media: bool
) -> None:
    project = Project.create(tmp_path / "project")
    split = tmp_path / "train"
    images = split / "images"
    (images / "nested").mkdir(parents=True)
    (images / "dog.jpg").write_bytes(b"dog")
    (images / "nested" / "cat.jpg").write_bytes(b"cat")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [
                    {"id": 10, "file_name": "dog.jpg"},
                    {"id": 11, "file_name": "nested/cat.jpg"},
                ],
                "categories": [
                    {"id": 1, "name": "dog"},
                    {"id": 2, "name": "cat", "supercategory": "animals"},
                ],
                "annotations": [
                    {"id": 1, "image_id": 10, "category_id": 1, "bbox": [0, 0, 1, 1]},
                    {"id": 2, "image_id": 11, "category_id": 2, "bbox": [0, 0, 1, 1]},
                ],
            }
        )
    )
    index = project.get_index()
    try:
        index.upsert_class(class_id=1, name="existing", color="#123456")
        index.upsert_class(class_id=8, name="dog", color="#abcdef")
    finally:
        index.close()

    completed, failures = run_worker(
        CocoImportWorker(project, coco, images, split_root=split, copy_media=copy_media)
    )
    assert failures == []
    assert completed[0]["imported_count"] == 2
    index = project.get_index()
    try:
        records = {r.logical_path: r for r in index.query_media(DatasetQuery())}
        assert set(records) == {"images/dog.jpg", "images/nested/cat.jpg"}
        assert len({r.import_id for r in records.values()}) == 1
        classes = {r.name: r for r in index.list_classes()}
        assert classes["existing"].color == "#123456"
        assert classes["dog"].id == 8
        assert classes["dog"].color == "#abcdef"
        assert classes["cat"].metadata["supercategory"] == "animals"
        dog = orjson.loads(
            project.annotation_path_for_media(records["images/dog.jpg"]).read_bytes()
        )
        cat = orjson.loads(
            project.annotation_path_for_media(
                records["images/nested/cat.jpg"]
            ).read_bytes()
        )
        assert dog["class_id"] == 8
        assert cat["class_id"] == classes["cat"].id
        assert dog["image_id"] == records["images/dog.jpg"].id
        assert cat["image_id"] == records["images/nested/cat.jpg"].id
        assert len(completed[0]["classes"]) == 3
    finally:
        index.close()


@pytest.mark.parametrize("copy_media", [False, True])
def test_coco_import_shares_directories_and_preserves_nested_paths(
    tmp_path: Path, copy_media: bool
) -> None:
    project = Project.create(tmp_path / "project")
    images = tmp_path / "images"
    for relative in ("2025/dog.jpg", "2025/cat.jpg", "other/dog.jpg"):
        image = images / relative
        image.parent.mkdir(parents=True, exist_ok=True)
        image.write_bytes(relative.encode())
    coco = tmp_path / "annotations.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [
                    {"id": 1, "file_name": "2025/dog.jpg"},
                    {"id": 2, "file_name": "2025/cat.jpg"},
                    {"id": 3, "file_name": "other/dog.jpg"},
                ],
                "categories": [{"id": 1, "name": "dog"}],
                "annotations": [
                    {"id": 1, "image_id": 1, "category_id": 1, "bbox": [0, 0, 1, 1]},
                    {"id": 2, "image_id": 1, "category_id": 1, "bbox": [2, 2, 1, 1]},
                    {"id": 3, "image_id": 3, "category_id": 1, "bbox": [1, 1, 1, 1]},
                ],
            }
        )
    )
    completed, failures = run_worker(
        CocoImportWorker(project, coco, images, copy_media=copy_media)
    )
    assert failures == []
    assert completed[0]["imported_count"] == 3

    def verify() -> None:
        index = project.get_index()
        try:
            records = {
                record.logical_path: record
                for record in index.query_media(DatasetQuery())
            }
            dog = records["images/2025/dog.jpg"]
            cat = records["images/2025/cat.jpg"]
            other = records["images/other/dog.jpg"]
            assert dog.import_id == cat.import_id == other.import_id
            namespace = "imports" if copy_media else "linked"
            base = project.annotations_dir / namespace / str(dog.import_id) / "images"
            dog_path = project.annotation_path_for_media(dog)
            assert dog_path == base / "2025/dog.jpg.jsonl"
            assert project.annotation_path_for_media(cat) == base / "2025/cat.jpg.jsonl"
            assert (
                project.annotation_path_for_media(other) == base / "other/dog.jpg.jsonl"
            )
            assert len(dog_path.read_bytes().splitlines()) == 2
            assert project.annotation_path_for_media(cat).read_bytes() == b""
            assert (
                len(project.annotation_path_for_media(other).read_bytes().splitlines())
                == 1
            )
            resolved = project.resolve_media_path(dog)
            assert resolved is not None and resolved.read_bytes() == b"2025/dog.jpg"
            if copy_media:
                assert (
                    resolved
                    == project.media_dir
                    / "imports"
                    / str(dog.import_id)
                    / "images/2025/dog.jpg"
                )
            else:
                assert resolved == images / "2025/dog.jpg"
                assert project.find_media_by_path(resolved, index=index).id == dog.id
        finally:
            index.close()

    verify()
    project.archive_project_index()
    project.rehydrate_project_index()
    verify()


@pytest.mark.parametrize("copy_media", [False, True])
def test_shared_import_accepts_independent_sidecar_source(
    tmp_path: Path, copy_media: bool
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    image = root / "nested" / "dog.jpg"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"dog")
    label = tmp_path / "labels" / "dog.txt"
    label.parent.mkdir()
    label.write_text("3", encoding="utf-8")

    class SidecarSource:
        classes = [ImportClass(source_id=4, name="dog")]

        def annotations_for_image(self, source_image_id, project_image_id, class_ids):
            assert source_image_id == label
            width = float(label.read_text(encoding="utf-8"))
            yield BBoxAnnotation(
                id=1,
                image_id=project_image_id,
                class_id=class_ids[4],
                bbox=(1.0, 2.0, width, 4.0),
            )

    index = project.get_index()
    try:
        index.upsert_class(class_id=4, name="cat", color=None)
        index.upsert_class(class_id=7, name="dog", color=None)
    finally:
        index.close()
    item = ImportImage(
        source_path=image,
        source_relative_path="nested/dog.jpg",
        logical_path="train/nested/dog.jpg",
        annotation_key=label,
    )
    worker = ImportWorkerBase(project)
    result = worker.import_media_and_annotations(
        source_root=root,
        images=[item],
        source=SidecarSource(),
        copy_media=copy_media,
        split="train",
        progress_label="Importing",
    )
    assert result.imported_count == 1
    assert result.copied_count == int(copy_media)
    index = project.get_index()
    try:
        record = index.find_media_by_logical_path(item.logical_path)
        assert record is not None
        old_annotation = project.annotation_path_for_media(record)
        annotation = orjson.loads(old_annotation.read_bytes())
        assert annotation["image_id"] == record.id
        assert annotation["class_id"] == 7
        assert annotation["bbox"] == [1, 2, 3, 4]
        assert record.annotation_count == 1
        assert index.summary_stats().total_annotations == 1
        media_id = record.id
        media_path = project.resolve_media_path(record)
        assert media_path is not None and media_path.read_bytes() == b"dog"
    finally:
        index.close()

    project.delete_image(media_path, media_id=media_id)
    label.write_text("5", encoding="utf-8")
    worker.duplicate_confirmation_enabled = True
    worker.deletedSourcesFound.connect(
        lambda _paths, _overwrites: worker.respond_to_deleted_sources("reimport")
    )
    result = worker.import_media_and_annotations(
        source_root=root,
        images=[item],
        source=SidecarSource(),
        copy_media=copy_media,
        split="train",
        progress_label="Importing",
    )
    assert result.reimported_count == 1
    index = project.get_index()
    try:
        restored = index.get_media(media_id)
        assert restored is not None
        annotation = orjson.loads(
            project.annotation_path_for_media(restored).read_bytes()
        )
        assert annotation["bbox"] == [1, 2, 5, 4]
        assert annotation["class_id"] == 7
        assert restored.annotation_count == 1
        assert index.summary_stats().total_annotations == 1
    finally:
        index.close()
    assert not old_annotation.exists()


@pytest.mark.parametrize("copy_media", [False, True])
def test_independent_sidecar_failure_rolls_back_import(
    tmp_path: Path, copy_media: bool
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    root.mkdir()
    first = root / "a.jpg"
    second = root / "b.jpg"
    first.write_bytes(b"a")
    second.write_bytes(b"b")

    class SidecarSource:
        classes = [ImportClass(source_id=4, name="dog")]

        def annotations_for_image(self, source_image_id, project_image_id, class_ids):
            if source_image_id == "bad":
                raise ValueError("Invalid sidecar")
            yield BBoxAnnotation(
                id=1,
                image_id=project_image_id,
                class_id=class_ids[4],
                bbox=(1.0, 2.0, 3.0, 4.0),
            )

    items = [
        ImportImage(first, "images/a.jpg", "a.jpg", "good"),
        ImportImage(second, "images/b.jpg", "b.jpg", "bad"),
    ]
    with pytest.raises(ValueError, match="Invalid sidecar"):
        ImportWorkerBase(project).import_media_and_annotations(
            source_root=root,
            images=items,
            source=SidecarSource(),
            copy_media=copy_media,
            split=None,
            progress_label="Importing",
        )
    index = project.get_index()
    try:
        assert index.total_media() == 0
        assert index.list_classes() == []
        assert index.summary_stats().total_annotations == 0
    finally:
        index.close()
    assert MediaRoots(project.uuid).load() == {}
    assert not list(project.annotations_dir.rglob("*.jsonl"))
    assert not list(project.media_dir.rglob("*.jpg"))


@pytest.mark.parametrize(
    ("problem", "copy_media", "error"),
    [
        ("mismatched_source", False, "does not match its relative path"),
        ("mismatched_source", True, "does not match its relative path"),
        ("escaping_symlink", False, "outside the source root"),
        ("escaping_symlink", True, "outside the source root"),
        ("relative_traversal", False, "Invalid media relative path"),
        ("unsafe_logical", False, "not portable"),
        ("copied_provenance", True, "logical path does not match"),
        ("missing_source", False, "not an absolute file"),
    ],
)
def test_shared_import_rejects_invalid_work_item_before_changes(
    tmp_path: Path, problem: str, copy_media: bool, error: str
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    root.mkdir()
    image = root / "cat.jpg"
    image.write_bytes(b"cat")
    (root / "dog.jpg").write_bytes(b"dog")
    source_path = image
    source_relative = "cat.jpg"
    logical = "train/cat.jpg"
    if problem == "mismatched_source":
        source_relative = "dog.jpg"
    elif problem == "escaping_symlink":
        outside = tmp_path / "outside.jpg"
        outside.write_bytes(b"outside")
        source_path = root / "escape.jpg"
        try:
            source_path.symlink_to(outside)
        except OSError as exc:
            pytest.skip(f"File symlinks are unavailable: {exc}")
        source_relative = "escape.jpg"
        logical = "train/escape.jpg"
    elif problem == "relative_traversal":
        source_relative = "../cat.jpg"
    elif problem == "unsafe_logical":
        logical = "train/CON.jpg"
    elif problem == "copied_provenance":
        logical = "train/dog.jpg"
    elif problem == "missing_source":
        source_path = root / "missing.jpg"
        source_relative = "missing.jpg"
        logical = "train/missing.jpg"
    item = ImportImage(source_path, logical, source_relative)
    valid_item = ImportImage(root / "dog.jpg", "train/dog.jpg", "dog.jpg")
    worker = ImportWorkerBase(project)
    confirmations = []
    worker.duplicateSourcesFound.connect(confirmations.append)
    worker.deletedSourcesFound.connect(lambda *args: confirmations.append(args))
    with pytest.raises(ValueError, match=error):
        worker.import_media_and_annotations(
            source_root=root,
            images=[valid_item, item],
            source=None,
            copy_media=copy_media,
            split=None,
            progress_label="Importing",
        )
    assert confirmations == []
    index = project.get_index()
    try:
        assert index.total_media() == 0
    finally:
        index.close()
    assert MediaRoots(project.uuid).load() == {}
    assert not list(project.annotations_dir.rglob("*.jsonl"))
    assert not list(project.media_dir.rglob("*.jpg"))


@pytest.mark.parametrize("copy_media", [False, True])
@pytest.mark.parametrize("source_is_alias", [False, True])
def test_shared_import_accepts_symlink_within_source_root(
    tmp_path: Path, copy_media: bool, source_is_alias: bool
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    root.mkdir()
    (root / "dog.jpg").write_bytes(b"dog")
    alias = root / "alias.jpg"
    try:
        alias.symlink_to(root / "dog.jpg")
    except OSError as exc:
        pytest.skip(f"File symlinks are unavailable: {exc}")
    result = ImportWorkerBase(project).import_media_and_annotations(
        source_root=root,
        images=[
            ImportImage(
                alias if source_is_alias else root / "dog.jpg",
                "train/alias.jpg",
                "alias.jpg",
            )
        ],
        source=None,
        copy_media=copy_media,
        split="train",
        progress_label="Importing",
    )
    assert result.imported_count == 1
    index = project.get_index()
    try:
        record = index.find_media_by_logical_path("train/alias.jpg")
        assert record is not None
        imported = project.resolve_media_path(record)
        assert imported is not None and imported.read_bytes() == b"dog"
    finally:
        index.close()


def test_import_writer_accepts_custom_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "dog.jpg").write_bytes(b"dog")

    class OtherSource:
        images = [{"id": 10, "file_name": "dog.jpg"}]
        classes = [ImportClass(source_id=4, name="dog")]

        def prepare_annotations(self, image_ids):
            assert image_ids == {10}

        def annotations_for_image(self, image_id, project_image_id, category_ids):
            assert image_id == 10
            yield BBoxAnnotation(
                id=1,
                image_id=project_image_id,
                class_id=category_ids[4],
                bbox=(1.0, 2.0, 3.0, 4.0),
            )

    monkeypatch.setattr("visverity.importers.coco.CocoSource", lambda _: OtherSource())
    completed, failures = run_worker(
        CocoImportWorker(project, tmp_path / "unused.json", images)
    )
    assert failures == []
    assert completed[0]["imported_count"] == 1
    index = project.get_index()
    try:
        record = index.query_media(DatasetQuery())[0]
        annotation = orjson.loads(
            project.annotation_path_for_media(record).read_bytes()
        )
        assert annotation["bbox"] == [1, 2, 3, 4]
        assert annotation["class_id"] == 4
        assert annotation["image_id"] == record.id
        assert record.annotation_count == 1
    finally:
        index.close()


def test_duplicate_coco_paths_abort_before_class_changes(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    split = tmp_path / "train"
    split.mkdir()
    (split / "dog.jpg").write_bytes(b"dog")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [
                    {"id": 1, "file_name": "dog.jpg"},
                    {"id": 2, "file_name": "dog.jpg"},
                ],
                "categories": [{"id": 1, "name": "dog"}],
            }
        )
    )
    completed, failures = run_worker(CocoImportWorker(project, coco, split))
    assert completed == []
    assert failures and "Duplicate COCO image path" in failures[0]
    index = project.get_index()
    try:
        assert index.list_classes() == []
        assert index.total_media() == 0
    finally:
        index.close()
    assert MediaRoots(project.uuid).load() == {}
    assert list(project.annotations_dir.iterdir()) == []


@pytest.mark.parametrize("copy_media", [False, True])
def test_failed_import_removes_owned_files_and_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, copy_media: bool
) -> None:
    project = Project.create(tmp_path / "project")
    split = tmp_path / "train"
    split.mkdir()
    (split / "dog.jpg").write_bytes(b"dog")
    original = ImportBatch.write

    def fail_after_write(self, record, source, annotations):
        original(self, record, source, annotations)
        raise OSError("disk full")

    monkeypatch.setattr(ImportBatch, "write", fail_after_write)
    completed, failures = run_worker(
        RawImportWorker(project, split, copy_media=copy_media, split="train")
    )
    assert completed == []
    assert failures and "disk full" in failures[0]
    assert (split / "dog.jpg").read_bytes() == b"dog"
    assert MediaRoots(project.uuid).load() == {}
    assert not list(project.annotations_dir.rglob("*.jsonl"))
    assert not list(project.media_dir.rglob("*.jpg"))
    index = project.get_index()
    try:
        assert index.total_media() == 0
        assert (
            index._get_connection()
            .execute("SELECT count(*) FROM dataset_splits")
            .fetchone()[0]
            == 0
        )
    finally:
        index.close()


def test_mapping_write_failure_rolls_back_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    split = tmp_path / "train"
    split.mkdir()
    (split / "dog.jpg").write_bytes(b"dog")
    original = MediaRoots._write
    calls = 0

    def fail_after_publication(self, roots):
        nonlocal calls
        calls += 1
        original(self, roots)
        if calls == 1:
            raise OSError("directory sync failed")

    monkeypatch.setattr(MediaRoots, "_write", fail_after_publication)
    completed, failures = run_worker(RawImportWorker(project, split))
    assert completed == []
    assert failures and "directory sync failed" in failures[0]
    assert MediaRoots(project.uuid).load() == {}
    assert not list(project.annotations_dir.rglob("*.jsonl"))
    assert (split / "dog.jpg").read_bytes() == b"dog"
    index = project.get_index()
    try:
        assert index.total_media() == 0
    finally:
        index.close()


def test_mapping_change_during_import_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "train"
    root.mkdir()
    (root / "dog.jpg").write_bytes(b"dog")
    other_id = UUID("a816a160-796c-47dd-a142-8d0b9983dfc5")
    original = ImportBatch.write

    def change_mapping(self, record, source, annotations):
        original(self, record, source, annotations)
        MediaRoots(project.uuid).set(other_id, tmp_path / "other")

    monkeypatch.setattr(ImportBatch, "write", change_mapping)
    completed, failures = run_worker(RawImportWorker(project, root, split="train"))
    assert completed == []
    assert failures and "mappings changed" in failures[0]
    assert MediaRoots(project.uuid).load() == {other_id: tmp_path / "other"}
    index = project.get_index()
    try:
        assert index.total_media() == 0
        assert (
            index._get_connection()
            .execute("SELECT count(*) FROM dataset_splits")
            .fetchone()[0]
            == 0
        )
    finally:
        index.close()
    assert not list(project.annotations_dir.rglob("*.jsonl"))


def test_cancellation_after_copy_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    split = tmp_path / "train"
    split.mkdir()
    (split / "dog.jpg").write_bytes(b"dog")
    worker = RawImportWorker(project, split, copy_media=True)
    original = ImportBatch.write

    def cancel_after_write(self, record, source, annotations):
        original(self, record, source, annotations)
        worker.request_cancel()

    monkeypatch.setattr(ImportBatch, "write", cancel_after_write)
    completed, failures = run_worker(worker)
    assert failures == []
    assert completed[0]["canceled"]
    assert not list(project.media_dir.rglob("*.jpg"))
    assert not list(project.annotations_dir.rglob("*.jsonl"))
    index = project.get_index()
    try:
        assert index.total_media() == 0
    finally:
        index.close()


@pytest.mark.parametrize("kind", ["raw", "coco"])
@pytest.mark.parametrize("outcome", ["cancel", "failure"])
def test_parallel_copy_abort_waits_for_running_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, outcome: str
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "source"
    root.mkdir()
    (root / "a.jpg").write_bytes(b"first")
    (root / "b.jpg").write_bytes(b"second")
    if kind == "raw":
        worker = RawImportWorker(project, root, copy_media=True)
    else:
        coco = tmp_path / "coco.json"
        coco.write_bytes(
            orjson.dumps(
                {
                    "images": [
                        {"id": 1, "file_name": "a.jpg"},
                        {"id": 2, "file_name": "b.jpg"},
                    ]
                }
            )
        )
        worker = CocoImportWorker(project, coco, root, copy_media=True)

    second_started = Event()
    release_second = Event()
    second_finished = Event()
    first_aborted = Event()
    cleanup_started = Event()
    original_copy = import_base._copy_import_media
    original_cleanup = ImportBatch.cleanup

    def controlled_copy(source: Path, destination: Path) -> None:
        if source.name == "a.jpg":
            if not second_started.wait(5):
                raise RuntimeError("Second copy did not start")
            if outcome == "cancel":
                worker.request_cancel()
            first_aborted.set()
            if outcome == "failure":
                raise OSError("copy failed")
        else:
            second_started.set()
            if not release_second.wait(5):
                raise RuntimeError("Second copy was not released")
            original_copy(source, destination)
            second_finished.set()

    def checked_cleanup(batch: ImportBatch) -> None:
        cleanup_started.set()
        assert second_finished.is_set()
        original_cleanup(batch)

    def release_copy() -> None:
        try:
            if first_aborted.wait(5):
                cleanup_started.wait(0.2)
        finally:
            release_second.set()

    monkeypatch.setattr(import_base, "_copy_import_media", controlled_copy)
    monkeypatch.setattr(ImportBatch, "cleanup", checked_cleanup)
    coordinator = Thread(target=release_copy)
    coordinator.start()
    try:
        completed, failures = run_worker(worker)
    finally:
        release_second.set()
        coordinator.join(timeout=5)

    assert not coordinator.is_alive()
    assert second_finished.is_set() and cleanup_started.is_set()
    if outcome == "cancel":
        assert failures == []
        assert completed[0]["canceled"]
    else:
        assert completed == []
        assert failures and "copy failed" in failures[0]
    assert not list(project.media_dir.rglob("*.jpg"))
    assert not list(project.annotations_dir.rglob("*.jsonl"))
    assert MediaRoots(project.uuid).load() == {}
    index = project.get_index()
    try:
        assert index.total_media() == 0
    finally:
        index.close()


@pytest.mark.parametrize("kind", ["raw", "coco"])
@pytest.mark.parametrize("copy_media", [False, True])
@pytest.mark.parametrize("outcome", ["cancel", "failure"])
def test_parallel_annotation_abort_waits_for_running_tasks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    copy_media: bool,
    outcome: str,
) -> None:
    project = Project.create(tmp_path / "project")
    seed = tmp_path / "seed"
    seed.mkdir()
    (seed / "old.jpg").write_bytes(b"old")
    assert run_worker(RawImportWorker(project, seed))[1] == []
    roots_before = MediaRoots(project.uuid).load()
    files_before = {
        path: path.read_bytes() for path in project.annotations_dir.rglob("*.jsonl")
    }
    index = project.get_index()
    try:
        index._get_connection().execute("DELETE FROM archive_dirty_tables")
    finally:
        index.close()

    root = tmp_path / "images"
    root.mkdir()
    (root / "a.jpg").write_bytes(b"first")
    (root / "b.jpg").write_bytes(b"second")
    if kind == "raw":
        worker = RawImportWorker(project, root, copy_media=copy_media)
    else:
        coco = tmp_path / "coco.json"
        coco.write_bytes(
            orjson.dumps(
                {
                    "images": [
                        {"id": 1, "file_name": "a.jpg"},
                        {"id": 2, "file_name": "b.jpg"},
                    ],
                    "categories": [{"id": 1, "name": "dog"}],
                    "annotations": [
                        {
                            "id": 1,
                            "image_id": 1,
                            "category_id": 1,
                            "bbox": [0, 0, 1, 1],
                        }
                    ],
                }
            )
        )
        worker = CocoImportWorker(project, coco, root, copy_media=copy_media)

    second_started = Event()
    release_second = Event()
    second_finished = Event()
    first_aborted = Event()
    cleanup_started = Event()
    original_write = import_base._write_import_annotations
    original_cleanup = ImportBatch.cleanup

    def controlled_write(path: Path, payload: bytes) -> None:
        if path.name == "a.jpg.jsonl":
            if not second_started.wait(5):
                raise RuntimeError("Second annotation write did not start")
            if outcome == "cancel":
                worker.request_cancel()
            first_aborted.set()
            original_write(path, payload)
            if outcome == "failure":
                raise OSError("annotation write failed")
        else:
            second_started.set()
            if not release_second.wait(5):
                raise RuntimeError("Second annotation write was not released")
            original_write(path, payload)
            second_finished.set()

    def checked_cleanup(batch: ImportBatch) -> None:
        cleanup_started.set()
        assert second_finished.is_set()
        original_cleanup(batch)

    def release_write() -> None:
        try:
            if first_aborted.wait(5):
                cleanup_started.wait(0.2)
        finally:
            release_second.set()

    monkeypatch.setattr(import_base, "_write_import_annotations", controlled_write)
    monkeypatch.setattr(ImportBatch, "cleanup", checked_cleanup)
    coordinator = Thread(target=release_write)
    coordinator.start()
    try:
        completed, failures = run_worker(worker)
    finally:
        release_second.set()
        coordinator.join(timeout=5)

    assert not coordinator.is_alive()
    assert second_finished.is_set() and cleanup_started.is_set()
    if outcome == "cancel":
        assert failures == []
        assert completed[0]["canceled"]
    else:
        assert completed == []
        assert failures and "annotation write failed" in failures[0]
    assert MediaRoots(project.uuid).load() == roots_before
    assert {
        path: path.read_bytes() for path in project.annotations_dir.rglob("*.jsonl")
    } == files_before
    assert not list(project.media_dir.rglob("*.jpg"))
    index = project.get_index()
    try:
        assert index.total_media() == 1
        assert index.summary_stats().total_annotations == 0
        assert index.dirty_archive_tables() == frozenset()
    finally:
        index.close()


@pytest.mark.parametrize("copy_media", [False, True])
def test_coco_import_waits_for_annotation_writes_before_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, copy_media: bool
) -> None:
    project = Project.create(tmp_path / "project")
    root = tmp_path / "images"
    root.mkdir()
    (root / "a.jpg").write_bytes(b"first")
    (root / "b.jpg").write_bytes(b"second")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [
                    {"id": 1, "file_name": "a.jpg"},
                    {"id": 2, "file_name": "b.jpg"},
                ],
                "categories": [{"id": 1, "name": "dog"}],
                "annotations": [
                    {"id": 1, "image_id": 1, "category_id": 1, "bbox": [0, 0, 1, 1]}
                ],
            }
        )
    )
    worker = CocoImportWorker(project, coco, root, copy_media=copy_media)
    finished = Event()
    worker.finished.connect(lambda _result: finished.set())
    first_started, second_started, release = Event(), Event(), Event()
    observed: list[tuple[bool, dict]] = []
    original_write = import_base._write_import_annotations

    def blocked_write(path: Path, payload: bytes) -> None:
        (first_started if path.name == "a.jpg.jsonl" else second_started).set()
        if not release.wait(5):
            raise RuntimeError("Annotation writes were not released")
        original_write(path, payload)

    def inspect_before_release() -> None:
        try:
            if first_started.wait(5) and second_started.wait(5):
                observed.append((finished.wait(0.2), MediaRoots(project.uuid).load()))
        finally:
            release.set()

    monkeypatch.setattr(import_base, "_write_import_annotations", blocked_write)
    coordinator = Thread(target=inspect_before_release)
    coordinator.start()
    try:
        completed, failures = run_worker(worker)
    finally:
        release.set()
        coordinator.join(timeout=5)

    assert not coordinator.is_alive()
    assert observed == [(False, {})]
    assert failures == []
    assert completed[0]["imported_count"] == 2
    index = project.get_index()
    try:
        assert index.summary_stats().total_annotations == 1
        assert len(index.query_media(DatasetQuery(search_text="dog"))) == 1
        assert len(list(project.annotations_dir.rglob("*.jsonl"))) == 2
    finally:
        index.close()


@pytest.mark.parametrize("copy_media", [False, True])
@pytest.mark.parametrize("outcome", ["cancel", "failure"])
def test_coco_count_batch_abort_preserves_existing_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, copy_media: bool, outcome: str
) -> None:
    project = Project.create(tmp_path / "project")
    annotations = tmp_path / "coco.json"
    annotations.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "dog.jpg"}],
                "categories": [{"id": 1, "name": "dog"}],
                "annotations": [
                    {"id": 1, "image_id": 1, "category_id": 1, "bbox": [0, 0, 1, 1]}
                ],
            }
        )
    )
    first = tmp_path / "first"
    first.mkdir()
    (first / "dog.jpg").write_bytes(b"first")
    assert run_worker(CocoImportWorker(project, annotations, first))[1] == []
    roots_before = MediaRoots(project.uuid).load()
    files_before = {
        path: path.read_bytes() for path in project.annotations_dir.rglob("*.jsonl")
    }
    index = project.get_index()
    try:
        index._get_connection().execute("DELETE FROM archive_dirty_tables")
    finally:
        index.close()

    second = tmp_path / "second"
    second.mkdir()
    (second / "dog.jpg").write_bytes(b"second")
    worker = CocoImportWorker(project, annotations, second, copy_media=copy_media)
    original = ImportedClassCountBatch.finish

    def abort_after_finish(counts: ImportedClassCountBatch) -> None:
        original(counts)
        if outcome == "cancel":
            worker.request_cancel()
        else:
            raise RuntimeError("batch refresh failure")

    monkeypatch.setattr(ImportedClassCountBatch, "finish", abort_after_finish)
    completed, failures = run_worker(worker)
    if outcome == "cancel":
        assert failures == []
        assert completed[0]["canceled"]
    else:
        assert not completed and failures and "batch refresh failure" in failures[0]
    assert MediaRoots(project.uuid).load() == roots_before
    assert {
        path: path.read_bytes() for path in project.annotations_dir.rglob("*.jsonl")
    } == files_before
    assert not list(project.media_dir.rglob("*.jpg"))
    index = project.get_index()
    try:
        assert index.total_media() == 1
        assert index.summary_stats().total_annotations == 1
        assert len(index.query_media(DatasetQuery(search_text="dog"))) == 1
        assert index.dirty_archive_tables() == frozenset()
    finally:
        index.close()


def test_existing_import_directory_is_never_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    split = tmp_path / "train"
    split.mkdir()
    (split / "dog.jpg").write_bytes(b"dog")
    import_id = UUID("a816a160-796c-47dd-a142-8d0b9983dfc5")
    monkeypatch.setattr(import_base, "uuid4", lambda: import_id)
    existing = project.annotations_dir / "linked" / str(import_id) / "old.jsonl"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"preserve")

    completed, failures = run_worker(RawImportWorker(project, split))
    assert completed == []
    assert failures
    assert existing.read_bytes() == b"preserve"
    assert MediaRoots(project.uuid).load() == {}


def test_coco_archived_class_conflict_leaves_project_unchanged(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    split = tmp_path / "train"
    split.mkdir()
    (split / "dog.jpg").write_bytes(b"dog")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "dog.jpg"}],
                "categories": [{"id": 1, "name": "dog"}],
            }
        )
    )
    index = project.get_index()
    try:
        index.upsert_class(class_id=5, name="dog", color="#123456")
        index.set_class_archived(5, True)
    finally:
        index.close()
    completed, failures = run_worker(CocoImportWorker(project, coco, split))
    assert completed == []
    assert failures and "archived class" in failures[0]
    index = project.get_index()
    try:
        assert index.total_media() == 0
        assert index.list_classes()[0].is_archived
    finally:
        index.close()
    assert MediaRoots(project.uuid).load() == {}


def test_coco_path_traversal_is_rejected(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    split = tmp_path / "train"
    split.mkdir()
    coco = tmp_path / "coco.json"
    coco.write_bytes(orjson.dumps({"images": [{"id": 1, "file_name": "../dog.jpg"}]}))
    completed, failures = run_worker(CocoImportWorker(project, coco, split))
    assert completed == []
    assert failures and "Invalid media relative path" in failures[0]
    assert list(project.annotations_dir.iterdir()) == []
