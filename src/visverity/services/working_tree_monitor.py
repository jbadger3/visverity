"""Collapses the many writes the app makes to the working tree into occasional 'it changed' signals."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator

from PySide6.QtCore import QObject, QTimer, Signal, Slot

DEFAULT_INTERVAL_MS = 1000


class WorkingTreeMonitor(QObject):
    """Throttles notify() calls into at most one workingTreeChanged signal per interval.

    notify() is safe from any thread. hold()/release() suppress the signal while a bulk operation such as an
    import runs, then emit once when the last hold is released.
    """

    workingTreeChanged = Signal()
    _requested = (
        Signal()
    )  # hops from a worker thread onto the thread that owns this object

    def __init__(
        self, parent: QObject | None = None, interval_ms: int = DEFAULT_INTERVAL_MS
    ) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._emit_if_idle)
        self._lock = threading.Lock()
        self._request_queued = False
        self._holds = 0
        self._dirty = False
        self._requested.connect(self._arm)

    def notify(self) -> None:
        """Record that project files may have changed."""
        with self._lock:
            if self._request_queued:
                return
            self._request_queued = True
        self._requested.emit()

    def hold(self) -> None:
        self._holds += 1

    def release(self) -> None:
        """End one hold; a change recorded meanwhile is announced once the last hold ends."""
        if self._holds == 0:
            return
        self._holds -= 1
        if self._holds == 0 and self._dirty:
            self._dirty = False
            self._arm()

    @contextmanager
    def bulk(self) -> Iterator[None]:
        self.hold()
        try:
            yield
        finally:
            self.release()

    @Slot()
    def _arm(self) -> None:
        with self._lock:
            self._request_queued = False
        if self._holds > 0:
            self._dirty = True
        elif not self._timer.isActive():
            # Not restarted on later calls, so steady autosaves still produce a signal every interval.
            self._timer.start()

    def _emit_if_idle(self) -> None:
        if self._holds > 0:
            self._dirty = True
            return
        self.workingTreeChanged.emit()
