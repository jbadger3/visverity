from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from PySide6.QtCore import QObject, QThread, Qt, Slot
from PySide6.QtWidgets import QMainWindow, QProgressDialog

if TYPE_CHECKING:
    from visverity.sam.sam_controller import SamController


@dataclass(slots=True)
class AnnotationCacheRuntime:
    """Runtime state for annotation cache work that should not live on QMainWindow."""

    bridge: QObject | None = None
    executor: ThreadPoolExecutor | None = None
    request_id: int = 0
    bridge_connected: bool = False
    future: Future[Any] | None = None


@dataclass(slots=True)
class WorkerRunner:
    """Tracks a background worker tuple with explicit names."""

    thread: QThread
    worker: QObject
    progress_dialog: QProgressDialog


@dataclass(slots=True)
class JobRegistry:
    """Tracks async import/export workers independently of the main window."""

    active_import_runners: list[WorkerRunner] = field(default_factory=list)
    active_export_runners: list[WorkerRunner] = field(default_factory=list)


@dataclass(slots=True)
class RuntimeDependencies:
    """Aggregates runtime handles that were previously stored on QMainWindow."""

    sam_controller: SamController | None = None
    sam_controller_loading: bool = False
    cache: AnnotationCacheRuntime = field(default_factory=AnnotationCacheRuntime)
    jobs: JobRegistry = field(default_factory=JobRegistry)


class RuntimeJobsService:
    """Manages lifecycle of background import/export workers."""

    def __init__(self, job_registry: JobRegistry) -> None:
        self._job_registry = job_registry

    def cancel_tracked_runners(self) -> None:
        for runner in list(self._job_registry.active_import_runners):
            request_cancel = getattr(runner.worker, "request_cancel", None)
            if callable(request_cancel):
                request_cancel()
            runner.progress_dialog.close()

        for runner in list(self._job_registry.active_export_runners):
            request_cancel = getattr(runner.worker, "request_cancel", None)
            if callable(request_cancel):
                request_cancel()
            runner.progress_dialog.close()


def run_tracked_worker_with_progress(
    *,
    window: QMainWindow,
    active_runners: list[WorkerRunner],
    worker: QObject,
    on_finished: Callable[[dict[str, Any]], None],
    on_failed: Callable[[str], None],
    title: str,
    preparing_message: str,
    canceling_message: str,
) -> None:
    """Run a worker in a QThread with modal progress and registry tracking."""

    thread = QThread(window)
    worker.moveToThread(thread)

    progress_dialog = QProgressDialog(preparing_message, "Cancel", 0, 0, window)
    progress_dialog.setWindowTitle(title)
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
    active_runners.append(runner)

    state = {"done": False, "cancel_requested": False}

    class _WorkerUiBridge(QObject):
        @Slot(int, int, str)
        def on_progress(self, value: int, total: int, message: str) -> None:
            if state["cancel_requested"]:
                progress_dialog.setLabelText(canceling_message)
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
            progress_dialog.setLabelText(canceling_message)
            progress_dialog.setCancelButtonText("Canceling...")
            request_cancel = getattr(worker, "request_cancel", None)
            if callable(request_cancel):
                request_cancel()

        @Slot(str)
        def on_worker_failed(self, message: str) -> None:
            cleanup()
            on_failed(message)

        @Slot(dict)
        def on_worker_finished(self, payload: dict[str, Any]) -> None:
            cleanup()
            on_finished(payload)

    bridge = _WorkerUiBridge(window)

    def cleanup() -> None:
        if state["done"]:
            return
        state["done"] = True
        progress_dialog.close()
        thread.quit()
        progress_dialog.deleteLater()

    def on_thread_finished() -> None:
        if runner in active_runners:
            active_runners.remove(runner)
        worker.deleteLater()
        thread.deleteLater()

    thread.started.connect(worker.run)  # type: ignore[attr-defined]
    thread.finished.connect(on_thread_finished)
    progress_dialog.canceled.connect(bridge.on_cancel_requested)
    worker.progress.connect(bridge.on_progress)  # type: ignore[attr-defined]
    worker.failed.connect(bridge.on_worker_failed)  # type: ignore[attr-defined]
    worker.finished.connect(bridge.on_worker_finished)  # type: ignore[attr-defined]

    thread.start()
    progress_dialog.show()
