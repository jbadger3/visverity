from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt


class SamModeHandler:
    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if view._sam_input_mode == "point":
            if view._pixmap_item is None:
                event.accept()
                return True
            scene_pos = view.mapToScene(event.position().toPoint())
            if not view._scene_rect_contains(scene_pos):
                event.accept()
                return True
            if view._on_sam_point_prompt is not None:
                view._on_sam_point_prompt(
                    float(scene_pos.x()),
                    float(scene_pos.y()),
                    view._sam_point_label,
                )
            event.accept()
            return True

        if view._sam_input_mode == "box":
            if view._pixmap_item is None:
                event.accept()
                return True
            scene_pos = view._clamp_scene_position(view.mapToScene(event.position().toPoint()))
            view._start_box_drag(scene_pos)
            event.accept()
            return True

        return False

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        if view._sam_input_mode != "box" or not view._box_drag_active:
            return False
        view._update_box_drag(view._clamp_scene_position(view.mapToScene(event.position().toPoint())))
        event.accept()
        return True

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        if view._sam_input_mode != "box" or event.button() != Qt.MouseButton.LeftButton:
            return False
        box = view._finish_box_drag()
        if box is not None and view._on_sam_box_prompt is not None:
            view._on_sam_box_prompt(*box)
        event.accept()
        return True

    def on_key_press(self, view: Any, event: Any) -> bool:
        if event.key() != Qt.Key.Key_Escape:
            return False
        view._box_drag_active = False
        view._box_drag_start = None
        view._box_drag_current = None
        view._clear_box_preview()
        if view._on_sam_reset_requested is not None:
            view._on_sam_reset_requested()
        event.accept()
        return True
