from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QTextEdit, QWidget

from visverity.state.project_state import ProjectState


CLASS_HOTKEY_SEQUENCE_TIMEOUT_MS = 2000


class AnnotationViewKeyFilter(QObject):
    def __init__(
        self,
        workflow_controller: Any,
        project_state: ProjectState,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.workflow_controller = workflow_controller
        self.project_state = project_state
        self._digit_buffer = ""
        self._available_ids_by_text: dict[str, int] = {}
        self._annotation_view_target: QWidget | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._clear_buffer)
        self.project_state.classesChanged.connect(self.on_classes_changed)
        self.on_classes_changed(self.project_state.classes)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(watched, QWidget):
            self._annotation_view_target = watched
        if event.type() != QEvent.Type.KeyPress:
            return False

        # Ignore key handling while the user is actively typing in text widgets.
        focus_widget = QApplication.focusWidget()
        if isinstance(focus_widget, QLineEdit | QTextEdit):
            return False

        class_key_result = self._handle_class_number_press(event)
        if class_key_result is not None:
            return class_key_result

        active_tool = self._resolve_active_tool()
        if active_tool is None:
            return False

        handle_key_press = getattr(active_tool, "handle_key_press", None)
        if not callable(handle_key_press):
            return False

        return bool(handle_key_press(event))

    def _resolve_active_tool(self) -> Any | None:
        get_active_tool = getattr(self.workflow_controller, "get_active_tool", None)
        if callable(get_active_tool):
            return get_active_tool()
        return None

    def on_classes_changed(self, classes: list[dict[str, Any]]) -> None:
        ids_by_text: dict[str, int] = {}
        for class_def in classes or []:
            if not isinstance(class_def, dict) or class_def.get("is_archived", False):
                continue
            raw_id = class_def.get("id")
            if isinstance(raw_id, int) and raw_id >= 0:
                ids_by_text[str(raw_id)] = raw_id
        self._available_ids_by_text = ids_by_text
        if self._digit_buffer and not self._has_prefix(self._digit_buffer):
            self._clear_buffer()

    def _handle_class_number_press(self, event: QEvent) -> bool | None:
        digit = self._digit_for_event(event)
        if digit is None:
            return None

        assert isinstance(event, QKeyEvent)

        modifiers = event.modifiers()
        if modifiers & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            return False

        if event.isAutoRepeat():
            return True

        buffer_active = self._timer.isActive() and bool(self._digit_buffer)
        current_buffer = self._digit_buffer if buffer_active else ""
        combined = f"{current_buffer}{digit}"

        if self._select_if_exists(combined):
            if self._has_longer_prefix(combined):
                self._digit_buffer = combined
                self._timer.start(CLASS_HOTKEY_SEQUENCE_TIMEOUT_MS)
            else:
                self._clear_buffer()
            return True

        if self._select_if_exists(digit):
            if self._has_longer_prefix(digit):
                self._digit_buffer = digit
                self._timer.start(CLASS_HOTKEY_SEQUENCE_TIMEOUT_MS)
            else:
                self._clear_buffer()
            return True

        if self._has_prefix(combined):
            self._digit_buffer = combined
            self._timer.start(CLASS_HOTKEY_SEQUENCE_TIMEOUT_MS)
            return True

        if self._has_prefix(digit):
            self._digit_buffer = digit
            self._timer.start(CLASS_HOTKEY_SEQUENCE_TIMEOUT_MS)
            return True

        return False

    def _clear_buffer(self) -> None:
        self._digit_buffer = ""
        self._timer.stop()

    def _has_prefix(self, prefix: str) -> bool:
        for class_id_text in self._available_ids_by_text:
            if class_id_text.startswith(prefix):
                return True
        return False

    def _has_longer_prefix(self, prefix: str) -> bool:
        for class_id_text in self._available_ids_by_text:
            if class_id_text.startswith(prefix) and len(class_id_text) > len(prefix):
                return True
        return False

    def _select_if_exists(self, class_id_text: str) -> bool:
        class_id = self._available_ids_by_text.get(class_id_text)
        if class_id is None:
            return False
        get_classes_list_controller = getattr(
            self.workflow_controller, "get_classes_list_controller", None
        )
        if not callable(get_classes_list_controller):
            return False
        controller = get_classes_list_controller()
        select_class_id = getattr(controller, "select_class_id", None)
        if not callable(select_class_id):
            return False
        selected = bool(select_class_id(class_id))
        if selected:
            self._restore_annotation_view_focus()
        return selected

    def _restore_annotation_view_focus(self) -> None:
        annotation_view = self._annotation_view_target
        if annotation_view is None:
            return
        # Queue focus restore so it wins after class-table selection side effects.
        QTimer.singleShot(
            0, lambda: annotation_view.setFocus(Qt.FocusReason.ShortcutFocusReason)
        )

    @staticmethod
    def _digit_for_event(event: QEvent) -> str | None:
        assert isinstance(event, QKeyEvent)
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
