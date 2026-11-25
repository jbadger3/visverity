from __future__ import annotations

from typing import Any
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsRectItem

from visverity.annotation.shared.tool_mode_handler import ToolModeHandler

if TYPE_CHECKING:
    from visverity.annotation.shared.annotation_view_controller import (
        AnnotationViewController,
    )


_BBOX_PREVIEW_SCENE_KEY = "bbox.preview"


class BBoxModeHandler(ToolModeHandler):
    def __init__(self, owner: AnnotationViewController) -> None:
        self._owner = owner
        self._drag_active = False
        self._drag_start: QPointF | None = None
        self._drag_current: QPointF | None = None
        self._preview_item: QGraphicsRectItem | None = None

    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        if view._pixmap_item is None:
            event.accept()
            return True
        scene_pos = view._clamp_scene_position(
            view.mapToScene(event.position().toPoint())
        )
        self._start_box_drag(view, scene_pos)
        event.accept()
        return True

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        if not bool(self._drag_active):
            return False
        self._update_box_drag(
            view,
            view._clamp_scene_position(view.mapToScene(event.position().toPoint())),
        )
        event.accept()
        return True

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        box = self._finish_box_drag(view)
        if box is not None:
            self._owner.request_add_bbox_annotation(*box)
        event.accept()
        return True

    def on_key_press(self, view: Any, event: Any) -> bool:
        del view, event
        return False

    def cleanup(self, view: Any) -> None:
        self._drag_active = False
        self._drag_start = None
        self._drag_current = None
        self._clear_box_preview(view)

    def _update_box_preview(self, view: Any) -> None:
        start = self._drag_start
        current = self._drag_current
        if not isinstance(start, QPointF) or not isinstance(current, QPointF):
            return

        x0 = min(float(start.x()), float(current.x()))
        y0 = min(float(start.y()), float(current.y()))
        x1 = max(float(start.x()), float(current.x()))
        y1 = max(float(start.y()), float(current.y()))
        width = max(0.0, x1 - x0)
        height = max(0.0, y1 - y0)

        if self._preview_item is None:
            item = QGraphicsRectItem()
            pen = QPen(QColor(0, 255, 0, 245))
            pen.setWidthF(self._owner.bbox_border_width)
            item.setPen(pen)
            fill = QBrush(QColor(0, 255, 0, 40))
            item.setBrush(fill)
            item.setZValue(5.0)
            scene_item = view.set_scene_item(_BBOX_PREVIEW_SCENE_KEY, item)
            self._preview_item = (
                scene_item if isinstance(scene_item, QGraphicsRectItem) else None
            )

        def _apply_rect(item: QGraphicsItem) -> None:
            if isinstance(item, QGraphicsRectItem):
                item.setRect(x0, y0, width, height)

        view.update_scene_item(_BBOX_PREVIEW_SCENE_KEY, _apply_rect)

    def _clear_box_preview(self, view: Any) -> None:
        view.delete_scene_item(_BBOX_PREVIEW_SCENE_KEY)
        self._preview_item = None

    def _start_box_drag(self, view: Any, scene_pos: QPointF) -> None:
        self._drag_active = True
        self._drag_start = scene_pos
        self._drag_current = scene_pos
        self._update_box_preview(view)

    def _update_box_drag(self, view: Any, scene_pos: QPointF) -> None:
        self._drag_current = scene_pos
        self._update_box_preview(view)

    def _finish_box_drag(self, view: Any) -> tuple[float, float, float, float] | None:
        start = self._drag_start
        end = self._drag_current
        self._drag_active = False
        self._drag_start = None
        self._drag_current = None
        self._clear_box_preview(view)

        if not isinstance(start, QPointF) or not isinstance(end, QPointF):
            return None

        x0 = min(float(start.x()), float(end.x()))
        y0 = min(float(start.y()), float(end.y()))
        x1 = max(float(start.x()), float(end.x()))
        y1 = max(float(start.y()), float(end.y()))
        if (x1 - x0) < 1.0 or (y1 - y0) < 1.0:
            return None
        return (x0, y0, x1, y1)
