from __future__ import annotations

from typing import Any


class PanZoomModeHandler:
    def on_mouse_press(self, view: Any, event: Any) -> bool:
        del view, event
        return False

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        del view, event
        return False

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        del view, event
        return False

    def on_key_press(self, view: Any, event: Any) -> bool:
        del view, event
        return False
