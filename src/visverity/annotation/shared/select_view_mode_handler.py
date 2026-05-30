from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt


class SelectModeHandler:
    def __init__(self, *, debug_trace: Callable[[str], None]) -> None:
        self._debug_trace = debug_trace

    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        context = view._interaction
        context.suppress_select_release_once = False
        modifiers = event.modifiers()
        has_multi = bool(modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
        if has_multi:
            return False

        clicked_item = view.itemAt(event.position().toPoint())
        clicked_key = view._annotation_key_for_item(clicked_item)
        self._debug_trace(
            f"mousePressEvent(select) clicked_key={clicked_key!s} item_type={type(clicked_item).__name__ if clicked_item is not None else 'None'}"
        )
        if clicked_key is None:
            self._debug_trace("mousePressEvent(select) -> clear selection")
            view._schedule_annotation_selected(None, modifiers)
            context.suppress_select_release_once = True
            event.accept()
            return True
        if not view._is_selectable_annotation_item(clicked_item):
            self._debug_trace("mousePressEvent(select) non-selectable child -> select owning annotation")
            view._schedule_annotation_selected(clicked_key, modifiers)
            context.suppress_select_release_once = True
            event.accept()
            return True

        return False

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        context = view._interaction
        if not context.suppress_select_release_once:
            return False

        self._debug_trace("mouseReleaseEvent(select) suppressed due to pre-handled click")
        context.suppress_select_release_once = False
        event.accept()
        return True
