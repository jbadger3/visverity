from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, Slot, Qt
from PySide6.QtWidgets import QMainWindow, QMessageBox, QProgressDialog

from visverity.services.app_services import require_app_services
from visverity.services.runtime_jobs import WorkerRunner
from visverity.importers.base import ImportWorkerBase


def _track_import_runner(window: QMainWindow, runner: WorkerRunner) -> None:
    require_app_services(window).job_registry.active_import_runners.append(runner)


def _untrack_import_runner(window: QMainWindow, runner: WorkerRunner) -> None:
    active = require_app_services(window).job_registry.active_import_runners
    if runner in active:
        active.remove(runner)


def run_import_worker(
    window: QMainWindow,
    worker: ImportWorkerBase,
    on_finished: Callable[[dict[str, Any]], None],
) -> None:
    thread = QThread(window)
    worker.moveToThread(thread)

    progress_dialog = QProgressDialog("Preparing import...", "Cancel", 0, 0, window)
    progress_dialog.setWindowTitle("Import")
    progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
    progress_dialog.setAutoClose(False)
    progress_dialog.setAutoReset(False)
    progress_dialog.setMinimumDuration(0)
    progress_dialog.setValue(0)

    runner = WorkerRunner(
        thread=thread,
        worker=worker,
        progress_dialog=progress_dialog,
    )
    _track_import_runner(window, runner)

    state = {"done": False, "cancel_requested": False}

    class _ImportUiBridge(QObject):
        @Slot(int, int, str)
        def on_progress(self, value: int, total: int, message: str) -> None:
            if state["cancel_requested"]:
                progress_dialog.setLabelText("Canceling import...")
                return
            if total > 0:
                if progress_dialog.maximum() != total:
                    progress_dialog.setRange(0, total)
                progress_dialog.setValue(max(0, min(value, total)))
            else:
                progress_dialog.setRange(0, 0)
            progress_dialog.setLabelText(message)

        @Slot()
        def on_cancel_requested(self) -> None:
            state["cancel_requested"] = True
            progress_dialog.setLabelText("Canceling import...")
            progress_dialog.setCancelButtonText("Canceling...")
            worker.request_cancel()

        @Slot(str)
        def on_failed(self, message: str) -> None:
            cleanup()
            QMessageBox.critical(window, "Import", message)

        @Slot(dict)
        def on_worker_finished(self, payload: dict[str, Any]) -> None:
            cleanup()
            on_finished(payload)

    bridge = _ImportUiBridge(window)

    def cleanup() -> None:
        if state["done"]:
            return
        state["done"] = True
        progress_dialog.close()
        thread.quit()
        progress_dialog.deleteLater()

    def on_thread_finished() -> None:
        _untrack_import_runner(window, runner)
        worker.deleteLater()
        thread.deleteLater()

    thread.started.connect(worker.run)  # type: ignore[attr-defined]
    thread.finished.connect(on_thread_finished)
    progress_dialog.canceled.connect(bridge.on_cancel_requested)
    worker.progress.connect(bridge.on_progress)
    worker.failed.connect(bridge.on_failed)
    worker.finished.connect(bridge.on_worker_finished)

    thread.start()
    progress_dialog.show()
