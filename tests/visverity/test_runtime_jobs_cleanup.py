from __future__ import annotations

from threading import Event

from PySide6.QtCore import QEventLoop, QThread, QTimer
from PySide6.QtWidgets import QApplication, QMainWindow

from visverity.services.runtime_jobs import (
    BaseWorker, JobQueueManager, ProgressDialogConfig, RuntimeJobsService, SignalWorker, _RuntimeJobProgressDialog,
)


class _DummyWorker(BaseWorker):
    pass


class _FakeThreadPool:
    def start(self, _runnable):
        return None


def test_signal_worker_stays_tracked_until_later_completion_on_gui_thread():
    app = QApplication.instance() or QApplication([])
    threads = []

    class Worker(SignalWorker):
        def run(self):
            threads.append(QThread.currentThread())

    worker = Worker(cancelable=False)
    service = RuntimeJobsService()
    finished = []
    failed = []
    job_id = service.submit_worker(
        worker=worker, category="oxen_commit",
        on_finished=finished.append, on_failed=failed.append,
    )
    assert threads == []
    app.processEvents()
    assert threads == [app.thread()]
    assert service.job_descriptor(job_id).state.value == "running"
    assert service.cancel_job(job_id) is False
    assert finished == []
    worker.finished.emit({"committed": True})
    assert finished == [{"committed": True}]
    assert failed == []
    assert service.active_jobs() == []


def test_signal_worker_startup_failure_uses_normal_job_failure_cleanup():
    app = QApplication.instance() or QApplication([])

    class Worker(SignalWorker):
        def run(self):
            raise RuntimeError("could not submit repository request")

    service = RuntimeJobsService()
    finished, failed = [], []
    service.submit_worker(
        worker=Worker(cancelable=False), category="oxen_commit",
        on_finished=finished.append, on_failed=failed.append,
    )
    app.processEvents()
    assert finished == []
    assert failed == ["could not submit repository request"]
    assert service.active_jobs() == []


def test_finished_job_removes_descriptor_and_disconnects_manager_callbacks() -> None:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])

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


def test_non_cancelable_job_ignores_all_cancel_requests() -> None:
    app = QApplication.instance() or QApplication([])
    manager = JobQueueManager(thread_pool=_FakeThreadPool())
    worker = BaseWorker(cancelable=False)
    job_id = manager.submit_job(worker=worker, category="checkout")

    assert manager.cancel_job(job_id) is False
    manager.cancel_all()
    worker.request_cancel()
    worker.check_interruption_points()
    assert manager.job_descriptor(job_id).state.value == "pending"
    worker.finished.emit({})
    assert manager.active_jobs() == []


def test_non_cancelable_dialog_blocks_dismissal_and_window_close() -> None:
    app = QApplication.instance() or QApplication([])
    window = QMainWindow()
    window.show()
    dialog = _RuntimeJobProgressDialog(
        ProgressDialogConfig(window, "Checkout", "Working...", "", cancelable=False), window,
    )
    dialog.show()
    app.processEvents()
    assert dialog._cancel_button.isHidden()
    dialog.reject()
    assert dialog.isVisible()
    assert not dialog.close()
    assert not window.close()
    dialog.complete(succeeded=True)
    app.processEvents()
    assert not dialog.isVisible()
    assert not window.isVisible()
    window.deleteLater()


def test_real_worker_callbacks_and_progress_ui_run_on_gui_thread() -> None:
    app = QApplication.instance() or QApplication([])
    release = Event()
    loop = QEventLoop()
    threads = []
    failures = []

    class Worker(BaseWorker):
        def run(self):
            self.progress.emit(0, 0, "Working...")
            if not release.wait(5):
                raise RuntimeError("GUI did not release worker")
            self.finished.emit({})

    service = RuntimeJobsService()
    window = QMainWindow()

    def finished(payload):
        threads.append(QThread.currentThread())
        loop.quit()

    def failed(message):
        failures.append(message)
        loop.quit()

    job_id = service.submit_worker_with_progress(
        window=window, worker=Worker(cancelable=False), category="test",
        on_finished=finished, on_failed=failed, title="Test", preparing_message="Starting...", canceling_message="",
    )
    assert service.cancel_job(job_id) is False
    QTimer.singleShot(0, release.set)
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    timeout.start(10000)
    loop.exec()
    timeout.stop()
    assert failures == []
    assert threads == [app.thread()]
    assert service.active_jobs() == []
    assert service._progress_ui_manager._dialogs == {}
    window.close()
