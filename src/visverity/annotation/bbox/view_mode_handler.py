from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt


class BBoxModeHandler:
    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        if view._pixmap_item is None:
            event.accept()
            return True
        scene_pos = view._clamp_scene_position(view.mapToScene(event.position().toPoint()))
        view._start_box_drag(scene_pos)
        event.accept()
        return True

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        if not view._box_drag_active:
            return False
        view._update_box_drag(view._clamp_scene_position(view.mapToScene(event.position().toPoint())))
        event.accept()
        return True

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        box = view._finish_box_drag()
        if box is not None and view._on_bbox_prompt is not None:
            view._on_bbox_prompt(*box)
        event.accept()
        return True
