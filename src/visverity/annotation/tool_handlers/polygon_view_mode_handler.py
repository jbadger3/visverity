from __future__ import annotations

from typing import Any
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF
from PySide6.QtCore import Qt

from visverity.annotation.shared.tool_mode_handler import ToolModeHandler

if TYPE_CHECKING:
    from visverity.annotation.shared.annotation_view_controller import (
        AnnotationViewController,
    )


class PolygonModeHandler(ToolModeHandler):
    def __init__(self, owner: AnnotationViewController) -> None:
        self._owner = owner
        self._draw_points: list[QPointF] = []
        self._hover_point: QPointF | None = None

    def _cancel_draw(self, view: Any) -> None:
        self._draw_points = []
        self._hover_point = None
        view._clear_polygon_preview()

    def _add_point(
        self, view: Any, scene_pos: QPointF
    ) -> tuple[bool, list[tuple[float, float]] | None]:
        if not self._draw_points:
            self._draw_points = [scene_pos]
            self._hover_point = scene_pos
            view._update_polygon_preview(self._draw_points, self._hover_point)
            return (False, None)

        first = self._draw_points[0]
        if len(self._draw_points) >= 3:
            close_threshold = 8.0
            dx = float(scene_pos.x() - first.x())
            dy = float(scene_pos.y() - first.y())
            if (dx * dx + dy * dy) <= (close_threshold * close_threshold):
                points = [
                    (float(point.x()), float(point.y())) for point in self._draw_points
                ]
                self._cancel_draw(view)
                return (True, points)

        self._draw_points.append(scene_pos)
        self._hover_point = scene_pos
        view._update_polygon_preview(self._draw_points, self._hover_point)
        return (False, None)

    def _finish_draw(self, view: Any) -> list[tuple[float, float]] | None:
        if len(self._draw_points) < 3:
            self._cancel_draw(view)
            return None
        points = [(float(point.x()), float(point.y())) for point in self._draw_points]
        self._cancel_draw(view)
        return points

    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            if view._pixmap_item is None:
                event.accept()
                return True
            scene_pos = view._clamp_scene_position(
                view.mapToScene(event.position().toPoint())
            )
            if not self._draw_points and not self._owner.can_start_polygon_draw():
                event.accept()
                return True
            finished, points = self._add_point(view, scene_pos)
            if finished and points is not None:
                self._owner.request_add_polygon_annotation(points)
            event.accept()
            return True

        if event.button() == Qt.MouseButton.RightButton:
            points = self._finish_draw(view)
            if points is not None:
                self._owner.request_add_polygon_annotation(points)
            event.accept()
            return True

        return False

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        if not self._draw_points:
            return False
        self._hover_point = view._clamp_scene_position(
            view.mapToScene(event.position().toPoint())
        )
        view._update_polygon_preview(self._draw_points, self._hover_point)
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
            self._cancel_draw(view)
            event.accept()
            return True
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            points = self._finish_draw(view)
            if points is not None:
                self._owner.request_add_polygon_annotation(points)
            event.accept()
            return True
        return False

    def cleanup(self, view: Any) -> None:
        self._cancel_draw(view)
