from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt


class PolygonModeHandler:
    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            if view._pixmap_item is None:
                event.accept()
                return True
            scene_pos = view._clamp_scene_position(view.mapToScene(event.position().toPoint()))
            if not view._polygon_draw_points and view._on_polygon_draw_start is not None:
                if not view._on_polygon_draw_start():
                    event.accept()
                    return True
            finished, points = view._add_polygon_point(scene_pos)
            if finished and points is not None and view._on_polygon_prompt is not None:
                view._on_polygon_prompt(points)
            event.accept()
            return True

        if event.button() == Qt.MouseButton.RightButton:
            points = view._finish_polygon_draw()
            if points is not None and view._on_polygon_prompt is not None:
                view._on_polygon_prompt(points)
            event.accept()
            return True

        return False

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        if not view._polygon_draw_points:
            return False
        view._polygon_hover_point = view._clamp_scene_position(view.mapToScene(event.position().toPoint()))
        view._update_polygon_preview()
        event.accept()
        return True

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        if event.button() in {
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.RightButton,
        }:
            event.accept()
            return True
        return False

    def on_key_press(self, view: Any, event: Any) -> bool:
        if event.key() == Qt.Key.Key_Escape:
            view._cancel_polygon_draw()
            event.accept()
            return True
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            points = view._finish_polygon_draw()
            if points is not None and view._on_polygon_prompt is not None:
                view._on_polygon_prompt(points)
            event.accept()
            return True
        return False
