from __future__ import annotations

from typing import Any, Callable

from PySide6.QtWidgets import QMainWindow, QMessageBox

from visverity.services.runtime_jobs import (
    RuntimeJobsService,
    run_tracked_worker_with_progress,
)
from visverity.exporters.base import ExportWorkerBase


def run_export_worker(
    window: QMainWindow,
    runtime_jobs: RuntimeJobsService,
    worker: ExportWorkerBase,
    on_finished: Callable[[dict[str, Any]], None],
) -> None:
    def on_failed(message: str) -> None:
        QMessageBox.critical(window, "Export", message)

    run_tracked_worker_with_progress(
        window=window,
        runtime_jobs=runtime_jobs,
        worker=worker,
        category="export",
        on_finished=on_finished,
        on_failed=on_failed,
        title="Export",
        preparing_message="Preparing export...",
        canceling_message="Canceling export...",
    )
