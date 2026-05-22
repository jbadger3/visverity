from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QObject, QThread
from PySide6.QtWidgets import QProgressDialog

from visverity.services.ui_controller_registry import UIHandles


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

    sam2_controller: Any | None = None
    sam2_controller_loading: bool = False
    ui: UIHandles = field(default_factory=UIHandles)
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
