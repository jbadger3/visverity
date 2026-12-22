from __future__ import annotations

from threading import Event
import logging
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEventLoop, QThread, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMainWindow

from visverity.services.runtime_jobs import (
    BaseWorker,
    JobQueueManager,
    ProgressDialogConfig,
    RuntimeJobsService,
    SignalWorker,
    _RuntimeJobProgressDialog,
    WorkerRunnable,
)


class _DummyWorker(BaseWorker):
    pass


class _FakeThreadPool:
    def start(self, _runnable):
        return None


def test_worker_exception_is_logged_once_with_job_identity(caplog):
    class Worker(BaseWorker):
        def run(self):
            raise ValueError("worker failure")

    worker = Worker()
    manager = JobQueueManager(thread_pool=_FakeThreadPool())
    job_id = manager.register_job(worker=worker, category="test")
    with caplog.at_level(logging.ERROR, logger="visverity.services.runtime_jobs"):
        WorkerRunnable(
            worker=worker,
            on_started=lambda: None,
            on_implicit_failure=lambda message: None,
        ).run()
    errors = [
        record
        for record in caplog.records
        if record.getMessage() == "Background worker failed"
    ]
    assert len(errors) == 1
    assert errors[0].fields["job_id"] == job_id
    assert errors[0].exc_info[0] is ValueError
    assert manager.active_jobs() == []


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
        worker=worker,
        category="oxen_commit",
        on_finished=finished.append,
        on_failed=failed.append,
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
        worker=Worker(cancelable=False),
        category="oxen_commit",
        on_finished=finished.append,
        on_failed=failed.append,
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

    job_id = manager.register_job(worker=worker, category="test")

    assert manager.job_descriptor(job_id) is not None

    worker.finished.emit({"ok": True})

    assert manager.job_descriptor(job_id) is None
    assert len(queue_finished_calls) == 1
    assert len(user_finished_calls) == 1

    worker.finished.emit({"ok": True})

    assert len(queue_finished_calls) == 1
    assert len(user_finished_calls) == 2


def test_non_cancelable_job_ignores_all_cancel_requests() -> None:
    _app = QApplication.instance() or QApplication([])
    manager = JobQueueManager(thread_pool=_FakeThreadPool())
    worker = BaseWorker(cancelable=False)
    job_id = manager.register_job(worker=worker, category="checkout")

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
        ProgressDialogConfig(window, "Checkout", "Working...", "", cancelable=False),
        window,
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
        window=window,
        worker=Worker(cancelable=False),
        category="test",
        on_finished=finished,
        on_failed=failed,
        title="Test",
        preparing_message="Starting...",
        canceling_message="",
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


@pytest.mark.parametrize("fails", [False, True])
def test_worker_stays_active_until_return_and_is_destroyed_on_owner_thread(
    qtbot, fails
):
    app = QApplication.instance() or QApplication([])
    release = Event()
    signaled = Event()
    destroyed = []
    completed = []
    failed = []

    class Worker(BaseWorker):
        def __init__(self):
            super().__init__()
            self.destroyed.connect(
                lambda: destroyed.append(QThread.currentThread() == app.thread()),
                Qt.ConnectionType.DirectConnection,
            )

        def run(self):
            if fails:
                self.failed.emit("failed")
            else:
                self.finished.emit({"ok": True})
            signaled.set()
            if not release.wait(5):
                raise RuntimeError("test did not release worker")

    service = RuntimeJobsService()
    job_id = service.submit_worker(
        worker=Worker(),
        category="test",
        on_finished=completed.append,
        on_failed=failed.append,
    )
    try:
        qtbot.waitUntil(signaled.is_set)
        qtbot.waitUntil(
            lambda: (
                service.job_descriptor(job_id) is None
                or service.job_descriptor(job_id).result_payload is not None
                or service.job_descriptor(job_id).failure_message is not None
            )
        )
        assert service.active_jobs()
        assert completed == []
        assert failed == []
    finally:
        release.set()
    qtbot.waitUntil(lambda: not service.active_jobs())
    qtbot.waitUntil(lambda: bool(destroyed))
    assert completed == ([] if fails else [{"ok": True}])
    assert failed == (["failed"] if fails else [])
    assert destroyed == [True]


def test_cancelled_worker_reports_failure_after_return(qtbot):
    started = Event()
    release = Event()
    failed = []

    class Worker(BaseWorker):
        def run(self):
            started.set()
            if not release.wait(5):
                raise RuntimeError("test did not release worker")
            self.check_interruption_points()

    service = RuntimeJobsService()
    job_id = service.submit_worker(
        worker=Worker(),
        category="test",
        on_finished=lambda _: pytest.fail("cancelled worker finished successfully"),
        on_failed=failed.append,
    )
    try:
        qtbot.waitUntil(started.is_set)
        assert service.cancel_job(job_id)
        assert service.active_jobs()
    finally:
        release.set()
    qtbot.waitUntil(lambda: not service.active_jobs())
    assert failed == ["Job canceled by user."]


@pytest.mark.parametrize("fails", [False, True])
def test_signal_worker_local_phase_waits_for_worker_return(qtbot, fails):
    app = QApplication.instance() or QApplication([])
    release = Event()
    signaled = Event()
    completed = []
    failed = []
    destroyed = []
    operation = SignalWorker()

    class Worker(BaseWorker):
        def __init__(self):
            super().__init__()
            self.destroyed.connect(
                lambda: destroyed.append(QThread.currentThread() == app.thread()),
                Qt.ConnectionType.DirectConnection,
            )

        def run(self):
            if fails:
                self.failed.emit("failed")
            else:
                self.finished.emit({"ok": True})
            signaled.set()
            if not release.wait(5):
                raise RuntimeError("test did not release worker")

    operation.run_local(Worker(), on_finished=completed.append, on_failed=failed.append)
    try:
        qtbot.waitUntil(signaled.is_set)
        qtbot.wait(10)
        assert completed == []
        assert failed == []
        assert operation._local_worker is not None
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(completed or failed))
    qtbot.waitUntil(lambda: bool(destroyed))
    assert completed == ([] if fails else [{"ok": True}])
    assert failed == (["failed"] if fails else [])
    assert destroyed == [True]


def test_signal_worker_stays_active_if_it_finishes_during_local_phase(qtbot):
    release = Event()
    started = Event()
    completed = []

    class LocalWorker(BaseWorker):
        def run(self):
            started.set()
            if not release.wait(5):
                raise RuntimeError("test did not release worker")
            self.finished.emit({})

    class Operation(SignalWorker):
        def run(self):
            self.run_local(
                LocalWorker(), on_finished=lambda _: None, on_failed=pytest.fail
            )
            self.finished.emit({"ok": True})

    service = RuntimeJobsService()
    service.submit_worker(
        worker=Operation(),
        category="test",
        on_finished=completed.append,
        on_failed=pytest.fail,
    )
    try:
        qtbot.waitUntil(started.is_set)
        assert service.active_jobs()
        assert completed == []
    finally:
        release.set()
    qtbot.waitUntil(lambda: not service.active_jobs())
    assert completed == [{"ok": True}]


def test_progress_dialog_fits_updated_multiline_status_and_long_paths() -> None:
    app = QApplication.instance() or QApplication([])
    window = QMainWindow()
    dialog = _RuntimeJobProgressDialog(
        ProgressDialogConfig(
            window, "Import", "Preparing...", "", show_output_panel=True
        ),
        window,
    )
    try:
        window.resize(900, 900)
        window.show()
        app.processEvents()
        dialog.show()
        app.processEvents()
        initial_height = dialog.height()
        message = (
            "Staging media with Oxen\n" + "nested_directory/" * 30 + "<image>.png\n"
        )
        message += "\n".join(
            f"Completed staging target {number} of 12" for number in range(1, 10)
        )
        dialog.setLabelText(message)
        app.processEvents()
        assert not dialog._label.acceptRichText()
        assert dialog._label.toPlainText() == message
        assert dialog._label.height() >= dialog._label.document().size().height()
        assert dialog.height() > initial_height
        assert dialog._label.geometry().bottom() < dialog._progress_bar.geometry().top()
        assert dialog.width() <= app.primaryScreen().availableGeometry().width()
    finally:
        dialog.complete(succeeded=True)
        window.close()


def test_progress_dialog_wraps_filenames_without_spaces() -> None:
    app = QApplication.instance() or QApplication([])
    window = QMainWindow()
    dialog = _RuntimeJobProgressDialog(
        ProgressDialogConfig(
            window, "Import", "Preparing...", "", show_output_panel=True
        ),
        window,
    )
    try:
        dialog.show()
        message = (
            "Staging media/" + "long_image_name_" * 15 + "<sample>.png with Oxen...\n"
        )
        message += "1 of 3 staging targets completed."
        dialog.setLabelText(message)
        for expanded in (False, True, False):
            dialog._toggle_button.setChecked(expanded)
            app.processEvents()
            document = dialog._label.document()
            assert document.toPlainText() == message
            assert document.size().width() <= dialog._label.viewport().width()
            assert document.size().height() <= dialog._label.viewport().height()
            block = document.begin()
            while block.isValid():
                text_layout = block.layout()
                for line_number in range(text_layout.lineCount()):
                    assert (
                        text_layout.lineAt(line_number).naturalTextWidth()
                        <= dialog._label.viewport().width()
                    )
                block = block.next()
            assert (
                dialog._label.geometry().bottom()
                < dialog._progress_bar.geometry().top()
            )
    finally:
        dialog.complete(succeeded=True)
        window.close()


def test_progress_dialog_elapsed_time_is_independent_of_phase_and_stops_on_completion() -> (
    None
):
    _app = QApplication.instance() or QApplication([])
    window = QMainWindow()
    dialog = _RuntimeJobProgressDialog(
        ProgressDialogConfig(window, "Import", "Preparing...", ""), window
    )
    try:
        assert dialog._elapsed_timer.isActive()
        assert dialog._elapsed_label.text() == "Elapsed: 00:00"
        dialog._elapsed_clock = SimpleNamespace(elapsed=lambda: 65000)
        dialog._update_elapsed()
        assert dialog._elapsed_label.text() == "Elapsed: 01:05"
        dialog.setLabelText("Staging media with Oxen...")
        assert dialog._elapsed_label.text() == "Elapsed: 01:05"
        dialog._elapsed_clock = SimpleNamespace(elapsed=lambda: 3661000)
        dialog._update_elapsed()
        assert dialog._elapsed_label.text() == "Elapsed: 01:01:01"
        dialog.complete(succeeded=False)
        assert not dialog._elapsed_timer.isActive()
    finally:
        dialog.complete(succeeded=False)
        window.close()


def test_progress_dialog_reserves_status_height_with_themed_padding() -> None:
    app = QApplication.instance() or QApplication([])
    window = QMainWindow()
    dialog = _RuntimeJobProgressDialog(
        ProgressDialogConfig(
            window,
            "Import",
            "Preparing...",
            "",
            show_output_panel=True,
            cancelable=False,
        ),
        window,
    )
    try:
        dialog.setStyleSheet("QTextEdit { padding: 8px; font-size: 16px; }")
        dialog.show()
        dialog.setLabelText(
            "Staging media with Oxen...\n1 of 3 staging targets completed."
        )
        for expanded in (False, True, False):
            dialog._toggle_button.setChecked(expanded)
            app.processEvents()
            assert (
                dialog._label.document().size().height()
                <= dialog._label.viewport().height()
            )
            assert (
                dialog._label.viewport().height()
                >= 3 * dialog._label.fontMetrics().lineSpacing()
            )
            assert (
                abs(
                    dialog._elapsed_label.geometry().center().y()
                    - dialog._toggle_button.geometry().center().y()
                )
                <= 1
            )
            assert (
                dialog._progress_bar.geometry().bottom()
                < dialog._elapsed_label.geometry().top()
            )
            assert (
                dialog._elapsed_label.geometry().right()
                < dialog._toggle_button.geometry().left()
            )
    finally:
        dialog.complete(succeeded=True)
        window.close()


def test_import_staging_counts_only_acknowledged_targets_and_preserves_output(
    tmp_path,
) -> None:
    from visverity.importers.import_controller import _ImportJob

    _app = QApplication.instance() or QApplication([])
    requests = []
    manager = SimpleNamespace(
        active_repo_path=tmp_path.resolve(),
        request=lambda action, data, **callbacks: requests.append(
            (action, data, callbacks)
        ),
    )
    worker = _ImportJob(_DummyWorker(), manager)
    progress, output, finished, failed = [], [], [], []
    worker.progress.connect(lambda *args: progress.append(args))
    worker.output.connect(lambda *args: output.append(args))
    worker.finished.connect(finished.append)
    worker.failed.connect(failed.append)
    targets = [str(tmp_path / "media"), str(tmp_path / "metadata")]
    worker._prepared({"dataset_path": str(tmp_path), "oxen_stage_paths": targets})
    assert len(requests) == 1
    assert progress[-1] == (
        0,
        0,
        "Staging media with Oxen...\n0 of 2 staging targets completed.",
    )
    requests[0][2]["on_output"]("oxen added files\n")
    assert output == [("stderr", "oxen added files\n")]
    requests[0][2]["on_finished"]({})
    assert len(requests) == 2
    assert progress[-1] == (
        0,
        0,
        "Staging metadata with Oxen...\n1 of 2 staging targets completed.",
    )
    assert finished == []
    requests[1][2]["on_finished"]({})
    assert progress[-1] == (0, 0, "Import complete. 2 of 2 staging targets completed.")
    assert finished == [{"dataset_path": str(tmp_path), "oxen_staged": True}]
    assert failed == []


def test_import_staging_failure_reports_only_completed_targets(tmp_path) -> None:
    from visverity.importers.import_controller import _ImportJob

    _app = QApplication.instance() or QApplication([])
    requests = []
    manager = SimpleNamespace(
        active_repo_path=tmp_path.resolve(),
        request=lambda action, data, **callbacks: requests.append(callbacks),
    )
    worker = _ImportJob(_DummyWorker(), manager)
    failed, finished = [], []
    worker.failed.connect(failed.append)
    worker.finished.connect(finished.append)
    worker._prepared(
        {
            "dataset_path": str(tmp_path),
            "oxen_stage_paths": [str(tmp_path / "media"), str(tmp_path / "metadata")],
        }
    )
    requests[0]["on_finished"]({})
    requests[1]["on_failed"]("disk full")
    assert len(failed) == 1
    assert "1 of 2 staging targets completed" in failed[0]
    assert "partially staged" in failed[0]
    assert "disk full" in failed[0]
    assert finished == []
