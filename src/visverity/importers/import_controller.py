from __future__ import annotations

from typing import Any, Callable
from pathlib import Path

from PySide6.QtWidgets import QMainWindow

from visverity.services.runtime_jobs import RuntimeJobsService, SignalWorker, run_tracked_worker_with_progress
from visverity.importers.base import ImportWorkerBase

class _ImportJob(SignalWorker):
    def __init__(self, worker, manager):
        super().__init__(cancelable=False)
        self._worker = worker
        self._manager = manager
        self._payload = {}
        self._targets = iter(())

    def run(self):
        self.run_local(self._worker, on_finished=self._prepared, on_failed=self.failed.emit)

    def _prepared(self, payload):
        self._payload = payload
        if self._manager.active_repo_path != Path(payload["project_path"]).resolve():
            self._staging_failed("The active repository changed during import.")
            return
        self._targets = iter(payload.pop("oxen_stage_paths", []))
        self._stage_next({})

    def _stage_next(self, result):
        target = next(self._targets, None)
        if target is None:
            self._payload["oxen_staged"] = True
            self.finished.emit(self._payload)
            return
        self.progress.emit(0, 0, f"Adding {target}")
        self._manager.request(
            "add", {"path": target}, on_finished=self._stage_next, on_failed=self._staging_failed,
            on_output=lambda text: self.output.emit("stderr", text),
        )

    def _staging_failed(self, message):
        self.failed.emit(f"Files were imported, but staging did not finish. Some files may be staged.\n{message}")

def run_import_worker(
    window: QMainWindow,
    runtime_jobs: RuntimeJobsService,
    worker: ImportWorkerBase,
    on_finished: Callable[[dict[str, Any]], None],
    on_failed: Callable[[str], None],
) -> None:
    worker.stage_with_oxen = True
    worker.cancelable = False
    run_tracked_worker_with_progress(
        window=window,
        runtime_jobs=runtime_jobs,
        worker=_ImportJob(worker, getattr(window, "_require_services")().oxen_manager),
        category="import",
        on_finished=on_finished,
        on_failed=on_failed,
        title="Import",
        preparing_message="Preparing import...",
        canceling_message="Canceling import...",
        show_output_panel=True,
    )
