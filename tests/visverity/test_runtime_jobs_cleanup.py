from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from visverity.services.runtime_jobs import BaseWorker, JobQueueManager


class _DummyWorker(BaseWorker):
    pass


class _FakeThreadPool:
    def start(self, _runnable):
        return None


def test_finished_job_removes_descriptor_and_disconnects_manager_callbacks() -> None:
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])

    manager = JobQueueManager(thread_pool=_FakeThreadPool())
    worker = _DummyWorker()
    user_finished_calls: list[str] = []
    queue_finished_calls: list[str] = []

    def on_user_finished(_payload):
        user_finished_calls.append("finished")

    def on_queue_finished(job_id: str, _payload):
        queue_finished_calls.append(job_id)

    worker.finished.connect(on_user_finished)
    manager.job_finished.connect(on_queue_finished)

    job_id = manager.submit_job(worker=worker, category="test")

    assert manager.job_descriptor(job_id) is not None

    worker.finished.emit({"ok": True})

    assert manager.job_descriptor(job_id) is None
    assert len(queue_finished_calls) == 1
    assert len(user_finished_calls) == 1

    worker.finished.emit({"ok": True})

    assert len(queue_finished_calls) == 1
    assert len(user_finished_calls) == 2
