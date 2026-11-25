from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt

from visverity.annotation.shared.tool_mode_handler import ToolModeHandler

_logger = logging.getLogger(__name__)
if TYPE_CHECKING:
    from visverity.annotation.shared.annotation_view_controller import (
        AnnotationViewController,
    )


class SelectModeHandler(ToolModeHandler):
    def __init__(self, owner: AnnotationViewController) -> None:
        self._owner = owner

    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        view._suppress_select_release_once = False
        modifiers = event.modifiers()
        has_multi = bool(
            modifiers
            & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        )
        if has_multi:
            return False

        clicked_item = view.itemAt(event.position().toPoint())
        clicked_key = view.annotation_key_for_item(clicked_item)
        _logger.debug(
            f"mousePressEvent(select) clicked_key={clicked_key!s} item_type={type(clicked_item).__name__ if clicked_item is not None else 'None'}"
        )
        if clicked_key is None:
            _logger.debug("mousePressEvent(select) -> clear selection")
            self._owner.request_overlay_selection(None, modifiers)
            view._suppress_select_release_once = True
            event.accept()
            return True
        if not view._is_selectable_annotation_item(clicked_item):
            _logger.debug(
                "mousePressEvent(select) non-selectable child -> select owning annotation"
            )
            self._owner.request_overlay_selection(clicked_key, modifiers)
            view._suppress_select_release_once = True
            event.accept()
            return True

        return False

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if not view._suppress_select_release_once:
            return False

        _logger.debug("mouseReleaseEvent(select) suppressed due to pre-handled click")
        view._suppress_select_release_once = False
        event.accept()
        return True

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        del view, event
        return False

    def on_key_press(self, view: Any, event: Any) -> bool:
        del view, event
        return False

    def cleanup(self, view: Any) -> None:
        del view
