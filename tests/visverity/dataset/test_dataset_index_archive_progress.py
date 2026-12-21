from __future__ import annotations

from pathlib import Path

from visverity.dataset.index_archive_worker import DatasetIndexArchiveWorker
from visverity.dataset.dataset import Dataset
from visverity.dataset.schema import TABLE_NAMES


def _dataset(tmp_path: Path) -> Dataset:
    dataset = Dataset.create(tmp_path / "demo")
    index = dataset.get_index()
    try:
        index.upsert_media(rel_path="media/a.png", width=1, height=1)
    finally:
        index.close()
    return dataset


def test_archive_reports_progress_per_table_and_row_chunks(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    events: list[tuple[int, int, str]] = []

    dataset.archive_dataset_index(
        progress=lambda done, total, message: events.append((done, total, message))
    )

    assert events[0][:2] == (0, len(TABLE_NAMES))
    assert events[-1] == (
        len(TABLE_NAMES),
        len(TABLE_NAMES),
        "Dataset index export complete",
    )
    assert any("media: 1/1 rows" in message for _done, _total, message in events)
    assert (dataset.metadata_dir / "media.csv").exists()


def test_worker_exports_index_and_emits_progress_then_finished(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    (dataset.metadata_dir / "media.csv").unlink(missing_ok=True)
    worker = DatasetIndexArchiveWorker(dataset)
    progress: list[tuple[int, int, str]] = []
    finished: list[dict] = []
    worker.progress.connect(
        lambda done, total, message: progress.append((done, total, message))
    )
    worker.finished.connect(finished.append)

    worker.run()

    assert finished == [{}]
    assert progress[-1][0] == progress[-1][1] == len(TABLE_NAMES)
    assert (dataset.metadata_dir / "media.csv").exists()


def test_commit_export_worker_ignores_cancellation(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    worker = DatasetIndexArchiveWorker(dataset)
    finished: list[dict] = []
    worker.finished.connect(finished.append)
    worker.request_cancel()

    worker.run()

    assert worker.cancelable is False
    assert finished == [{}]
    assert (dataset.metadata_dir / "media.csv").exists()
