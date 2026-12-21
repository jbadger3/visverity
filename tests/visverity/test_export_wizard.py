from pathlib import Path
from types import SimpleNamespace

import orjson
import pytest
from PySide6.QtWidgets import QMainWindow

from visverity.annotation.codecs import annotation_to_json
from visverity.annotation.types import AnnotationType, BBoxAnnotation
from visverity.dataset.domain import (
    DatasetQuery,
    SortKey,
    SplitFilter,
)
from visverity.dataset.empty_workspace_dataset_provider import (
    EmptyWorkspaceDatasetProvider,
)
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.exporters import export_wizard
from visverity.projects.project import Project, ProjectAccessMode
from visverity.services.runtime_jobs import RuntimeJobsService


def _state(project: Project) -> SimpleNamespace:
    return SimpleNamespace(
        project=SimpleNamespace(current_project=project),
        workspace_dataset_view=WorkspaceDatasetView(
            provider=ProjectWorkspaceDatasetProvider(project=project)
        ),
    )


@pytest.mark.parametrize("historical", [False, True])
def test_export_wizard_uses_active_project_and_safe_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, historical: bool
) -> None:
    project = Project.create(tmp_path / "project")
    if historical:
        project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    state = _state(project)
    defaults, workers = [], []

    class Options:
        export_root_text = str(tmp_path)
        dataset_folder_name = "dataset"
        annotations_file_name = "annotations.json"
        include_images = False
        exclude_empty = False
        current_view = False
        task = export_wizard.CocoExportTask.BOXES

        def __init__(self, _name, default_root, _tasks, _window, **_kwargs):
            defaults.append(default_root)

        def exec(self):
            return export_wizard.QDialog.DialogCode.Accepted

    monkeypatch.setattr(export_wizard, "CocoExportOptionsDialog", Options)

    def run_worker(_window, _jobs, worker, finished):
        if isinstance(worker, export_wizard.CocoExportTaskDiscoveryWorker):
            finished(
                {
                    "tasks": ["boxes"],
                    "view_tasks": ["boxes"],
                    "all_count": 1,
                    "view_count": 1,
                }
            )
        else:
            workers.append(worker)

    monkeypatch.setattr(export_wizard, "run_export_worker", run_worker)

    export_wizard._export_coco_dataset(object(), state, object(), project)

    assert defaults == [Path.home()]
    assert len(workers) == 1
    assert workers[0]._project is project


def test_export_wizard_rejects_a_stale_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "previous")
    current = Project.create(tmp_path / "current")
    state = _state(project)
    warnings = []

    class Options:
        def __init__(self, *_args, **_kwargs):
            pass

        def exec(self):
            state.project.current_project = current
            return export_wizard.QDialog.DialogCode.Accepted

    monkeypatch.setattr(export_wizard, "CocoExportOptionsDialog", Options)
    monkeypatch.setattr(
        export_wizard.QMessageBox,
        "warning",
        lambda _window, _title, text: warnings.append(text),
    )
    monkeypatch.setattr(
        export_wizard,
        "run_export_worker",
        lambda _window, _jobs, worker, finished: (
            finished(
                {
                    "tasks": ["boxes"],
                    "view_tasks": ["boxes"],
                    "all_count": 1,
                    "view_count": 1,
                }
            )
            if isinstance(worker, export_wizard.CocoExportTaskDiscoveryWorker)
            else pytest.fail("A stale export must not be scheduled")
        ),
    )

    export_wizard._export_coco_dataset(object(), state, object(), project)

    assert len(warnings) == 1
    assert "project changed" in warnings[0].lower()


def test_export_wizard_format_defaults_to_coco(qtbot) -> None:
    dialog = export_wizard.ExportWizardDialog()
    qtbot.addWidget(dialog)
    assert dialog.export_format == "coco"


@pytest.mark.parametrize("action", ["accept", "cancel", "change-project"])
def test_export_wizard_format_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    project = Project.create(tmp_path / "project")
    other = Project.create(tmp_path / "other")
    state = _state(project)
    dispatched, warnings = [], []

    class FormatDialog:
        export_format = "coco"

        def __init__(self, _window):
            pass

        def exec(self):
            if action == "cancel":
                return export_wizard.QDialog.DialogCode.Rejected
            if action == "change-project":
                state.project.current_project = other
            return export_wizard.QDialog.DialogCode.Accepted

    monkeypatch.setattr(export_wizard, "ExportWizardDialog", FormatDialog)
    monkeypatch.setattr(
        export_wizard, "_export_coco_dataset", lambda *args: dispatched.append(args)
    )
    monkeypatch.setattr(
        export_wizard.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    export_wizard.run_export_wizard(object(), state, runtime_jobs=object())

    assert len(dispatched) == (1 if action == "accept" else 0)
    if dispatched:
        assert dispatched[0][3] is project
    assert bool(warnings) is (action == "change-project")


@pytest.mark.parametrize("json_written", [False, True])
def test_export_cancellation_reports_partial_output(monkeypatch, json_written):
    messages = []
    monkeypatch.setattr(
        export_wizard.QMessageBox,
        "information",
        lambda _parent, title, text: messages.append((title, text)),
    )
    export_wizard._on_coco_export_finished(
        object(),
        {
            "canceled": True,
            "exported_images": 3,
            "copied_images": 1,
            "output_started": json_written,
            "json_written": json_written,
            "dataset_path": "/export",
        },
    )
    assert messages[0][0] == "Export Canceled"
    assert ("Partial output" in messages[0][1]) is json_written
    assert ("No output was written" in messages[0][1]) is not json_written


def test_export_wizard_runs_export_in_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot
) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "archived"}, {"id": 2, "name": "active"}])
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
        index.replace_media_class_counts(media_id, {("bbox", 1): 1, ("bbox", 2): 1})
    finally:
        index.close()
    path = project.annotation_path_for_image(project.media_dir / "image.png")
    path.write_bytes(
        b"".join(
            orjson.dumps(annotation_to_json(item)) + b"\n"
            for item in [
                BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 2, 2)),
                BBoxAnnotation(id=2, class_id=2, bbox=(0, 0, 2, 2)),
            ]
        )
    )
    project.set_class_archived(1, True)
    window = QMainWindow()
    qtbot.addWidget(window)
    state = _state(project)
    jobs = RuntimeJobsService()
    output = tmp_path / "dataset/annotations.json"
    completions = []

    class Options:
        export_root_text = str(tmp_path)
        dataset_folder_name = "dataset"
        annotations_file_name = "annotations.json"
        include_images = False
        exclude_empty = False
        current_view = False
        task = export_wizard.CocoExportTask.BOXES

        def __init__(self, *_args, **_kwargs):
            pass

        def exec(self):
            return export_wizard.QDialog.DialogCode.Accepted

    class FormatDialog:
        export_format = "coco"

        def __init__(self, _window):
            pass

        def exec(self):
            return export_wizard.QDialog.DialogCode.Accepted

    monkeypatch.setattr(export_wizard, "ExportWizardDialog", FormatDialog)
    monkeypatch.setattr(export_wizard, "CocoExportOptionsDialog", Options)
    monkeypatch.setattr(
        export_wizard.QMessageBox,
        "information",
        lambda _window, title, text: completions.append((title, text)),
    )
    monkeypatch.setattr(
        export_wizard.QMessageBox,
        "critical",
        lambda _window, _title, text: pytest.fail(text),
    )

    export_wizard.run_export_wizard(window, state, runtime_jobs=jobs)
    qtbot.waitUntil(lambda: output.exists() and not jobs.active_jobs(), timeout=10000)

    assert len(completions) == 1
    assert completions[0][0] == "Export Complete"
    assert "Images with annotations: 1" in completions[0][1]
    assert "Images: 1" in completions[0][1]
    payload = orjson.loads(output.read_bytes())
    assert len(payload["images"]) == 1
    assert len(payload["annotations"]) == 1
    assert payload["annotations"][0]["category_id"] == 2
    assert [category["id"] for category in payload["categories"]] == [2]


def test_export_task_choice_requires_selection_when_multiple_are_available(
    qtbot, monkeypatch
):
    task = export_wizard.CocoExportTask
    single = export_wizard.CocoExportOptionsDialog(
        "project",
        Path.home(),
        [task.BOXES],
        all_count=1,
        view_count=1,
        view_tasks=[task.BOXES],
    )
    multiple = export_wizard.CocoExportOptionsDialog(
        "project",
        Path.home(),
        [task.BOXES, task.CAPTIONS],
        all_count=2,
        view_count=1,
        view_tasks=[task.BOXES],
    )
    qtbot.addWidget(single)
    qtbot.addWidget(multiple)

    assert single.task is task.BOXES
    assert not single.exclude_empty
    assert multiple._task_combo.currentData() is None
    warnings = []
    monkeypatch.setattr(
        export_wizard.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    multiple._accept_with_validation()
    assert warnings == ["Choose an export task."]
    assert multiple.result() == export_wizard.QDialog.DialogCode.Rejected
    multiple._task_combo.setCurrentIndex(2)
    assert multiple.task is task.CAPTIONS


def test_mask_data_offers_box_and_segmentation_tasks(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "object"}])
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
        index.replace_media_class_counts(media_id, {("mask", 1): 1})
    finally:
        index.close()
    worker = export_wizard.CocoExportTaskDiscoveryWorker(project)
    completed = []
    worker.finished.connect(completed.append)

    worker.run()

    assert completed == [
        {
            "canceled": False,
            "tasks": ["boxes", "segmentation"],
            "all_count": 1,
            "view_count": None,
            "view_tasks": [],
        }
    ]


def test_scope_options_change_available_tasks_and_disable_custom_view(qtbot) -> None:
    task = export_wizard.CocoExportTask
    dialog = export_wizard.CocoExportOptionsDialog(
        "project",
        Path.home(),
        [task.BOXES, task.CAPTIONS],
        all_count=10,
        view_count=3,
        view_tasks=[task.CAPTIONS],
    )
    qtbot.addWidget(dialog)
    assert "10" in dialog._all_radio.text()
    assert "3" in dialog._view_radio.text()
    assert not dialog.current_view
    dialog._view_radio.setChecked(True)
    assert dialog.current_view
    assert dialog.task is task.CAPTIONS
    dialog._all_radio.setChecked(True)
    assert dialog._task_combo.currentData() is None

    custom = export_wizard.CocoExportOptionsDialog(
        "project",
        Path.home(),
        [task.BOXES],
        all_count=10,
        view_count=None,
        view_tasks=[],
    )
    qtbot.addWidget(custom)
    assert not custom._view_radio.isEnabled()
    assert "extension" in custom._view_radio.toolTip().lower()


def test_current_view_exports_all_matching_pages_but_not_deleted_media(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "object"}])
    index = project.get_index()
    try:
        selected = [
            index.upsert_media(rel_path=f"media/selected-{number}.png")
            for number in range(205)
        ]
        deleted = index.upsert_media(rel_path="media/selected-deleted.png")
        other = index.upsert_media(rel_path="media/other.png")
        index.replace_media_class_counts(selected[0], {("bbox", 1): 1})
        index.replace_media_class_counts(other, {("caption", -1): 1})
        index.delete_media(deleted)
        record = index.get_media(selected[0])
        assert record is not None
    finally:
        index.close()
    project.annotation_path_for_media(record).write_bytes(
        orjson.dumps(
            annotation_to_json(BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 2, 2)))
        )
        + b"\n"
    )
    query = DatasetQuery(search_text="selected", include_deleted=True)
    discovery = export_wizard.CocoExportTaskDiscoveryWorker(project, query)
    discovered = []
    discovery.finished.connect(discovered.append)
    discovery.run()
    assert discovered[0]["all_count"] == 206
    assert discovered[0]["view_count"] == 205
    assert discovered[0]["tasks"] == ["boxes", "captions"]
    assert discovered[0]["view_tasks"] == ["boxes"]

    worker = export_wizard.CocoExportWorker(
        project,
        tmp_path,
        "slice",
        "annotations",
        False,
        task=export_wizard.CocoExportTask.BOXES,
        query=query,
    )
    failures, progress = [], []
    worker.failed.connect(failures.append)
    worker.progress.connect(
        lambda current, total, text: progress.append((current, total, text))
    )
    worker.run()
    assert not failures
    payload = orjson.loads((tmp_path / "slice/annotations.json").read_bytes())
    assert len(payload["images"]) == 205
    assert len(payload["annotations"]) == 1
    assert all("selected-" in image["file_name"] for image in payload["images"])
    assert not any("deleted" in image["file_name"] for image in payload["images"])
    assert (205, 205, "Processing image 205/205") in progress


@pytest.mark.parametrize("multiple_splits", [False, True])
def test_current_view_export_respects_split_and_search(
    tmp_path: Path, multiple_splits: bool
) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "object"}])
    index = project.get_index()
    try:
        train = index.upsert_media(rel_path="media/dog-train.png")
        val = index.upsert_media(rel_path="media/dog-val.png")
        index.upsert_media(rel_path="media/dog-unassigned.png")
        index.assign_media_split(train, "train")
        index.assign_media_split(train, "val")
        index.assign_media_split(val, "val")
        index.replace_media_class_counts(train, {("bbox", 1): 1})
        record = index.get_media(train)
        assert record is not None
    finally:
        index.close()
    project.annotation_path_for_media(record).write_bytes(
        orjson.dumps(
            annotation_to_json(BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 2, 2)))
        )
        + b"\n"
    )
    query = (
        DatasetQuery(splits=(SplitFilter.TRAIN, SplitFilter.VAL), search_text="dog")
        if multiple_splits
        else DatasetQuery(split=SplitFilter.TRAIN, search_text="dog")
    )
    discovery = export_wizard.CocoExportTaskDiscoveryWorker(project, query)
    discovered = []
    discovery.finished.connect(discovered.append)
    discovery.run()
    assert discovered[0]["view_count"] == 1
    assert discovered[0]["view_tasks"] == ["boxes"]
    worker = export_wizard.CocoExportWorker(
        project,
        tmp_path,
        "split-export",
        "annotations",
        False,
        task=export_wizard.CocoExportTask.BOXES,
        query=query,
    )
    failures = []
    worker.failed.connect(failures.append)
    worker.run()
    assert not failures
    payload = orjson.loads((tmp_path / "split-export/annotations.json").read_bytes())
    expected = {"media/dog-train.png"}
    assert {image["file_name"] for image in payload["images"]} == expected
    assert len(payload["annotations"]) == 1


def test_export_view_requires_class_type_pair_and_excludes_deleted(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "dog"}, {"id": 2, "name": "car"}])
    index = project.get_index()
    try:
        same = index.upsert_media(rel_path="media/same.png")
        separate = index.upsert_media(rel_path="media/separate.png")
        deleted = index.upsert_media(rel_path="media/deleted.png")
        index.replace_media_class_counts(same, {("bbox", 1): 1})
        index.replace_media_class_counts(separate, {("mask", 1): 1, ("bbox", 2): 1})
        index.replace_media_class_counts(deleted, {("bbox", 1): 1})
        index.delete_media(deleted)
    finally:
        index.close()
    query = DatasetQuery(
        class_ids=(1,),
        annotation_types=(AnnotationType.BBOX,),
        include_deleted=True,
    )
    discovery = export_wizard.CocoExportTaskDiscoveryWorker(project, query)
    discovered = []
    discovery.finished.connect(discovered.append)
    discovery.run()
    assert discovered[0]["view_count"] == 1
    worker = export_wizard.CocoExportWorker(
        project,
        tmp_path,
        "filtered-export",
        "annotations",
        False,
        task=export_wizard.CocoExportTask.BOXES,
        query=query,
    )
    failures = []
    worker.failed.connect(failures.append)
    worker.run()
    assert not failures
    payload = orjson.loads((tmp_path / "filtered-export/annotations.json").read_bytes())
    assert {image["file_name"] for image in payload["images"]} == {
        "media/same.png",
    }

    deleted_discovery = export_wizard.CocoExportTaskDiscoveryWorker(
        project, query.with_changes(include_deleted=False, deleted_only=True)
    )
    deleted_result = []
    deleted_discovery.finished.connect(deleted_result.append)
    deleted_discovery.run()
    assert deleted_result[0]["view_count"] == 0
    assert deleted_result[0]["view_tasks"] == []


@pytest.mark.parametrize("change_view", [False, True])
def test_wizard_passes_snapshot_or_rejects_changed_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change_view: bool
) -> None:
    project = Project.create(tmp_path / "project")
    state = _state(project)
    query = DatasetQuery(search_text="dog", sort_key=SortKey.FILENAME)
    state.workspace_dataset_view.set_active_query(query)
    workers, warnings = [], []

    class Options:
        current_view = True
        export_root_text = str(tmp_path)
        dataset_folder_name = "dataset"
        annotations_file_name = "annotations.json"
        include_images = False
        exclude_empty = False
        task = export_wizard.CocoExportTask.BOXES

        def __init__(self, *_args, **_kwargs):
            pass

        def exec(self):
            if change_view:
                state.workspace_dataset_view.set_active_query(DatasetQuery())
            return export_wizard.QDialog.DialogCode.Accepted

    monkeypatch.setattr(export_wizard, "CocoExportOptionsDialog", Options)
    monkeypatch.setattr(
        export_wizard.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )

    def run_worker(_window, _jobs, worker, finished):
        if isinstance(worker, export_wizard.CocoExportTaskDiscoveryWorker):
            finished(
                {
                    "tasks": ["boxes"],
                    "view_tasks": ["boxes"],
                    "all_count": 5,
                    "view_count": 2,
                }
            )
        else:
            workers.append(worker)

    monkeypatch.setattr(export_wizard, "run_export_worker", run_worker)
    export_wizard._export_coco_dataset(object(), state, object(), project)
    if change_view:
        assert not workers
        assert "view changed" in warnings[0].lower()
    else:
        assert workers[0]._query == query
        assert not warnings


def test_wizard_disables_current_view_for_custom_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    state = _state(project)
    state.workspace_dataset_view.set_provider(EmptyWorkspaceDatasetProvider())
    workers = []
    monkeypatch.setattr(
        export_wizard,
        "run_export_worker",
        lambda _window, _jobs, worker, _finished: workers.append(worker),
    )
    export_wizard._export_coco_dataset(object(), state, object(), project)
    assert workers[0]._query is None
