from __future__ import annotations

from PySide6.QtWidgets import QMainWindow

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

