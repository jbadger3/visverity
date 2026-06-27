from __future__ import annotations

from typing import Any, Callable

from PySide6.QtWidgets import QMainWindow, QMessageBox

from visverity.services.runtime_jobs import JobRegistry, run_tracked_worker_with_progress
from visverity.exporters.base import ExportWorkerBase

def run_export_worker(
    window: QMainWindow,
    job_registry: JobRegistry,
    worker: ExportWorkerBase,
    on_finished: Callable[[dict[str, Any]], None],
) -> None:
    def on_failed(message: str) -> None:
        QMessageBox.critical(window, "Export", message)

    run_tracked_worker_with_progress(
        window=window,
        active_runners=job_registry.active_export_runners,
        worker=worker,
        on_finished=on_finished,
        on_failed=on_failed,
        title="Export",
        preparing_message="Preparing export...",
        canceling_message="Canceling export...",
    )
