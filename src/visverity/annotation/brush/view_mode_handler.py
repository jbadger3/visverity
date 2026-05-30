from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt


class BrushModeHandler:
    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if view._can_edit_mask is not None and not view._can_edit_mask():
            event.accept()
            return True

        selected_key = view._overlay_renderer.selected_mask_annotation_key
        if not view._ensure_brush_session(selected_key if isinstance(selected_key, str) else None):
            event.accept()
            return True

        view._brush_drag_active = True
        scene_pos = view.mapToScene(event.position().toPoint())
        painted = view._paint_mask_at(view._brush_session_key, scene_pos)
        if painted:
            view._materialize_brush_annotation_if_needed()
        view._render_brush_session_preview()
        event.accept()
        return True

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        if not view._brush_drag_active:
            return False

        scene_pos = view.mapToScene(event.position().toPoint())
        painted = view._paint_mask_at(view._brush_session_key, scene_pos)
        if painted:
            view._materialize_brush_annotation_if_needed()
        view._render_brush_session_preview()
        event.accept()
        return True

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if not view._brush_drag_active:
            event.accept()
            return True

        view._brush_drag_active = False
        event.accept()
        return True
