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
from visverity.dataset.dataset import Dataset, DatasetAccessMode


@pytest.fixture(autouse=True)
def isolate_media_roots(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "visverity.dataset.media_roots.get_app_data_dir", lambda: tmp_path / "app-data"
    )


def _capture_import(monkeypatch, dataset, manager, worker):
    captured = {}
    services = SimpleNamespace(
        app_state=SimpleNamespace(dataset=SimpleNamespace(current_dataset=dataset)),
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
    dataset = Dataset.create(tmp_path / "project")
    source = tmp_path / "images"
    source.mkdir()
    (source / "sample.png").write_bytes(b"image")
    first = RawImportWorker(dataset, source)
    failures = []
    first.failed.connect(failures.append)
    first.run()
    assert failures == []

    window = QMainWindow()
    qtbot.addWidget(window)
    job = import_controller._ImportJob(RawImportWorker(dataset, source), None, window)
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
    dataset = Dataset.create(tmp_path / "project")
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
    worker = CocoImportWorker(dataset, coco, images)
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
    dataset = Dataset.create(tmp_path / "project")
    source = tmp_path / "images"
    source.mkdir()
    (source / "sample.png").write_bytes(b"image")

    def unexpected(*args, **kwargs):
        pytest.fail("Untracked import must not archive or contact Oxen")

    monkeypatch.setattr(Dataset, "archive_dataset_index", unexpected)
    manager = SimpleNamespace(active_repo_path=None, request=unexpected)
    worker = RawImportWorker(dataset, source)
    job = _capture_import(monkeypatch, dataset, manager, worker)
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
    index = dataset.get_index()
    try:
        record = index.find_media_by_logical_path("images/sample.png")
        assert record is not None
        assert record.is_linked
        assert dataset.resolve_media_path(record) == source / "sample.png"
    finally:
        index.close()
    assert progress[-1] == (0, 0, "Import complete.")


@pytest.mark.parametrize("copy_media", [False, True])
def test_coco_import_reports_preparation_and_write_phases(tmp_path, qtbot, copy_media):
    dataset = Dataset.create(tmp_path / "project")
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
    worker = CocoImportWorker(dataset, coco, images, copy_media=copy_media)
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
    dataset = Dataset.create(tmp_path / "project")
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
    worker = CocoImportWorker(dataset, coco, images)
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
    dataset = Dataset.create(tmp_path / "project")
    (dataset.path / ".oxen").mkdir()
    path = {
        "missing": None,
        "changed": tmp_path / "other",
        "not_ready": dataset.path.resolve(),
    }[repository]
    requests = []
    manager = SimpleNamespace(
        active_repo_path=path,
        repository_ready=repository != "not_ready",
        request=lambda *args, **kwargs: requests.append((args, kwargs)),
    )
    worker = RawImportWorker(dataset, tmp_path)
    job = _capture_import(monkeypatch, dataset, manager, worker)
    finished, failed = [], []
    job.finished.connect(finished.append)
    job.failed.connect(failed.append)
    job._prepared(
        {
            "dataset_path": str(dataset.path),
            "oxen_stage_paths": [str(dataset.media_dir)],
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
    dataset = Dataset.create(tmp_path / "project")
    (dataset.path / ".oxen").mkdir()
    requests = []
    manager = SimpleNamespace(
        active_repo_path=dataset.path.resolve(),
        repository_ready=True,
        request=lambda action, data, **callbacks: requests.append(
            (action, data, callbacks)
        ),
    )
    worker = RawImportWorker(dataset, tmp_path)
    job = _capture_import(monkeypatch, dataset, manager, worker)
    finished, failed = [], []
    job.finished.connect(finished.append)
    job.failed.connect(failed.append)
    targets = [str(dataset.media_dir), str(dataset.metadata_dir)]
    job._prepared({"dataset_path": str(dataset.path), "oxen_stage_paths": targets})

    assert requests[0][:2] == ("add", {"path": targets[0]})
    requests[0][2]["on_finished"]({})
    assert requests[1][:2] == ("add", {"path": targets[1]})
    if succeed:
        requests[1][2]["on_finished"]({})
        assert failed == []
        assert finished == [{"dataset_path": str(dataset.path), "oxen_staged": True}]
    else:
        requests[1][2]["on_failed"]("disk full")
        assert finished == []
        assert len(failed) == 1
        assert "1 of 2 staging targets completed" in failed[0]
        assert "disk full" in failed[0]


def test_tracked_raw_import_archives_and_stages(tmp_path, monkeypatch):
    dataset = Dataset.create(tmp_path / "project")
    (dataset.path / ".oxen").mkdir()
    source = tmp_path / "images"
    source.mkdir()
    (source / "sample.png").write_bytes(b"image")
    archives, requests, finished, failed = [], [], [], []
    monkeypatch.setattr(
        Dataset,
        "archive_dataset_index",
        lambda self, **kwargs: archives.append(self.path),
    )
    manager = SimpleNamespace(
        active_repo_path=dataset.path.resolve(),
        repository_ready=True,
        request=lambda action, data, **callbacks: requests.append(
            (action, data, callbacks)
        ),
    )
    worker = RawImportWorker(dataset, source)
    job = _capture_import(monkeypatch, dataset, manager, worker)
    job.finished.connect(finished.append)
    job.failed.connect(failed.append)
    worker.finished.connect(job._prepared)
    worker.failed.connect(job.failed.emit)
    worker.run()

    assert archives == [dataset.path]
    index = 0
    while index < len(requests):
        requests[index][2]["on_finished"]({})
        index += 1
    assert failed == []
    assert len(finished) == 1
    assert finished[0]["oxen_staged"] is True
    assert all(
        Path(request[1]["path"]).is_relative_to(dataset.path) for request in requests
    )
    assert requests[-1][1] == {"path": str(dataset.metadata_dir)}


@pytest.mark.parametrize("kind", ["raw", "coco"])
@pytest.mark.parametrize(
    "mode", [DatasetAccessMode.HISTORICAL_READ_ONLY, DatasetAccessMode.BLOCKED]
)
@pytest.mark.parametrize("change_after_schedule", [False, True])
def test_import_rejects_non_editable_dataset_before_side_effects(
    tmp_path, monkeypatch, kind, mode, change_after_schedule
):
    dataset = Dataset.create(tmp_path / "project")
    source = tmp_path / "images"
    source.mkdir()
    (source / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_text('{"images":[{"id":1,"file_name":"sample.png"}]}')
    worker = (
        RawImportWorker(dataset, source)
        if kind == "raw"
        else CocoImportWorker(dataset, coco, source)
    )
    services = SimpleNamespace(
        app_state=SimpleNamespace(dataset=SimpleNamespace(current_dataset=dataset)),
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
        dataset.set_access_mode(
            mode, reason=reason if mode is DatasetAccessMode.BLOCKED else None
        )

    if not change_after_schedule:
        set_blocked()
    before_index = dataset.index_path.read_bytes()
    before_sources = {
        path.relative_to(dataset.path): path.read_bytes()
        for path in dataset.path.rglob("*")
        if path.is_file() and not path.name.startswith(dataset.index_path.name)
    }

    run_import_worker(window, object(), worker, completed.append, failed.append)

    if change_after_schedule:
        assert len(scheduled) == 1
        set_blocked()
        worker.run()
    else:
        assert scheduled == []
    assert len(failed) == 1
    assert dataset.write_block_reason in failed[0]
    assert completed == []
    assert dataset.index_path.read_bytes() == before_index
    assert before_sources == {
        path.relative_to(dataset.path): path.read_bytes()
        for path in dataset.path.rglob("*")
        if path.is_file() and not path.name.startswith(dataset.index_path.name)
    }
    assert list(dataset.media_dir.iterdir()) == []
    assert list(dataset.annotations_dir.iterdir()) == []


def test_import_worker_for_previous_dataset_cannot_be_scheduled(tmp_path, monkeypatch):
    previous = Dataset.create(tmp_path / "previous")
    active = Dataset.create(tmp_path / "active")
    worker = RawImportWorker(previous, tmp_path)
    services = SimpleNamespace(
        app_state=SimpleNamespace(dataset=SimpleNamespace(current_dataset=active)),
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
    assert failed and "dataset" in failed[0].lower()
