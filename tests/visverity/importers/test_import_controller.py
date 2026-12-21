from types import SimpleNamespace
from pathlib import Path

import orjson
import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QMainWindow,
    QPlainTextEdit,
)

from visverity.importers import import_controller
from visverity.importers.coco import CocoImportWorker
from visverity.importers.import_controller import run_import_worker
from visverity.importers.raw import RawImportWorker
from visverity.projects.project import Project, ProjectAccessMode


@pytest.fixture(autouse=True)
def isolate_media_roots(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "visverity.projects.media_roots.get_app_data_dir", lambda: tmp_path / "app-data"
    )


def _capture_import(monkeypatch, project, manager, worker):
    captured = {}
    services = SimpleNamespace(
        app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        oxen_manager=manager,
    )
    window = SimpleNamespace(_require_services=lambda: services)
    monkeypatch.setattr(
        import_controller,
        "run_tracked_worker_with_progress",
        lambda **kwargs: captured.update(kwargs),
    )
    failures = []
    run_import_worker(window, object(), worker, lambda payload: None, failures.append)
    assert failures == []
    return captured["worker"]


def test_repeated_import_does_not_prompt(tmp_path, monkeypatch, qtbot):
    project = Project.create(tmp_path / "project")
    source = tmp_path / "images"
    source.mkdir()
    (source / "sample.png").write_bytes(b"image")
    first = RawImportWorker(project, source)
    failures = []
    first.failed.connect(failures.append)
    first.run()
    assert failures == []

    window = QMainWindow()
    qtbot.addWidget(window)
    job = import_controller._ImportJob(RawImportWorker(project, source), None, window)
    completed = []
    job.finished.connect(completed.append)
    job.failed.connect(failures.append)
    monkeypatch.setattr(
        QDialog, "exec", lambda _dialog: pytest.fail("Unexpected prompt")
    )
    job.run()
    qtbot.waitUntil(lambda: bool(completed or failures), timeout=10000)
    assert failures == []
    assert completed[0]["imported_count"] == 1


@pytest.mark.parametrize("has_available_image", [False, True])
def test_coco_skipped_image_report_is_copyable_on_gui_thread(
    tmp_path, monkeypatch, qtbot, has_available_image
):
    project = Project.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    records = [
        {"id": index + 2, "file_name": f"nested/{index:03d}-{'long' * 40}.gif"}
        for index in range(100)
    ]
    records.append({"file_name": "bad.png"})
    if has_available_image:
        (images / "sample.png").write_bytes(b"image")
        records.insert(0, {"id": 1, "file_name": "sample.png"})
    coco = tmp_path / "coco.json"
    coco.write_bytes(orjson.dumps({"images": records}))
    window = QMainWindow()
    qtbot.addWidget(window)
    worker = CocoImportWorker(project, coco, images)
    job = import_controller._ImportJob(worker, None, window)
    reports, completed, failed = [], [], []
    job.finished.connect(completed.append)
    job.failed.connect(failed.append)

    def close_dialog(dialog):
        assert QThread.currentThread() == QApplication.instance().thread()
        assert dialog.windowTitle() == "COCO import: skipped images"
        dialog.show()
        QApplication.processEvents()
        details = dialog.findChild(QPlainTextEdit)
        assert details.isReadOnly()
        assert details.lineWrapMode() == QPlainTextEdit.LineWrapMode.NoWrap
        text = details.toPlainText()
        assert f"COCO JSON: {coco}" in text
        assert f"Image folder: {images}" in text
        assert "Skipped image records: 101" in text
        assert f"file_name: nested/000-{'long' * 40}.gif" in text
        assert f"file_name: nested/099-{'long' * 40}.gif" in text
        assert "file_name: bad.png" in text
        assert details.verticalScrollBar().maximum() > 0
        assert dialog.width() <= 720
        buttons = dialog.findChild(QDialogButtonBox)
        next(
            button for button in buttons.buttons() if button.text() == "Copy report"
        ).click()
        assert QApplication.clipboard().text() == text
        reports.append(text)
        buttons.button(QDialogButtonBox.StandardButton.Close).click()
        return dialog.result()

    monkeypatch.setattr(QDialog, "exec", close_dialog)
    job.run()
    qtbot.waitUntil(lambda: bool(completed or failed), timeout=10000)

    assert len(reports) == 1
    assert bool(completed) is has_available_image
    assert bool(failed) is not has_available_image


def test_untracked_raw_import_does_not_archive_or_request_oxen(tmp_path, monkeypatch):
    project = Project.create(tmp_path / "project")
    source = tmp_path / "images"
    source.mkdir()
    (source / "sample.png").write_bytes(b"image")

    def unexpected(*args, **kwargs):
        pytest.fail("Untracked import must not archive or contact Oxen")

    monkeypatch.setattr(Project, "archive_project_index", unexpected)
    manager = SimpleNamespace(active_repo_path=None, request=unexpected)
    worker = RawImportWorker(project, source)
    job = _capture_import(monkeypatch, project, manager, worker)
    finished, failed, progress = [], [], []
    job.finished.connect(finished.append)
    job.failed.connect(failed.append)
    job.progress.connect(lambda *args: progress.append(args))
    worker.finished.connect(job._prepared)
    worker.failed.connect(job.failed.emit)
    worker.run()

    assert worker.stage_with_oxen is False
    assert worker.cancelable is False
    assert failed == []
    assert len(finished) == 1
    assert finished[0]["imported_count"] == 1
    assert "oxen_staged" not in finished[0]
    assert "oxen_stage_paths" not in finished[0]
    index = project.get_index()
    try:
        record = index.find_media_by_logical_path("images/sample.png")
        assert record is not None
        assert record.is_linked
        assert project.resolve_media_path(record) == source / "sample.png"
    finally:
        index.close()
    assert progress[-1] == (0, 0, "Import complete.")


@pytest.mark.parametrize("copy_media", [False, True])
def test_coco_import_reports_preparation_and_write_phases(tmp_path, qtbot, copy_media):
    project = Project.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "annotations.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [
                    {"id": 1, "file_name": "sample.png"},
                    {"id": 2, "file_name": "missing.png"},
                    {"id": None, "file_name": "invalid.png"},
                ],
                "categories": [{"id": 1, "name": "object"}],
                "annotations": [
                    {"id": 1, "image_id": 1, "category_id": 1, "bbox": [0, 0, 2, 2]}
                ],
            }
        )
    )
    worker = CocoImportWorker(project, coco, images, copy_media=copy_media)
    job = import_controller._ImportJob(worker, None)
    progress, finished, failed = [], [], []
    job.progress.connect(lambda *args: progress.append(args))
    job.finished.connect(finished.append)
    job.failed.connect(failed.append)

    job.run()
    qtbot.waitUntil(lambda: bool(finished or failed), timeout=10000)

    assert failed == []
    assert finished[0]["imported_count"] == 1
    messages = [message for _, _, message in progress]
    phases = [
        "Reading and parsing COCO JSON...",
        "Scanning image folders...",
        "Matching COCO image 1/3",
        "Matching COCO image 2/3",
        "Matching COCO image 3/3",
        "Grouping annotations by image...",
        "Validating image paths...",
        "Preparing import storage...",
        "Preparing annotation classes...",
        (
            "Importing annotations and copying images 1/1"
            if copy_media
            else "Importing annotations 1/1"
        ),
        "Finalizing annotation counts...",
        (
            "Finishing annotation writes and image copies..."
            if copy_media
            else "Finishing annotation writes..."
        ),
        "Committing import...",
        "Import complete.",
    ]
    assert [message for message in messages if message in phases] == phases
    assert [item[:2] for item in progress if item[2].startswith("Matching COCO")] == [
        (1, 3),
        (2, 3),
        (3, 3),
    ]


def test_coco_image_matching_progress_is_throttled(tmp_path):
    project = Project.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "annotations.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [
                    {"id": i, "file_name": "sample.png" if i == 204 else "missing.png"}
                    for i in range(205)
                ],
                "annotations": [],
            }
        )
    )
    worker = CocoImportWorker(project, coco, images)
    progress, finished, failed = [], [], []
    worker.progress.connect(lambda *args: progress.append(args))
    worker.finished.connect(finished.append)
    worker.failed.connect(failed.append)

    worker.run()

    assert failed == [] and finished[0]["imported_count"] == 1
    matching = [item for item in progress if item[2].startswith("Matching COCO")]
    assert matching[0][:2] == (1, 205)
    assert matching[-1][:2] == (205, 205)
    assert len(matching) <= 101


@pytest.mark.parametrize("repository", ["missing", "changed", "not_ready"])
def test_tracked_import_reports_unavailable_repository(
    tmp_path, monkeypatch, repository
):
    project = Project.create(tmp_path / "project")
    (project.path / ".oxen").mkdir()
    path = {
        "missing": None,
        "changed": tmp_path / "other",
        "not_ready": project.path.resolve(),
    }[repository]
    requests = []
    manager = SimpleNamespace(
        active_repo_path=path,
        repository_ready=repository != "not_ready",
        request=lambda *args, **kwargs: requests.append((args, kwargs)),
    )
    worker = RawImportWorker(project, tmp_path)
    job = _capture_import(monkeypatch, project, manager, worker)
    finished, failed = [], []
    job.finished.connect(finished.append)
    job.failed.connect(failed.append)
    job._prepared(
        {
            "project_path": str(project.path),
            "oxen_stage_paths": [str(project.media_dir)],
        }
    )

    assert worker.stage_with_oxen is True
    assert requests == []
    assert finished == []
    assert len(failed) == 1
    assert "Files were imported, but staging did not finish" in failed[0]
    expected = "repository changed" if repository == "changed" else "unavailable"
    assert expected in failed[0]
    assert "0 of 1 staging targets completed" in failed[0]


@pytest.mark.parametrize("succeed", [False, True])
def test_tracked_import_stages_in_order(tmp_path, monkeypatch, succeed):
    project = Project.create(tmp_path / "project")
    (project.path / ".oxen").mkdir()
    requests = []
    manager = SimpleNamespace(
        active_repo_path=project.path.resolve(),
        repository_ready=True,
        request=lambda action, data, **callbacks: requests.append(
            (action, data, callbacks)
        ),
    )
    worker = RawImportWorker(project, tmp_path)
    job = _capture_import(monkeypatch, project, manager, worker)
    finished, failed = [], []
    job.finished.connect(finished.append)
    job.failed.connect(failed.append)
    targets = [str(project.media_dir), str(project.metadata_dir)]
    job._prepared({"project_path": str(project.path), "oxen_stage_paths": targets})

    assert requests[0][:2] == ("add", {"path": targets[0]})
    requests[0][2]["on_finished"]({})
    assert requests[1][:2] == ("add", {"path": targets[1]})
    if succeed:
        requests[1][2]["on_finished"]({})
        assert failed == []
        assert finished == [{"project_path": str(project.path), "oxen_staged": True}]
    else:
        requests[1][2]["on_failed"]("disk full")
        assert finished == []
        assert len(failed) == 1
        assert "1 of 2 staging targets completed" in failed[0]
        assert "disk full" in failed[0]


def test_tracked_raw_import_archives_and_stages(tmp_path, monkeypatch):
    project = Project.create(tmp_path / "project")
    (project.path / ".oxen").mkdir()
    source = tmp_path / "images"
    source.mkdir()
    (source / "sample.png").write_bytes(b"image")
    archives, requests, finished, failed = [], [], [], []
    monkeypatch.setattr(
        Project,
        "archive_project_index",
        lambda self, **kwargs: archives.append(self.path),
    )
    manager = SimpleNamespace(
        active_repo_path=project.path.resolve(),
        repository_ready=True,
        request=lambda action, data, **callbacks: requests.append(
            (action, data, callbacks)
        ),
    )
    worker = RawImportWorker(project, source)
    job = _capture_import(monkeypatch, project, manager, worker)
    job.finished.connect(finished.append)
    job.failed.connect(failed.append)
    worker.finished.connect(job._prepared)
    worker.failed.connect(job.failed.emit)
    worker.run()

    assert archives == [project.path]
    index = 0
    while index < len(requests):
        requests[index][2]["on_finished"]({})
        index += 1
    assert failed == []
    assert len(finished) == 1
    assert finished[0]["oxen_staged"] is True
    assert all(
        Path(request[1]["path"]).is_relative_to(project.path) for request in requests
    )
    assert requests[-1][1] == {"path": str(project.metadata_dir)}


@pytest.mark.parametrize("kind", ["raw", "coco"])
@pytest.mark.parametrize(
    "mode", [ProjectAccessMode.HISTORICAL_READ_ONLY, ProjectAccessMode.BLOCKED]
)
@pytest.mark.parametrize("change_after_schedule", [False, True])
def test_import_rejects_non_editable_project_before_side_effects(
    tmp_path, monkeypatch, kind, mode, change_after_schedule
):
    project = Project.create(tmp_path / "project")
    source = tmp_path / "images"
    source.mkdir()
    (source / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_text('{"images":[{"id":1,"file_name":"sample.png"}]}')
    worker = (
        RawImportWorker(project, source)
        if kind == "raw"
        else CocoImportWorker(project, coco, source)
    )
    services = SimpleNamespace(
        app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        oxen_manager=SimpleNamespace(),
    )
    window = SimpleNamespace(_require_services=lambda: services)
    scheduled = []
    monkeypatch.setattr(
        import_controller,
        "run_tracked_worker_with_progress",
        lambda **kwargs: scheduled.append(kwargs),
    )
    failed, completed = [], []
    worker.failed.connect(failed.append)
    worker.finished.connect(completed.append)
    reason = "Checkout state could not be verified"

    def set_blocked():
        project.set_access_mode(
            mode, reason=reason if mode is ProjectAccessMode.BLOCKED else None
        )

    if not change_after_schedule:
        set_blocked()
    before_index = project.index_path.read_bytes()
    before_sources = {
        path.relative_to(project.path): path.read_bytes()
        for path in project.path.rglob("*")
        if path.is_file() and not path.name.startswith(project.index_path.name)
    }

    run_import_worker(window, object(), worker, completed.append, failed.append)

    if change_after_schedule:
        assert len(scheduled) == 1
        set_blocked()
        worker.run()
    else:
        assert scheduled == []
    assert len(failed) == 1
    assert project.write_block_reason in failed[0]
    assert completed == []
    assert project.index_path.read_bytes() == before_index
    assert before_sources == {
        path.relative_to(project.path): path.read_bytes()
        for path in project.path.rglob("*")
        if path.is_file() and not path.name.startswith(project.index_path.name)
    }
    assert list(project.media_dir.iterdir()) == []
    assert list(project.annotations_dir.iterdir()) == []


def test_import_worker_for_previous_project_cannot_be_scheduled(tmp_path, monkeypatch):
    previous = Project.create(tmp_path / "previous")
    active = Project.create(tmp_path / "active")
    worker = RawImportWorker(previous, tmp_path)
    services = SimpleNamespace(
        app_state=SimpleNamespace(project=SimpleNamespace(current_project=active)),
        oxen_manager=SimpleNamespace(),
    )
    window = SimpleNamespace(_require_services=lambda: services)
    monkeypatch.setattr(
        import_controller,
        "run_tracked_worker_with_progress",
        lambda **kwargs: pytest.fail("A stale import must not be scheduled"),
    )
    failed = []
    run_import_worker(window, object(), worker, lambda payload: None, failed.append)
    assert failed and "project" in failed[0].lower()
