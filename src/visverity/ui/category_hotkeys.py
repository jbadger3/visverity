from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, QEvent, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMainWindow

from visverity.app_state import AppState

CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS = 2000


class _CategoryNumpadHotkeyFilter(QObject):
    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        categories_list_controller: Callable[[QMainWindow, AppState], object],
    ) -> None:
        super().__init__(window)
        self._window = window
        self._app_state = app_state
        self._categories_list_controller = categories_list_controller
        self._digit_buffer = ""
        self._available_ids_by_text: dict[str, int] = {}
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._clear_buffer)

    def refresh_available_categories(self) -> None:
        ids_by_text: dict[str, int] = {}
        for category in (self._app_state.project.categories or []):
            if not isinstance(category, dict):
                continue
            raw_id = category.get("id")
            if isinstance(raw_id, int) and raw_id >= 0:
                ids_by_text[str(raw_id)] = raw_id

        self._available_ids_by_text = ids_by_text
        if self._digit_buffer and not self._has_prefix(self._digit_buffer):
            self._clear_buffer()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        del watched
        if event.type() != QEvent.Type.KeyPress:
            return False
        if self._window is None or not self._window.isVisible():
            return False

        modifiers = event.modifiers()
        if modifiers & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            return False

        digit = self._digit_for_event(event)
        if digit is None:
            return False

        if event.isAutoRepeat():
            return True

        buffer_active = self._timer.isActive() and bool(self._digit_buffer)
        current_buffer = self._digit_buffer if buffer_active else ""
        combined = f"{current_buffer}{digit}"

        if self._select_if_exists(combined):
            if self._has_longer_prefix(combined):
                self._digit_buffer = combined
                self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            else:
                self._clear_buffer()
            return True

        if self._select_if_exists(digit):
            if self._has_longer_prefix(digit):
                self._digit_buffer = digit
                self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            else:
                self._clear_buffer()
            return True

        if self._has_prefix(combined):
            self._digit_buffer = combined
            self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            return True

        if self._has_prefix(digit):
            self._digit_buffer = digit
            self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            return True

        return False

    def _clear_buffer(self) -> None:
        self._digit_buffer = ""
        self._timer.stop()

    def _has_prefix(self, prefix: str) -> bool:
        for category_id_text in self._available_ids_by_text:
            if category_id_text.startswith(prefix):
                return True
        return False

    def _has_longer_prefix(self, prefix: str) -> bool:
        for category_id_text in self._available_ids_by_text:
            if category_id_text.startswith(prefix) and len(category_id_text) > len(prefix):
                return True
        return False

    def _select_if_exists(self, category_id_text: str) -> bool:
        category_id = self._available_ids_by_text.get(category_id_text)
        if category_id is None:
            return False

        controller = self._categories_list_controller(self._window, self._app_state)
        return controller.select_category_id(category_id)

    @staticmethod
    def _digit_for_event(event: QEvent) -> str | None:
        event_text = event.text()
        if len(event_text) == 1 and event_text.isdigit():
            return event_text

        key = int(event.key())
        key_map: dict[int, str] = {
            int(Qt.Key.Key_0): "0",
            int(Qt.Key.Key_1): "1",
            int(Qt.Key.Key_2): "2",
            int(Qt.Key.Key_3): "3",
            int(Qt.Key.Key_4): "4",
            int(Qt.Key.Key_5): "5",
            int(Qt.Key.Key_6): "6",
            int(Qt.Key.Key_7): "7",
            int(Qt.Key.Key_8): "8",
            int(Qt.Key.Key_9): "9",
        }
        digit = key_map.get(key)
        if digit is not None:
            return digit

        if not (event.modifiers() & Qt.KeyboardModifier.KeypadModifier):
            return None

        keypad_nav_map: dict[int, str] = {
            int(Qt.Key.Key_Insert): "0",
            int(Qt.Key.Key_End): "1",
            int(Qt.Key.Key_Down): "2",
            int(Qt.Key.Key_PageDown): "3",
            int(Qt.Key.Key_Left): "4",
            int(Qt.Key.Key_Clear): "5",
            int(Qt.Key.Key_Right): "6",
            int(Qt.Key.Key_Home): "7",
            int(Qt.Key.Key_Up): "8",
            int(Qt.Key.Key_PageUp): "9",
        }
        return keypad_nav_map.get(key)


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
