from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMainWindow, QSplitter

from visverity.state.app_state import AppState


class MainWindowController:
    """High-level main-window lifecycle and wiring coordinator.

    This starts as a small scaffold so we can migrate wiring from app.py in
    controlled slices.
    """

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
    ) -> None:
        self._window = window
        self._app_state = app_state
        self._wired = False

    @property
    def is_wired(self) -> bool:
        return self._wired

    def wire(self) -> None:
        """Mark the controller as wired.

        This method is intentionally idempotent so repeated composition-root
        calls are safe during staged refactors.
        """
        self._wired = True

    def show_main_window(self) -> None:
        self._window.show()
        QTimer.singleShot(0, self.apply_default_splitter_sizes)

    def apply_default_splitter_sizes(self) -> None:
        splitter = self._window.findChild(QSplitter, "splitter")
        if splitter is None or splitter.count() < 3:
            return

        total = splitter.width()
        if total <= 0:
            return

        quarter = max(1, total // 4)
        half = max(1, total - (quarter * 2))
        splitter.setSizes([quarter, half, quarter])
