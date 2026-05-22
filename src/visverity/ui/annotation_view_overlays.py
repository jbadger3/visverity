from __future__ import annotations

from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsPixmapItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsSimpleTextItem,
    QStyle,
    QStyleOptionGraphicsItem,
)


class MaskRasterBridge(QObject):
    raster_ready = Signal(str, int, object)


def build_mask_rgba(mask_array: np.ndarray, rgba_color: tuple[int, int, int, int]) -> np.ndarray:
    mask_2d = mask_array
    if mask_2d.ndim == 3:
        mask_2d = mask_2d[:, :, 0]
    if mask_2d.ndim != 2:
        return np.zeros((1, 1, 4), dtype=np.uint8)

    height, width = mask_2d.shape
    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    rgba[mask_2d.astype(bool)] = [
        int(rgba_color[0]),
        int(rgba_color[1]),
        int(rgba_color[2]),
        int(rgba_color[3]),
    ]
    return rgba


def create_label_badge(
    text: str,
    color: QColor,
    parent: QGraphicsItem | None = None,
) -> QGraphicsPathItem:
    badge = QGraphicsPathItem(parent)
    text_item = QGraphicsSimpleTextItem(text, badge)
    text_item.setBrush(QColor("black"))

    text_bounds = text_item.boundingRect()
    pad_x = 6.0
    pad_y = 3.0
    badge_rect = QRectF(
        0.0,
        0.0,
        text_bounds.width() + (pad_x * 2.0),
        text_bounds.height() + (pad_y * 2.0),
    )
    path = QPainterPath()
    path.addRoundedRect(badge_rect, 5.0, 5.0)

    fill = QColor(color)
    fill.setAlpha(max(80, fill.alpha()))
    badge.setPath(path)
    badge.setBrush(QBrush(fill))
    badge.setPen(QPen(QColor(0, 0, 0, 80), 1))
    text_item.setPos(pad_x, pad_y)
    return badge


def without_qt_selected_style(option: QStyleOptionGraphicsItem) -> QStyleOptionGraphicsItem:
    opt = QStyleOptionGraphicsItem(option)
    opt.state &= ~QStyle.StateFlag.State_Selected
    return opt


class _ResizeHandle(QGraphicsRectItem):
    def __init__(self, owner: "EditableBBoxItem", role: str) -> None:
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


class EditableBBoxItem(QGraphicsRectItem):
    HANDLE_SIZE = 12.0
    MIN_HANDLE_SIZE = 4.0
    MIN_SIZE = 4.0

    def __init__(
        self,
        annotation_key: str,
        bbox: tuple[float, float, float, float],
        color: QColor,
        label: str,
        anno_id: str,
        id_font_size: int,
        selected: bool,
        interactive: bool,
        scene_bounds: QRectF,
        on_selected: Callable[[str | None, Qt.KeyboardModifier], None] | None,
        on_changed: Callable[
            [str, tuple[float, float, float, float], tuple[float, float, float, float]], None
        ]
        | None,
    ) -> None:
        super().__init__(0.0, 0.0, float(bbox[2]), float(bbox[3]))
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

        self.setPos(float(bbox[0]), float(bbox[1]))
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, interactive)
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
        pen.setWidth(4 if selected else 2)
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
            handle.setVisible(visible and self._interactive)

    def current_bbox(self) -> tuple[float, float, float, float]:
        rect = self.rect()
        return (float(self.x()), float(self.y()), float(rect.width()), float(rect.height()))

    def _clamp_bbox(
        self,
        bbox: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        x, y, w, h = bbox
        x = max(self._scene_bounds.left(), min(x, self._scene_bounds.right() - self.MIN_SIZE))
        y = max(self._scene_bounds.top(), min(y, self._scene_bounds.bottom() - self.MIN_SIZE))
        w = max(self.MIN_SIZE, min(w, self._scene_bounds.right() - x))
        h = max(self.MIN_SIZE, min(h, self._scene_bounds.bottom() - y))
        return (x, y, w, h)

    def start_resize(self, role: str, scene_pos: QPointF) -> None:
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

        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange and not self._resizing:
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
        if self._on_changed is not None and before != after:
            self._on_changed(self.annotation_key, before, after)
        callback = self._on_selected
        if callback is not None:
            callback(self.annotation_key, event.modifiers())

    def paint(self, painter, option, widget=None) -> None:
        super().paint(painter, without_qt_selected_style(option), widget)


class SelectablePolygonItem(QGraphicsPolygonItem):
    HANDLE_SIZE = 9.0

    class _VertexHandle(QGraphicsRectItem):
        def __init__(self, owner: "SelectablePolygonItem", index: int) -> None:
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
        annotation_key: str,
        interactive: bool,
        on_selected: Callable[[str | None, Qt.KeyboardModifier], None] | None,
        on_changed: Callable[[list[tuple[float, float]], list[tuple[float, float]]], None] | None,
        scene_bounds: QRectF,
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self.annotation_key = annotation_key
        self._interactive = interactive
        self._on_selected = on_selected
        self._on_changed = on_changed
        self._scene_bounds = scene_bounds
        self._vertex_drag_active = False
        self._vertex_drag_start_points: list[tuple[float, float]] = []
        self._vertex_handles: list[SelectablePolygonItem._VertexHandle] = []
        self.set_interactive(interactive)

    def _polygon_points(self) -> list[tuple[float, float]]:
        return [
            (float(point.x()), float(point.y()))
            for point in self.polygon()
        ]

    def _layout_handles(self) -> None:
        while len(self._vertex_handles) < self.polygon().count():
            handle = SelectablePolygonItem._VertexHandle(self, len(self._vertex_handles))
            self._vertex_handles.append(handle)
        while len(self._vertex_handles) > self.polygon().count():
            handle = self._vertex_handles.pop()
            handle.setParentItem(None)
            handle.scene().removeItem(handle) if handle.scene() is not None else None

        hs = self.HANDLE_SIZE
        half = hs / 2.0
        for index, handle in enumerate(self._vertex_handles):
            point = self.polygon().at(index)
            handle.setRect(point.x() - half, point.y() - half, hs, hs)
            handle.setVisible(self._interactive and self.isSelected())

    def setPolygon(self, polygon: QPolygonF) -> None:
        super().setPolygon(polygon)
        self._layout_handles()

    def start_vertex_drag(self, index: int) -> None:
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
        polygon[index] = QPointF(clamped_x, clamped_y)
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


class SelectableMaskItem(QGraphicsPixmapItem):
    def __init__(
        self,
        annotation_key: str,
        interactive: bool,
        on_selected: Callable[[str | None, Qt.KeyboardModifier], None] | None,
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self.annotation_key = annotation_key
        self._interactive = interactive
        self._on_selected = on_selected
        self.setShapeMode(QGraphicsPixmapItem.ShapeMode.MaskShape)
        self.set_interactive(interactive)

    def set_interactive(self, interactive: bool) -> None:
        self._interactive = interactive
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, interactive)
        if not interactive and self.isSelected():
            self.setSelected(False)
        self.setAcceptedMouseButtons(
            Qt.MouseButton.LeftButton if interactive else Qt.MouseButton.NoButton
        )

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
        # Keep selection style driven by overlay coloring; suppress Qt's dotted selected frame.
        super().paint(painter, without_qt_selected_style(option), widget)
