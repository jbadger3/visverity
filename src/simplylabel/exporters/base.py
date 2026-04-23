from __future__ import annotations

from PySide6.QtCore import QObject, Signal, Slot


class ExportWorkerBase(QObject):
    progress = Signal(int, int, str)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._cancel_requested = False

    @Slot()
    def request_cancel(self) -> None:
        self._cancel_requested = True

    def _is_canceled(self) -> bool:
        return self._cancel_requested
