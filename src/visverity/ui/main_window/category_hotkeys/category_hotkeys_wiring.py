from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QApplication, QMainWindow

from visverity.app_state import AppState
from visverity.ui.main_window.category_hotkeys.category_hotkeys import _CategoryNumpadHotkeyFilter


def refresh_category_hotkeys(window: QMainWindow) -> None:
    hotkey_filter = getattr(window, "_category_numpad_hotkey_filter", None)
    if isinstance(hotkey_filter, _CategoryNumpadHotkeyFilter):
        hotkey_filter.refresh_available_categories()


def wire_category_hotkeys(
    app: QApplication,
    window: QMainWindow,
    app_state: AppState,
    categories_list_controller: Callable[[QMainWindow, AppState], object],
) -> None:
    hotkey_filter = _CategoryNumpadHotkeyFilter(
        window,
        app_state,
        categories_list_controller,
    )
    hotkey_filter.refresh_available_categories()
    app.installEventFilter(hotkey_filter)
    window._category_numpad_hotkey_filter = hotkey_filter
