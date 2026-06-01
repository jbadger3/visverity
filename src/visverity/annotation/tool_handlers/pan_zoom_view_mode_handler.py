from __future__ import annotations

from typing import Any

from visverity.annotation.shared.tool_mode_handler import ToolModeHandler


class PanZoomModeHandler(ToolModeHandler):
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

    def cleanup(self, view: Any) -> None:
        del view
