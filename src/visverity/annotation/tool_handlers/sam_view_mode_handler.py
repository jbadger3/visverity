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


_SAM_BOX_PREVIEW_SCENE_KEY = "sam.box.preview"


class SamModeHandler(ToolModeHandler):
    def __init__(self, owner: AnnotationViewController) -> None:
        self._owner = owner
        self._input_mode = "point"
        self._point_label = "pos"
        self._box_drag_active = False
        self._box_drag_start: QPointF | None = None
        self._box_drag_current: QPointF | None = None
        self._box_preview_item: QGraphicsRectItem | None = None

    @property
    def input_mode(self) -> str:
        return self._input_mode

    @property
    def point_label(self) -> str:
        return self._point_label

    def set_input_mode(self, mode: str) -> None:
        self._input_mode = "box" if mode == "box" else "point"

    def set_point_label(self, label: str) -> None:
        self._point_label = "neg" if label == "neg" else "pos"

    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if self._input_mode == "point":
            if view._pixmap_item is None:
                event.accept()
                return True
            scene_pos = view.mapToScene(event.position().toPoint())
            if not view._scene_rect_contains(scene_pos):
                event.accept()
                return True
            self._owner.request_add_sam_point_prompt(
                float(scene_pos.x()),
                float(scene_pos.y()),
                self._point_label,
            )
            event.accept()
            return True

        if self._input_mode == "box":
            if view._pixmap_item is None:
                event.accept()
                return True
            scene_pos = view._clamp_scene_position(
                view.mapToScene(event.position().toPoint())
            )
            self._start_box_drag(view, scene_pos)
            event.accept()
            return True

        return False

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        if self._input_mode != "box" or not self._box_drag_active:
            return False
        self._update_box_drag(
            view,
            view._clamp_scene_position(view.mapToScene(event.position().toPoint())),
        )
        event.accept()
        return True

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        if self._input_mode != "box" or event.button() != Qt.MouseButton.LeftButton:
            return False
        box = self._finish_box_drag(view)
        if box is not None:
            self._owner.request_add_sam_box_prompt(*box, self._point_label)
        event.accept()
        return True

    def on_key_press(self, view: Any, event: Any) -> bool:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._owner.request_commit_sam_preview()
            event.accept()
            return True
        if event.key() != Qt.Key.Key_Escape:
            return False
        self._box_drag_active = False
        self._box_drag_start = None
        self._box_drag_current = None
        self._clear_box_preview(view)
        self._owner.request_reset_sam_preview_state()
        event.accept()
        return True

    def cleanup(self, view: Any) -> None:
        self._box_drag_active = False
        self._box_drag_start = None
        self._box_drag_current = None
        self._clear_box_preview(view)

    def _update_box_preview(self, view: Any) -> None:
        start = self._box_drag_start
        current = self._box_drag_current
        if not isinstance(start, QPointF) or not isinstance(current, QPointF):
            return

        x0 = min(float(start.x()), float(current.x()))
        y0 = min(float(start.y()), float(current.y()))
        x1 = max(float(start.x()), float(current.x()))
        y1 = max(float(start.y()), float(current.y()))
        width = max(0.0, x1 - x0)
        height = max(0.0, y1 - y0)

        if self._box_preview_item is None:
            item = QGraphicsRectItem()
            pen = QPen(QColor(0, 255, 0, 245))
            pen.setWidth(2)
            item.setPen(pen)
            fill = QBrush(QColor(0, 255, 0, 40))
            item.setBrush(fill)
            item.setZValue(5.0)
            scene_item = view.set_scene_item(_SAM_BOX_PREVIEW_SCENE_KEY, item)
            self._box_preview_item = (
                scene_item if isinstance(scene_item, QGraphicsRectItem) else None
            )

        def _apply_rect(item: QGraphicsItem) -> None:
            if isinstance(item, QGraphicsRectItem):
                item.setRect(x0, y0, width, height)

        view.update_scene_item(_SAM_BOX_PREVIEW_SCENE_KEY, _apply_rect)

    def _clear_box_preview(self, view: Any) -> None:
        view.delete_scene_item(_SAM_BOX_PREVIEW_SCENE_KEY)
        self._box_preview_item = None

    def _start_box_drag(self, view: Any, scene_pos: QPointF) -> None:
        self._box_drag_active = True
        self._box_drag_start = scene_pos
        self._box_drag_current = scene_pos
        self._update_box_preview(view)

    def _update_box_drag(self, view: Any, scene_pos: QPointF) -> None:
        self._box_drag_current = scene_pos
        self._update_box_preview(view)

    def _finish_box_drag(self, view: Any) -> tuple[float, float, float, float] | None:
        start = self._box_drag_start
        end = self._box_drag_current
        self._box_drag_active = False
        self._box_drag_start = None
        self._box_drag_current = None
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
