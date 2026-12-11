from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, cast

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPen, QPolygon, QPolygonF
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPolygonItem, QGraphicsRectItem

from visverity.annotation.types import PolygonAnnotation
from visverity.ui.main_window.annotation_view.label_primitives.item_utils import (
    without_qt_selected_style,
)


class PolygonQGraphicItem(QGraphicsPolygonItem):
    HANDLE_SIZE = 9.0

    class _VertexHandle(QGraphicsRectItem):
        def __init__(self, owner: "PolygonQGraphicItem", index: int) -> None:
            super().__init__(owner)
            self._owner = owner
            self._index = index
            self.setZValue(3.0)
            self.setBrush(QBrush(QColor("#FFFFFF")))
            self.setPen(QPen(QColor("#111111")))
            self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)

        def mousePressEvent(self, event) -> None:
            self._owner.start_vertex_drag(self._index)
            event.accept()

        def mouseMoveEvent(self, event) -> None:
            self._owner.update_vertex_drag(self._index, event.scenePos())
            event.accept()

        def mouseReleaseEvent(self, event) -> None:
            self._owner.finish_vertex_drag()
            event.accept()

    def __init__(
        self,
        annotation: PolygonAnnotation | None,
        annotation_key: str,
        interactive: bool,
        on_selected: Callable[[str | None, Qt.KeyboardModifier], None] | None,
        on_changed: Callable[
            [list[tuple[float, float]], list[tuple[float, float]]], None
        ]
        | None,
        scene_bounds: QRectF,
        parent: QGraphicsItem | None = None,
        editable: bool = True,
    ) -> None:
        super().__init__(parent)
        self.annotation = annotation
        self.annotation_key = annotation_key
        self._interactive = interactive
        self._editable = editable
        self._on_selected = on_selected
        self._on_changed = on_changed
        self._scene_bounds = scene_bounds
        self._vertex_drag_active = False
        self._vertex_drag_start_points: list[tuple[float, float]] = []
        self._vertex_handles: list[PolygonQGraphicItem._VertexHandle] = []
        self.set_interactive(interactive)

    def _polygon_points(self) -> list[tuple[float, float]]:
        return [
            (float(point.x()), float(point.y())) for point in cast(Any, self.polygon())
        ]

    def _layout_handles(self) -> None:
        while len(self._vertex_handles) < self.polygon().count():
            handle = PolygonQGraphicItem._VertexHandle(self, len(self._vertex_handles))
            self._vertex_handles.append(handle)
        while len(self._vertex_handles) > self.polygon().count():
            handle = self._vertex_handles.pop()
            cast(Any, handle).setParentItem(None)
            handle.scene().removeItem(handle) if handle.scene() is not None else None

        hs = self.HANDLE_SIZE
        half = hs / 2.0
        for index, handle in enumerate(self._vertex_handles):
            point = self.polygon().at(index)
            handle.setRect(point.x() - half, point.y() - half, hs, hs)
            handle.setVisible(
                self._interactive and self._editable and self.isSelected()
            )

    def setPolygon(
        self, polygon: QPolygonF | Sequence[QPointF] | QPolygon | QRectF
    ) -> None:
        super().setPolygon(polygon)
        self._layout_handles()

    def start_vertex_drag(self, index: int) -> None:
        if not self._editable:
            return
        if index < 0 or index >= self.polygon().count():
            return
        self._vertex_drag_active = True
        self._vertex_drag_start_points = self._polygon_points()

    def update_vertex_drag(self, index: int, scene_pos: QPointF) -> None:
        if not self._vertex_drag_active:
            return
        if index < 0 or index >= self.polygon().count():
            return

        clamped_x = min(
            max(float(scene_pos.x()), float(self._scene_bounds.left())),
            float(self._scene_bounds.right()),
        )
        clamped_y = min(
            max(float(scene_pos.y()), float(self._scene_bounds.top())),
            float(self._scene_bounds.bottom()),
        )

        polygon = QPolygonF(self.polygon())
        cast(Any, polygon)[index] = QPointF(clamped_x, clamped_y)
        super().setPolygon(polygon)
        self._layout_handles()

    def finish_vertex_drag(self) -> None:
        if not self._vertex_drag_active:
            return
        self._vertex_drag_active = False

        before = self._vertex_drag_start_points
        after = self._polygon_points()
        if self._on_changed is not None and before != after:
            self._on_changed(before, after)
        if self._interactive and not self.isSelected():
            self.setSelected(True)

    def set_interactive(self, interactive: bool) -> None:
        self._interactive = interactive
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, interactive)
        if not interactive and self.isSelected():
            self.setSelected(False)
        self.setAcceptedMouseButtons(
            Qt.MouseButton.LeftButton if interactive else Qt.MouseButton.NoButton
        )
        self._layout_handles()

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self._layout_handles()
        return super().itemChange(change, value)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        if not self._interactive:
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if not self.isSelected():
            self.setSelected(True)
        callback = self._on_selected
        if callback is not None:
            callback(self.annotation_key, event.modifiers())

    def paint(self, painter, option, widget=None) -> None:
        super().paint(painter, without_qt_selected_style(option), widget)
