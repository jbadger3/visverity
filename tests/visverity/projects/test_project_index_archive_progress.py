from __future__ import annotations

from pathlib import Path

from visverity.projects.index_archive_worker import ProjectIndexArchiveWorker
from visverity.projects.project import Project
from visverity.projects.schema import TABLE_NAMES


def _project(tmp_path: Path) -> Project:
    project = Project.create(tmp_path / "demo")
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/a.png", width=1, height=1)
    finally:
        index.close()
    return project


def test_archive_reports_progress_per_table_and_row_chunks(tmp_path: Path) -> None:
    project = _project(tmp_path)
    events: list[tuple[int, int, str]] = []

    project.archive_project_index(
        progress=lambda done, total, message: events.append((done, total, message))
    )

    assert events[0][:2] == (0, len(TABLE_NAMES))
    assert events[-1] == (
        len(TABLE_NAMES),
        len(TABLE_NAMES),
        "Project index export complete",
    )
    assert any("media: 1/1 rows" in message for _done, _total, message in events)
    assert (project.metadata_dir / "media.csv").exists()


def test_worker_exports_index_and_emits_progress_then_finished(tmp_path: Path) -> None:
    project = _project(tmp_path)
    (project.metadata_dir / "media.csv").unlink(missing_ok=True)
    worker = ProjectIndexArchiveWorker(project)
    progress: list[tuple[int, int, str]] = []
    finished: list[dict] = []
    worker.progress.connect(
        lambda done, total, message: progress.append((done, total, message))
    )
    worker.finished.connect(finished.append)

    worker.run()

    assert finished == [{}]
    assert progress[-1][0] == progress[-1][1] == len(TABLE_NAMES)
    assert (project.metadata_dir / "media.csv").exists()


def test_commit_export_worker_ignores_cancellation(tmp_path: Path) -> None:
    project = _project(tmp_path)
    worker = ProjectIndexArchiveWorker(project)
    finished: list[dict] = []
    worker.finished.connect(finished.append)
    worker.request_cancel()

    worker.run()

    assert worker.cancelable is False
    assert finished == [{}]
    assert (project.metadata_dir / "media.csv").exists()
