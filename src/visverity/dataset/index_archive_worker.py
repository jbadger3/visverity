from __future__ import annotations

from PySide6.QtCore import Slot

from visverity.dataset.dataset import Dataset
from visverity.services.runtime_jobs import BaseWorker


class DatasetIndexArchiveWorker(BaseWorker):
    """Exports the dataset index tables to the metadata CSVs off the UI thread."""

    def __init__(self, dataset: Dataset) -> None:
        super().__init__(cancelable=False)
        self._dataset = dataset

    @Slot()
    def run(self) -> None:
        def report(done: int, total: int, message: str) -> None:
            self.check_interruption_points()
            self.progress.emit(done, total, message)

        self._dataset.archive_dataset_index(progress=report)
        self.finished.emit({})


class DatasetOpenWorker(BaseWorker):
    """Prepare an editable or historical dataset off the UI thread."""

    def __init__(
        self,
        path: str,
        *,
        allow_upgrade: bool = False,
        allow_recovery: bool = False,
        historical: bool = False,
        defer_upgrade: bool = False,
    ) -> None:
        super().__init__(cancelable=not allow_upgrade)
        self._path = path
        self._allow_upgrade = allow_upgrade
        self._allow_recovery = allow_recovery
        self._historical = historical
        self._defer_upgrade = defer_upgrade

    @Slot()
    def run(self) -> None:
        def report(done: int, total: int, message: str) -> None:
            self.check_interruption_points()
            self.progress.emit(done, total, message)

        self.check_interruption_points()
        dataset = Dataset.open(
            self._path,
            progress=report,
            allow_upgrade=self._allow_upgrade,
            allow_recovery=self._allow_recovery,
            historical=self._historical,
            defer_upgrade=self._defer_upgrade,
        )
        self.check_interruption_points()
        self.finished.emit({"dataset": dataset})
