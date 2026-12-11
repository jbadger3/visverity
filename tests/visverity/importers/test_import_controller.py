from types import SimpleNamespace

import pytest

from visverity.importers import import_controller
from visverity.importers.coco import CocoImportWorker
from visverity.importers.import_controller import run_import_worker
from visverity.importers.raw import RawImportWorker
from visverity.projects.project import Project, ProjectAccessMode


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
    assert (project.media_dir / "images" / "sample.png").read_bytes() == b"image"
    assert progress[-1] == (0, 0, "Import complete.")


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
