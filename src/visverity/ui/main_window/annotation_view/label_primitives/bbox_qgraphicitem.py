from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsRectItem, QGraphicsSimpleTextItem

from visverity.annotation.types import BBoxAnnotation
from visverity.services.settings import settings_defaults as defaults
from visverity.ui.main_window.annotation_view.label_primitives.item_utils import (
    create_label_badge,
    without_qt_selected_style,
)


class _ResizeHandle(QGraphicsRectItem):
    def __init__(self, owner: "BBoxQGraphicItem", role: str) -> None:
        super().__init__(owner)
        self._owner = owner
        self._role = role
        self.setZValue(3.0)
        self.setBrush(QBrush(QColor("#FFFFFF")))
        self.setPen(QPen(QColor("#111111")))
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)

    def mousePressEvent(self, event) -> None:
        self._owner.start_resize(self._role, event.scenePos())
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        self._owner.update_resize(event.scenePos())
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._owner.finish_resize()
        event.accept()


class BBoxQGraphicItem(QGraphicsRectItem):
    HANDLE_SIZE = 12.0
    MIN_HANDLE_SIZE = 4.0
    MIN_SIZE = 4.0

    def __init__(
        self,
        annotation: BBoxAnnotation | None,
        annotation_key: str,
        color: QColor,
        label: str,
        anno_id: str,
        id_font_size: int,
        selected: bool,
        interactive: bool,
        scene_bounds: QRectF,
        on_selected: Callable[[str | None, Qt.KeyboardModifier], None] | None,
        on_changed: Callable[
            [str, tuple[float, float, float, float], tuple[float, float, float, float]],
            None,
        ]
        | None,
        line_style: Qt.PenStyle = Qt.PenStyle.SolidLine,
        border_width: float = defaults.BBOX_BORDER_WIDTH,
        bbox: tuple[float, float, float, float] | None = None,
        editable: bool = True,
    ) -> None:
        bbox = annotation.bbox if annotation is not None else bbox
        if bbox is None:
            bbox = (0.0, 0.0, 0.0, 0.0)
        super().__init__(0.0, 0.0, float(bbox[2]), float(bbox[3]))
        self.annotation = annotation
        self.annotation_key = annotation_key
        self._scene_bounds = scene_bounds
        self._on_selected = on_selected
        self._on_changed = on_changed
        self._resizing = False
        self._resize_role: str | None = None
        self._start_bbox = bbox
        self._start_scene_pos = QPointF()
        self._handle_map: dict[str, _ResizeHandle] = {}
        self._interactive = interactive
        # Selectable-but-not-editable items support read-only selection.
        self._editable = editable
        self._line_style = line_style
        self._border_width = float(border_width)

        self.setPos(float(bbox[0]), float(bbox[1]))
        self.setFlag(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable, interactive and editable
        )
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, interactive)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setAcceptedMouseButtons(
            Qt.MouseButton.LeftButton if interactive else Qt.MouseButton.NoButton
        )
        self.setZValue(2.0)
        self._apply_pen(color, selected)

        if label:
            label_item = create_label_badge(label, color, self)
            label_item.setPos(0.0, -24.0)

        if anno_id:
            id_font = QFont()
            id_font.setPointSize(max(1, int(id_font_size)))
            id_item = QGraphicsSimpleTextItem(anno_id, self)
            id_item.setFont(id_font)
            id_item.setBrush(QColor("black"))
            id_bounds = id_item.boundingRect()
            id_item.setPos(
                max(0.0, float(bbox[2]) / 2.0 - id_bounds.width() / 2.0),
                max(0.0, float(bbox[3]) / 2.0 - id_bounds.height() / 2.0),
            )

        for role in ("nw", "ne", "sw", "se"):
            self._handle_map[role] = _ResizeHandle(self, role)
        self._layout_handles()
        self._set_handles_visible(selected)
        if interactive:
            self.setSelected(selected)

    def _apply_pen(self, color: QColor, selected: bool) -> None:
        pen = QPen(color)
        pen.setStyle(self._line_style)
        pen.setWidthF(self._border_width * (2.0 if selected else 1.0))
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        pen.setCapStyle(Qt.PenCapStyle.SquareCap)
        self.setPen(pen)
        self.setBrush(Qt.BrushStyle.NoBrush)

    def _current_handle_size(self) -> float:
        rect = self.rect()
        shortest_side = max(0.0, min(float(rect.width()), float(rect.height())))
        scaled_size = shortest_side * 0.25
        return max(self.MIN_HANDLE_SIZE, min(self.HANDLE_SIZE, scaled_size))

    def _layout_handles(self) -> None:
        r = self.rect()
        hs = self._current_handle_size()
        half = hs / 2.0
        corners = {
            "nw": QPointF(r.left(), r.top()),
            "ne": QPointF(r.right(), r.top()),
            "sw": QPointF(r.left(), r.bottom()),
            "se": QPointF(r.right(), r.bottom()),
        }
        for role, point in corners.items():
            handle = self._handle_map[role]
            handle.setRect(point.x() - half, point.y() - half, hs, hs)

    def _set_handles_visible(self, visible: bool) -> None:
        for handle in self._handle_map.values():
            handle.setVisible(visible and self._interactive and self._editable)

    def current_bbox(self) -> tuple[float, float, float, float]:
        rect = self.rect()
        return (
            float(self.x()),
            float(self.y()),
            float(rect.width()),
            float(rect.height()),
        )

    def _clamp_bbox(
        self,
        bbox: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        x, y, w, h = bbox
        x = max(
            self._scene_bounds.left(),
            min(x, self._scene_bounds.right() - self.MIN_SIZE),
        )
        y = max(
            self._scene_bounds.top(),
            min(y, self._scene_bounds.bottom() - self.MIN_SIZE),
        )
        w = max(self.MIN_SIZE, min(w, self._scene_bounds.right() - x))
        h = max(self.MIN_SIZE, min(h, self._scene_bounds.bottom() - y))
        return (x, y, w, h)

    def start_resize(self, role: str, scene_pos: QPointF) -> None:
        if not self._editable:
            return
        self._resizing = True
        self._resize_role = role
        self._start_bbox = self.current_bbox()
        self._start_scene_pos = scene_pos

    def update_resize(self, scene_pos: QPointF) -> None:
        if not self._resizing or self._resize_role is None:
            return

        sx, sy, sw, sh = self._start_bbox
        dx = float(scene_pos.x() - self._start_scene_pos.x())
        dy = float(scene_pos.y() - self._start_scene_pos.y())
        x = sx
        y = sy
        w = sw
        h = sh

        if "w" in self._resize_role:
            x = sx + dx
            w = sw - dx
        if "e" in self._resize_role:
            w = sw + dx
        if "n" in self._resize_role:
            y = sy + dy
            h = sh - dy
        if "s" in self._resize_role:
            h = sh + dy

        if w < self.MIN_SIZE:
            if "w" in self._resize_role:
                x = sx + (sw - self.MIN_SIZE)
            w = self.MIN_SIZE
        if h < self.MIN_SIZE:
            if "n" in self._resize_role:
                y = sy + (sh - self.MIN_SIZE)
            h = self.MIN_SIZE

        x, y, w, h = self._clamp_bbox((x, y, w, h))
        self.setPos(x, y)
        self.setRect(0.0, 0.0, w, h)
        self._layout_handles()

    def finish_resize(self) -> None:
        if not self._resizing:
            return
        self._resizing = False
        self._resize_role = None
        before = self._start_bbox
        after = self.current_bbox()
        if self._on_changed is not None and before != after:
            self._on_changed(self.annotation_key, before, after)
        if self._interactive and not self.isSelected():
            self.setSelected(True)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self._apply_pen(self.pen().color(), bool(value))
            self._set_handles_visible(bool(value))

        if (
            change == QGraphicsItem.GraphicsItemChange.ItemPositionChange
            and not self._resizing
        ):
            new_pos = value
            rect = self.rect()
            min_x = self._scene_bounds.left()
            min_y = self._scene_bounds.top()
            max_x = self._scene_bounds.right() - rect.width()
            max_y = self._scene_bounds.bottom() - rect.height()
            clamped_x = min(max(float(new_pos.x()), min_x), max_x)
            clamped_y = min(max(float(new_pos.y()), min_y), max_y)
            return QPointF(clamped_x, clamped_y)

        return super().itemChange(change, value)

    def mousePressEvent(self, event) -> None:
        self._start_bbox = self.current_bbox()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        if self._resizing:
            return
        before = self._start_bbox
        after = self.current_bbox()
        if self._editable and self._on_changed is not None and before != after:
            self._on_changed(self.annotation_key, before, after)
        callback = self._on_selected
        if callback is not None:
            callback(self.annotation_key, event.modifiers())

    def paint(self, painter, option, widget=None) -> None:
        super().paint(painter, without_qt_selected_style(option), widget)
