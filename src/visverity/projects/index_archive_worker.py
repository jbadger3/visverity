from __future__ import annotations

from PySide6.QtCore import Slot

from visverity.projects.project import Project
from visverity.services.runtime_jobs import BaseWorker


class ProjectIndexArchiveWorker(BaseWorker):
    """Exports the project index tables to the metadata CSVs off the UI thread."""

    def __init__(self, project: Project) -> None:
        super().__init__(cancelable=False)
        self._project = project

    @Slot()
    def run(self) -> None:
        def report(done: int, total: int, message: str) -> None:
            self.check_interruption_points()
            self.progress.emit(done, total, message)

        self._project.archive_project_index(progress=report)
        self.finished.emit({})
