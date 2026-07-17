from __future__ import annotations

from typing import Any, Callable

from PySide6.QtWidgets import QMainWindow

from visverity.services.runtime_jobs import RuntimeJobsService, run_tracked_worker_with_progress
from visverity.importers.base import ImportWorkerBase

def run_import_worker(
    window: QMainWindow,
    runtime_jobs: RuntimeJobsService,
    worker: ImportWorkerBase,
    on_finished: Callable[[dict[str, Any]], None],
    on_failed: Callable[[str], None],
) -> None:
    run_tracked_worker_with_progress(
        window=window,
        runtime_jobs=runtime_jobs,
        worker=worker,
        category="import",
        on_finished=on_finished,
        on_failed=on_failed,
        title="Import",
        preparing_message="Preparing import...",
        canceling_message="Canceling import...",
    )
