from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsPixmapItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QStyle,
    QStyleOptionGraphicsItem,
    QWidget,
)
from visverity.debug_trace import is_enabled as is_debug_trace_enabled


class _MaskRasterBridge(QObject):
    raster_ready = Signal(str, int, object)


_DEBUG_TRACE_COUNTER = 0


def _debug_trace(message: str) -> None:
    if not is_debug_trace_enabled():
        return
    global _DEBUG_TRACE_COUNTER
    _DEBUG_TRACE_COUNTER += 1
    print(f"[TRACE view {_DEBUG_TRACE_COUNTER:05d}] {message}", flush=True)


def _build_mask_rgba(mask_array: np.ndarray, rgba_color: tuple[int, int, int, int]) -> np.ndarray:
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


def _create_label_badge(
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


def _without_qt_selected_style(option: QStyleOptionGraphicsItem) -> QStyleOptionGraphicsItem:
    opt = QStyleOptionGraphicsItem(option)
    opt.state &= ~QStyle.StateFlag.State_Selected
    return opt


class AnnotationView(QGraphicsView):
    """Graphics view with fit-to-window behavior and wheel zoom."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._pixmap_item = None
        self._overlay_items: list[Any] = []
        self._bbox_overlay_items: dict[str, AnnotationView._EditableBBoxItem] = {}
        self._bbox_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._polygon_overlay_items: dict[str, list[Any]] = {}
        self._polygon_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._mask_overlay_items: dict[str, dict[str, Any]] = {}
        self._mask_overlay_arrays: dict[str, np.ndarray] = {}
        self._mask_overlay_origins: dict[str, tuple[float, float]] = {}
        self._mask_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._mask_overlay_generation: dict[str, int] = {}
        self._point_overlay_items: dict[str, list[Any]] = {}
        self._point_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._sam_prompt_overlay_items: dict[str, list[Any]] = {}
        self._sam_prompt_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._manual_zoom = False
        self._tool_mode = "pan_zoom"
        self._brush_size_px = 24
        self._eraser_size_px = 24
        self._sam_input_mode = "point"
        self._sam_point_label = "pos"
        self._box_drag_active = False
        self._box_drag_start: QPointF | None = None
        self._box_drag_current: QPointF | None = None
        self._box_preview_item: QGraphicsRectItem | None = None
        self._polygon_draw_points: list[QPointF] = []
        self._polygon_hover_point: QPointF | None = None
        self._polygon_preview_item: QGraphicsPathItem | None = None
        self._selected_mask_annotation_key: str | None = None
        self._brush_drag_active = False
        self._brush_session_key: str | None = None
        self._brush_session_before_mask: np.ndarray | None = None
        self._brush_session_mask: np.ndarray | None = None
        self._brush_session_dirty = False
        self._eraser_drag_active = False
        self._eraser_drag_key: str | None = None
        self._eraser_last_scene_pos: QPointF | None = None
        self._eraser_before_mask: np.ndarray | None = None
        self._eraser_work_mask: np.ndarray | None = None
        self._on_bbox_selected: Callable[[str | None, Qt.KeyboardModifier], None] | None = None
        self._on_bbox_changed: Callable[
            [str, tuple[float, float, float, float], tuple[float, float, float, float]], None
        ] | None = None
        self._on_polygon_changed: Callable[
            [str, list[list[tuple[float, float]]], list[list[tuple[float, float]]]], None
        ] | None = None
        self._on_polygon_draw_start: Callable[[], bool] | None = None
        self._can_edit_mask: Callable[[], bool] | None = None
        self._on_mask_brushed: Callable[[str | None, np.ndarray | None, np.ndarray], str | None] | None = None
        self._on_mask_erased: Callable[[str, np.ndarray, np.ndarray], None] | None = None
        self._on_bbox_prompt: Callable[[float, float, float, float], None] | None = None
        self._on_polygon_prompt: Callable[[list[tuple[float, float]]], None] | None = None
        self._on_sam_point_prompt: Callable[[float, float, str], None] | None = None
        self._on_sam_box_prompt: Callable[[float, float, float, float], None] | None = None
        self._on_sam_commit_requested: Callable[[], None] | None = None
        self._on_sam_reset_requested: Callable[[], None] | None = None
        self._suppress_select_release_once = False
        self._mask_raster_executor = ThreadPoolExecutor(max_workers=2)
        self._mask_raster_bridge = _MaskRasterBridge(self)
        self._mask_raster_bridge.raster_ready.connect(self._on_mask_raster_ready)

        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.set_tool_mode(self._tool_mode)

    def _build_circle_cursor(self, diameter: int, fill_alpha: int) -> QCursor:
        diameter = max(1, int(diameter))
        canvas_size = max(24, diameter + 8)
        pixmap = QPixmap(canvas_size, canvas_size)
        pixmap.fill(Qt.GlobalColor.transparent)

        center = canvas_size / 2.0
        radius = diameter / 2.0
        circle_rect = QRectF(
            center - radius,
            center - radius,
            float(diameter),
            float(diameter),
        )

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        outer_pen = QPen(QColor(0, 0, 0, 220))
        outer_pen.setWidth(2)
        painter.setPen(outer_pen)
        painter.setBrush(QBrush(QColor(255, 255, 255, max(0, min(255, int(fill_alpha))))))
        painter.drawEllipse(circle_rect)

        inner_pen = QPen(QColor(255, 255, 255, 220))
        inner_pen.setWidth(1)
        painter.setPen(inner_pen)
        painter.drawEllipse(circle_rect.adjusted(1.0, 1.0, -1.0, -1.0))
        painter.end()

        hot = int(round(center))
        return QCursor(pixmap, hot, hot)

    def _build_brush_cursor(self) -> QCursor:
        image_diameter = self._tool_diameter_px(self._brush_size_px)
        return self._build_circle_cursor(self._cursor_diameter_screen_px(image_diameter), 180)

    def _build_eraser_cursor(self) -> QCursor:
        image_diameter = self._tool_diameter_px(self._eraser_size_px)
        return self._build_circle_cursor(self._cursor_diameter_screen_px(image_diameter), 0)

    def _tool_radius_px(self, size_px: int) -> int:
        return max(1, int(size_px) // 2)

    def _tool_diameter_px(self, size_px: int) -> int:
        # Mask edits use an integer disk with <= radius, which spans (2r + 1) pixels.
        return (self._tool_radius_px(size_px) * 2) + 1

    def _view_scale(self) -> float:
        transform = self.transform()
        sx = abs(float(transform.m11()))
        sy = abs(float(transform.m22()))
        if sx <= 0.0 and sy <= 0.0:
            return 1.0
        if sx <= 0.0:
            return max(1e-6, sy)
        if sy <= 0.0:
            return max(1e-6, sx)
        return max(1e-6, (sx + sy) * 0.5)

    def _cursor_diameter_screen_px(self, image_diameter_px: int) -> int:
        # Cursor should represent image-space diameter at current zoom level.
        scale = self._view_scale()
        return max(1, int(round(float(image_diameter_px) * scale)))

    def _build_sam_point_cursor(self) -> QCursor:
        diameter = 14
        canvas_size = 22
        pixmap = QPixmap(canvas_size, canvas_size)
        pixmap.fill(Qt.GlobalColor.transparent)

        center = canvas_size / 2.0
        radius = diameter / 2.0
        circle_rect = QRectF(
            center - radius,
            center - radius,
            float(diameter),
            float(diameter),
        )

        is_negative = self._sam_point_label == "neg"
        fill_color = QColor(215, 53, 63, 220) if is_negative else QColor(26, 166, 76, 220)
        symbol = "-" if is_negative else "+"

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(fill_color))
        painter.drawEllipse(circle_rect)

        inner_pen = QPen(QColor(255, 255, 255, 220))
        inner_pen.setWidth(1)
        painter.setPen(inner_pen)
        painter.drawEllipse(circle_rect.adjusted(1.2, 1.2, -1.2, -1.2))

        font = painter.font()
        font.setBold(True)
        font.setPointSize(9)
        painter.setFont(font)
        painter.setPen(QPen(QColor(255, 255, 255, 250), 1))
        symbol_rect = circle_rect.adjusted(0.0, -0.6, 0.0, -0.6)
        painter.drawText(symbol_rect, Qt.AlignmentFlag.AlignCenter, symbol)
        painter.end()

        hot = int(round(center))
        return QCursor(pixmap, hot, hot)

    def _build_sam_box_cursor(self) -> QCursor:
        canvas_size = 20
        pixmap = QPixmap(canvas_size, canvas_size)
        pixmap.fill(Qt.GlobalColor.transparent)

        center = canvas_size / 2.0
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor(255, 255, 255, 245))
        pen.setWidth(2)
        painter.setPen(pen)
        arm = 5.0
        painter.drawLine(center - arm, center, center + arm, center)
        painter.drawLine(center, center - arm, center, center + arm)
        painter.end()

        hot = int(round(center))
        return QCursor(pixmap, hot, hot)

    def _refresh_cursor_for_mode(self) -> None:
        mode = self._tool_mode
        if mode == "pan_zoom":
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            return

        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        if mode == "select":
            self.setCursor(Qt.CursorShape.ArrowCursor)
        elif mode == "brush":
            self.setCursor(self._build_brush_cursor())
        elif mode == "eraser":
            self.setCursor(self._build_eraser_cursor())
        elif mode == "bbox":
            self.setCursor(self._build_sam_box_cursor())
        elif mode == "polygon":
            self.setCursor(self._build_sam_box_cursor())
        elif mode == "sam" and self._sam_input_mode == "point":
            self.setCursor(self._build_sam_point_cursor())
        elif mode == "sam" and self._sam_input_mode == "box":
            self.setCursor(self._build_sam_box_cursor())
        else:
            self.unsetCursor()

    def set_brush_size(self, size_px: int) -> None:
        self._brush_size_px = max(4, int(size_px))
        if self._tool_mode == "brush":
            self.setCursor(self._build_brush_cursor())

    def set_eraser_size(self, size_px: int) -> None:
        self._eraser_size_px = max(4, int(size_px))
        if self._tool_mode == "eraser":
            self.setCursor(self._build_eraser_cursor())

    def set_sam_input_mode(self, mode: str) -> None:
        self._sam_input_mode = "box" if mode == "box" else "point"
        self._refresh_cursor_for_mode()

    def set_sam_point_label(self, label: str) -> None:
        self._sam_point_label = "neg" if label == "neg" else "pos"
        self._refresh_cursor_for_mode()

    def _scene_mask_shape(self) -> tuple[int, int] | None:
        if self._pixmap_item is None:
            return None
        rect = self._scene.sceneRect()
        height = max(0, int(round(float(rect.height()))))
        width = max(0, int(round(float(rect.width()))))
        if height <= 0 or width <= 0:
            return None
        return (height, width)

    def _mask_to_canvas(self, mask_array: np.ndarray) -> np.ndarray:
        shape = self._scene_mask_shape()
        if shape is None:
            return np.array(mask_array, dtype=np.uint8, copy=True)
        canvas_h, canvas_w = shape
        source = np.array(mask_array, dtype=np.uint8, copy=False)
        if source.ndim == 3:
            source = source[:, :, 0]
        if source.ndim != 2:
            return np.zeros((canvas_h, canvas_w), dtype=np.uint8)
        if source.shape == (canvas_h, canvas_w):
            return np.array(source, dtype=np.uint8, copy=True)

        canvas = np.zeros((canvas_h, canvas_w), dtype=np.uint8)
        copy_h = min(canvas_h, source.shape[0])
        copy_w = min(canvas_w, source.shape[1])
        if copy_h > 0 and copy_w > 0:
            canvas[:copy_h, :copy_w] = source[:copy_h, :copy_w]
        return canvas

    def _mask_with_origin_to_canvas(
        self,
        mask_array: np.ndarray,
        origin: tuple[float, float] | None,
    ) -> np.ndarray:
        shape = self._scene_mask_shape()
        if shape is None:
            return np.array(mask_array, dtype=np.uint8, copy=True)
        canvas_h, canvas_w = shape

        source = np.array(mask_array, dtype=np.uint8, copy=False)
        if source.ndim == 3:
            source = source[:, :, 0]
        if source.ndim != 2:
            return np.zeros((canvas_h, canvas_w), dtype=np.uint8)

        ox = int(round(float(origin[0]))) if isinstance(origin, tuple) and len(origin) == 2 else 0
        oy = int(round(float(origin[1]))) if isinstance(origin, tuple) and len(origin) == 2 else 0

        x0 = max(0, ox)
        y0 = max(0, oy)
        x1 = min(canvas_w, ox + source.shape[1])
        y1 = min(canvas_h, oy + source.shape[0])
        if x0 >= x1 or y0 >= y1:
            return np.zeros((canvas_h, canvas_w), dtype=np.uint8)

        src_x0 = max(0, -ox)
        src_y0 = max(0, -oy)
        src_x1 = src_x0 + (x1 - x0)
        src_y1 = src_y0 + (y1 - y0)

        canvas = np.zeros((canvas_h, canvas_w), dtype=np.uint8)
        canvas[y0:y1, x0:x1] = source[src_y0:src_y1, src_x0:src_x1]
        return canvas

    def _ensure_brush_session(self, annotation_key: str | None) -> bool:
        scene_shape = self._scene_mask_shape()
        if scene_shape is None:
            return False

        if (
            self._brush_session_mask is not None
            and self._brush_session_mask.ndim == 2
            and self._brush_session_mask.shape == scene_shape
            and self._brush_session_key == annotation_key
        ):
            return True

        source_mask: np.ndarray | None = None
        if isinstance(annotation_key, str):
            cropped = self._mask_overlay_arrays.get(annotation_key)
            if isinstance(cropped, np.ndarray):
                source_mask = self._mask_with_origin_to_canvas(
                    cropped,
                    self._mask_overlay_origins.get(annotation_key),
                )

        if source_mask is None:
            source_mask = np.zeros(scene_shape, dtype=np.uint8)

        self._brush_session_key = annotation_key if isinstance(annotation_key, str) else None
        self._brush_session_before_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        self._brush_session_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        self._brush_session_dirty = False

        if isinstance(self._brush_session_key, str):
            self._render_mask_overlay(self._brush_session_key, self._brush_session_mask, (0.0, 0.0))
        return True

    def flush_brush_session(self) -> None:
        key = self._brush_session_key
        before = self._brush_session_before_mask
        after = self._brush_session_mask
        dirty = (
            self._brush_session_dirty
            and isinstance(before, np.ndarray)
            and isinstance(after, np.ndarray)
            and not np.array_equal(before, after)
        )

        if dirty and self._on_mask_brushed is not None:
            _ = self._on_mask_brushed(key if isinstance(key, str) else None, before, after)
        elif isinstance(key, str):
            cropped = self._mask_overlay_arrays.get(key)
            if isinstance(cropped, np.ndarray):
                self._render_mask_overlay(key, cropped, self._mask_overlay_origins.get(key, (0.0, 0.0)))

        self._brush_drag_active = False
        self._brush_session_key = None
        self._brush_session_before_mask = None
        self._brush_session_mask = None
        self._brush_session_dirty = False

    def prepare_brush_session(self, annotation_key: str | None) -> None:
        if self._tool_mode != "brush":
            return
        if self._brush_session_key == annotation_key and isinstance(self._brush_session_mask, np.ndarray):
            return
        self._ensure_brush_session(annotation_key)

    def is_brush_drag_active(self) -> bool:
        return bool(self._brush_drag_active)

    def _schedule_annotation_selected(
        self,
        annotation_key: str | None,
        modifiers: Qt.KeyboardModifier,
    ) -> None:
        callback = self._on_bbox_selected
        if callback is None:
            _debug_trace("_schedule_annotation_selected skipped (no callback)")
            return
        _debug_trace(
            f"_schedule_annotation_selected key={annotation_key!s} modifiers={modifiers!s}"
        )
        callback(annotation_key, modifiers)

    class _ResizeHandle(QGraphicsRectItem):
        def __init__(self, owner: "AnnotationView._EditableBBoxItem", role: str) -> None:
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

    class _EditableBBoxItem(QGraphicsRectItem):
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
            self._handle_map: dict[str, AnnotationView._ResizeHandle] = {}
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
                label_item = _create_label_badge(label, color, self)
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
                self._handle_map[role] = AnnotationView._ResizeHandle(self, role)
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
            super().paint(painter, _without_qt_selected_style(option), widget)

    class _SelectablePolygonItem(QGraphicsPolygonItem):
        HANDLE_SIZE = 9.0

        class _VertexHandle(QGraphicsRectItem):
            def __init__(self, owner: "AnnotationView._SelectablePolygonItem", index: int) -> None:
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
            self._vertex_handles: list[AnnotationView._SelectablePolygonItem._VertexHandle] = []
            self.set_interactive(interactive)

        def _polygon_points(self) -> list[tuple[float, float]]:
            return [
                (float(point.x()), float(point.y()))
                for point in self.polygon()
            ]

        def _layout_handles(self) -> None:
            while len(self._vertex_handles) < self.polygon().count():
                handle = AnnotationView._SelectablePolygonItem._VertexHandle(self, len(self._vertex_handles))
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
            super().paint(painter, _without_qt_selected_style(option), widget)

    class _SelectableMaskItem(QGraphicsPixmapItem):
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
            super().paint(painter, _without_qt_selected_style(option), widget)

    def clear_image(self) -> None:
        _debug_trace("clear_image start")
        self._replace_scene()
        self._pixmap_item = None
        self._overlay_items.clear()
        self._bbox_overlay_items.clear()
        self._bbox_overlay_state.clear()
        self._polygon_overlay_items.clear()
        self._polygon_overlay_state.clear()
        self._mask_overlay_items.clear()
        self._mask_overlay_arrays.clear()
        self._mask_overlay_origins.clear()
        self._mask_overlay_state.clear()
        self._mask_overlay_generation.clear()
        self._selected_mask_annotation_key = None
        self._brush_drag_active = False
        self._brush_session_key = None
        self._brush_session_before_mask = None
        self._brush_session_mask = None
        self._brush_session_dirty = False
        self._eraser_drag_active = False
        self._eraser_drag_key = None
        self._eraser_last_scene_pos = None
        self._eraser_before_mask = None
        self._eraser_work_mask = None
        self._point_overlay_items.clear()
        self._point_overlay_state.clear()
        self._sam_prompt_overlay_items.clear()
        self._sam_prompt_overlay_state.clear()
        self._box_preview_item = None
        self._polygon_preview_item = None
        self._box_drag_active = False
        self._box_drag_start = None
        self._box_drag_current = None
        self._polygon_draw_points = []
        self._polygon_hover_point = None
        self._manual_zoom = False
        self.resetTransform()
        _debug_trace("clear_image end")

    def set_image(self, pixmap: QPixmap) -> None:
        _debug_trace(
            f"set_image start width={pixmap.width()} height={pixmap.height()}"
        )
        self._replace_scene()
        self._pixmap_item = self._scene.addPixmap(pixmap)
        self._overlay_items.clear()
        self._bbox_overlay_items.clear()
        self._bbox_overlay_state.clear()
        self._polygon_overlay_items.clear()
        self._polygon_overlay_state.clear()
        self._mask_overlay_items.clear()
        self._mask_overlay_arrays.clear()
        self._mask_overlay_origins.clear()
        self._mask_overlay_state.clear()
        self._mask_overlay_generation.clear()
        self._selected_mask_annotation_key = None
        self._brush_drag_active = False
        self._brush_session_key = None
        self._brush_session_before_mask = None
        self._brush_session_mask = None
        self._brush_session_dirty = False
        self._eraser_drag_active = False
        self._eraser_drag_key = None
        self._eraser_last_scene_pos = None
        self._eraser_before_mask = None
        self._eraser_work_mask = None
        self._point_overlay_items.clear()
        self._point_overlay_state.clear()
        self._sam_prompt_overlay_items.clear()
        self._sam_prompt_overlay_state.clear()
        self._box_preview_item = None
        self._polygon_preview_item = None
        self._box_drag_active = False
        self._box_drag_start = None
        self._box_drag_current = None
        self._polygon_draw_points = []
        self._polygon_hover_point = None
        self._scene.setSceneRect(0, 0, pixmap.width(), pixmap.height())
        self._manual_zoom = False
        self.resetTransform()
        self._fit_scene()
        _debug_trace("set_image end")

    def clear_overlays(self) -> None:
        _debug_trace("clear_overlays start")
        for item in self._overlay_items:
            self._remove_scene_item(item)
        self._overlay_items.clear()
        self._bbox_overlay_items.clear()
        self._bbox_overlay_state.clear()
        self._polygon_overlay_items.clear()
        self._polygon_overlay_state.clear()
        self._mask_overlay_items.clear()
        self._mask_overlay_arrays.clear()
        self._mask_overlay_origins.clear()
        self._mask_overlay_state.clear()
        self._mask_overlay_generation.clear()
        self._selected_mask_annotation_key = None
        self._brush_drag_active = False
        self._brush_session_key = None
        self._brush_session_before_mask = None
        self._brush_session_mask = None
        self._brush_session_dirty = False
        self._eraser_drag_active = False
        self._eraser_drag_key = None
        self._eraser_last_scene_pos = None
        self._eraser_before_mask = None
        self._eraser_work_mask = None
        self._point_overlay_items.clear()
        self._point_overlay_state.clear()
        self._sam_prompt_overlay_items.clear()
        self._sam_prompt_overlay_state.clear()
        self._clear_box_preview()
        self._clear_polygon_preview()
        self._box_drag_active = False
        self._box_drag_start = None
        self._box_drag_current = None
        self._polygon_draw_points = []
        self._polygon_hover_point = None
        _debug_trace("clear_overlays end")

    def __del__(self) -> None:
        try:
            self._mask_raster_executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    def _remove_scene_item(self, item: Any) -> None:
        try:
            owner_scene = item.scene() if hasattr(item, "scene") else None
            if owner_scene is not None:
                owner_scene.removeItem(item)
            else:
                self._scene.removeItem(item)
        except RuntimeError:
            pass

    def _replace_scene(self) -> None:
        old_scene = self._scene
        new_scene = QGraphicsScene(self)
        self._scene = new_scene
        self.setScene(new_scene)
        if old_scene is not None and old_scene is not new_scene:
            old_scene.deleteLater()

    def _remove_scene_items(self, items: list[Any]) -> None:
        for item in items:
            self._remove_scene_item(item)

    def _track_overlay_item(self, item: Any) -> None:
        self._overlay_items.append(item)

    def _untrack_overlay_item(self, item: Any) -> None:
        while item in self._overlay_items:
            self._overlay_items.remove(item)

    def _on_mask_raster_ready(self, annotation_key: str, generation: int, rgba: object) -> None:
        current_generation = self._mask_overlay_generation.get(annotation_key)
        if current_generation != generation:
            return
        mask_entry = self._mask_overlay_items.get(annotation_key)
        if mask_entry is None:
            return
        if bool(mask_entry.get("suppress_async_overwrite", False)):
            return
        if not isinstance(rgba, np.ndarray) or rgba.ndim != 3 or rgba.shape[2] != 4:
            return

        height, width = rgba.shape[:2]
        image = QImage(
            rgba.data,
            width,
            height,
            width * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()
        pixmap = QPixmap.fromImage(image)

        pixmap_item = mask_entry.get("pixmap_item")
        if pixmap_item is None:
            pixmap_item = self._scene.addPixmap(pixmap)
            mask_entry["pixmap_item"] = pixmap_item
            self._overlay_items.append(pixmap_item)
        else:
            pixmap_item.setPixmap(pixmap)
        origin = mask_entry.get("origin")
        if isinstance(origin, tuple) and len(origin) == 2:
            pixmap_item.setPos(float(origin[0]), float(origin[1]))

    def set_tool_mode(self, mode: str) -> None:
        self._tool_mode = mode
        self._refresh_cursor_for_mode()

    def set_annotation_callbacks(
        self,
        on_bbox_selected: Callable[[str | None, Qt.KeyboardModifier], None] | None,
        on_bbox_changed: Callable[
            [str, tuple[float, float, float, float], tuple[float, float, float, float]], None
        ]
        | None,
        on_polygon_changed: Callable[
            [str, list[list[tuple[float, float]]], list[list[tuple[float, float]]]], None
        ]
        | None,
        can_edit_mask: Callable[[], bool] | None,
        on_mask_brushed: Callable[[str | None, np.ndarray | None, np.ndarray], str | None] | None,
        on_mask_erased: Callable[[str, np.ndarray, np.ndarray], None] | None,
        on_bbox_prompt: Callable[[float, float, float, float], None] | None,
        on_polygon_draw_start: Callable[[], bool] | None,
        on_polygon_prompt: Callable[[list[tuple[float, float]]], None] | None,
        on_sam_point_prompt: Callable[[float, float, str], None] | None,
        on_sam_box_prompt: Callable[[float, float, float, float], None] | None,
        on_sam_commit_requested: Callable[[], None] | None,
        on_sam_reset_requested: Callable[[], None] | None,
    ) -> None:
        self._on_bbox_selected = on_bbox_selected
        self._on_bbox_changed = on_bbox_changed
        self._on_polygon_changed = on_polygon_changed
        self._can_edit_mask = can_edit_mask
        self._on_mask_brushed = on_mask_brushed
        self._on_mask_erased = on_mask_erased
        self._on_bbox_prompt = on_bbox_prompt
        self._on_polygon_draw_start = on_polygon_draw_start
        self._on_polygon_prompt = on_polygon_prompt
        self._on_sam_point_prompt = on_sam_point_prompt
        self._on_sam_box_prompt = on_sam_box_prompt
        self._on_sam_commit_requested = on_sam_commit_requested
        self._on_sam_reset_requested = on_sam_reset_requested

    def _is_selectable_annotation_item(self, item: Any) -> bool:
        current = item
        while current is not None:
            if isinstance(
                current,
                (
                    AnnotationView._EditableBBoxItem,
                    AnnotationView._SelectablePolygonItem,
                    AnnotationView._SelectableMaskItem,
                ),
            ):
                return True
            current = current.parentItem() if hasattr(current, "parentItem") else None
        return False

    def _annotation_key_for_item(self, item: Any) -> str | None:
        current = item
        while current is not None:
            if isinstance(
                current,
                (
                    AnnotationView._EditableBBoxItem,
                    AnnotationView._SelectablePolygonItem,
                    AnnotationView._SelectableMaskItem,
                ),
            ):
                return current.annotation_key
            key_value = current.data(0) if hasattr(current, "data") else None
            if isinstance(key_value, str) and key_value:
                return key_value
            current = current.parentItem() if hasattr(current, "parentItem") else None
        return None

    def _clamp_scene_position(self, scene_pos: QPointF) -> QPointF:
        scene_rect = self._scene.sceneRect()
        clamped_x = min(max(float(scene_pos.x()), float(scene_rect.left())), float(scene_rect.right()))
        clamped_y = min(max(float(scene_pos.y()), float(scene_rect.top())), float(scene_rect.bottom()))
        return QPointF(clamped_x, clamped_y)

    def _update_box_preview(self) -> None:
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
            self._scene.addItem(item)
            self._box_preview_item = item

        self._box_preview_item.setRect(x0, y0, width, height)

    def _clear_box_preview(self) -> None:
        if self._box_preview_item is not None:
            self._remove_scene_item(self._box_preview_item)
            self._box_preview_item = None

    def _start_box_drag(self, scene_pos: QPointF) -> None:
        self._box_drag_active = True
        self._box_drag_start = scene_pos
        self._box_drag_current = scene_pos
        self._update_box_preview()

    def _update_box_drag(self, scene_pos: QPointF) -> None:
        self._box_drag_current = scene_pos
        self._update_box_preview()

    def _finish_box_drag(self) -> tuple[float, float, float, float] | None:
        start = self._box_drag_start
        end = self._box_drag_current
        self._box_drag_active = False
        self._box_drag_start = None
        self._box_drag_current = None
        self._clear_box_preview()

        if not isinstance(start, QPointF) or not isinstance(end, QPointF):
            return None
        x0 = min(float(start.x()), float(end.x()))
        y0 = min(float(start.y()), float(end.y()))
        x1 = max(float(start.x()), float(end.x()))
        y1 = max(float(start.y()), float(end.y()))
        if (x1 - x0) < 1.0 or (y1 - y0) < 1.0:
            return None
        return (x0, y0, x1, y1)

    def _update_polygon_preview(self) -> None:
        if not self._polygon_draw_points:
            self._clear_polygon_preview()
            return

        path = QPainterPath()
        path.moveTo(self._polygon_draw_points[0])
        for point in self._polygon_draw_points[1:]:
            path.lineTo(point)

        if isinstance(self._polygon_hover_point, QPointF):
            path.lineTo(self._polygon_hover_point)

        if len(self._polygon_draw_points) >= 2:
            path.lineTo(self._polygon_draw_points[0])

        if self._polygon_preview_item is None:
            item = QGraphicsPathItem()
            pen = QPen(QColor(0, 255, 0, 245))
            pen.setWidth(2)
            item.setPen(pen)
            item.setBrush(QBrush(QColor(0, 255, 0, 30)))
            item.setZValue(5.0)
            self._scene.addItem(item)
            self._polygon_preview_item = item

        self._polygon_preview_item.setPath(path)

    def _clear_polygon_preview(self) -> None:
        if self._polygon_preview_item is not None:
            self._remove_scene_item(self._polygon_preview_item)
            self._polygon_preview_item = None

    def _cancel_polygon_draw(self) -> None:
        self._polygon_draw_points = []
        self._polygon_hover_point = None
        self._clear_polygon_preview()

    def _add_polygon_point(self, scene_pos: QPointF) -> tuple[bool, list[tuple[float, float]] | None]:
        if not self._polygon_draw_points:
            self._polygon_draw_points = [scene_pos]
            self._polygon_hover_point = scene_pos
            self._update_polygon_preview()
            return (False, None)

        first = self._polygon_draw_points[0]
        if len(self._polygon_draw_points) >= 3:
            close_threshold = 8.0
            dx = float(scene_pos.x() - first.x())
            dy = float(scene_pos.y() - first.y())
            if (dx * dx + dy * dy) <= (close_threshold * close_threshold):
                points = [(float(point.x()), float(point.y())) for point in self._polygon_draw_points]
                self._cancel_polygon_draw()
                return (True, points)

        self._polygon_draw_points.append(scene_pos)
        self._polygon_hover_point = scene_pos
        self._update_polygon_preview()
        return (False, None)

    def _finish_polygon_draw(self) -> list[tuple[float, float]] | None:
        if len(self._polygon_draw_points) < 3:
            self._cancel_polygon_draw()
            return None
        points = [(float(point.x()), float(point.y())) for point in self._polygon_draw_points]
        self._cancel_polygon_draw()
        return points

    def set_bbox_overlays(
        self,
        overlays: list[tuple[tuple[float, float, float, float], str, QColor, str, bool, str]],
        id_font_size: int = 9,
    ) -> None:
        if self._pixmap_item is None:
            return

        scene_bounds = self._scene.sceneRect()
        is_select_mode = self._tool_mode == "select"

        seen_keys: set[str] = set()
        for index, overlay in enumerate(overlays):
            (x, y, w, h), label, color, anno_id, is_selected, annotation_key = overlay
            if w <= 0 or h <= 0:
                continue

            key = annotation_key if isinstance(annotation_key, str) and annotation_key else f"bbox:{index}"
            seen_keys.add(key)
            state = (
                float(x),
                float(y),
                float(w),
                float(h),
                label,
                color.rgba(),
                anno_id,
                bool(is_selected),
                bool(is_select_mode),
                int(id_font_size),
            )
            if self._bbox_overlay_state.get(key) == state:
                continue

            previous = self._bbox_overlay_items.pop(key, None)
            if previous is not None:
                self._remove_scene_item(previous)
                self._untrack_overlay_item(previous)

            rect_item = AnnotationView._EditableBBoxItem(
                annotation_key=key,
                bbox=(float(x), float(y), float(w), float(h)),
                color=color,
                label=label,
                anno_id=anno_id,
                id_font_size=id_font_size,
                selected=is_selected,
                interactive=is_select_mode,
                scene_bounds=scene_bounds,
                on_selected=self._on_bbox_selected,
                on_changed=self._on_bbox_changed,
            )
            self._scene.addItem(rect_item)
            self._track_overlay_item(rect_item)
            self._bbox_overlay_items[key] = rect_item
            self._bbox_overlay_state[key] = state

        stale_keys = [key for key in self._bbox_overlay_items.keys() if key not in seen_keys]
        for key in stale_keys:
            item = self._bbox_overlay_items.pop(key, None)
            if item is not None:
                self._remove_scene_item(item)
                self._untrack_overlay_item(item)
            self._bbox_overlay_state.pop(key, None)

    def set_segmentation_overlays(
        self,
        polygon_overlays: list[
            tuple[list[list[tuple[float, float]]], tuple[float, float] | None, str, QColor, str, bool, str]
        ],
        mask_overlays: list[
            tuple[
                np.ndarray,
                tuple[float, float] | None,
                tuple[float, float] | None,
                tuple[float, float] | None,
                str,
                QColor,
                str,
                bool,
                str,
            ]
        ],
        id_font_size: int = 9,
    ) -> None:
        if self._pixmap_item is None:
            return

        is_select_mode = self._tool_mode == "select"
        self._selected_mask_annotation_key = None

        seen_polygon_keys: set[str] = set()
        for index, overlay in enumerate(polygon_overlays):
            if len(overlay) == 7:
                polygons, anchor, label, color, anno_id, is_selected, annotation_key = overlay
            else:
                polygons, anchor, label, color, anno_id, is_selected = overlay
                annotation_key = f"polygon:{index}"

            key = annotation_key if isinstance(annotation_key, str) and annotation_key else f"polygon:{index}"
            seen_polygon_keys.add(key)
            state = (
                tuple(tuple(tuple(point) for point in polygon) for polygon in polygons),
                anchor,
                label,
                color.rgba(),
                anno_id,
                bool(is_selected),
                bool(is_select_mode),
                int(id_font_size),
            )
            if self._polygon_overlay_state.get(key) == state:
                continue

            previous_items = self._polygon_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)

            pen = QPen(color)
            pen.setWidth(4 if is_selected else 2)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            pen.setCapStyle(Qt.PenCapStyle.SquareCap)

            fill_color = QColor(color)
            # For selected polygons, divide by 1.2; unselected by 1.5 - gentler to preserve slider responsiveness
            fill_color.setAlpha(max(20, (color.alpha() * 5 // 6) if is_selected else (color.alpha() * 2 // 3)))
            brush = QBrush(fill_color)

            created_items: list[Any] = []

            for polygon in polygons:
                qpolygon = QPolygonF([QPointF(x, y) for x, y in polygon])

                polygon_index = len(created_items)

                def _on_polygon_item_changed(
                    before: list[tuple[float, float]],
                    after: list[tuple[float, float]],
                    *,
                    annotation_key: str = key,
                    target_index: int = polygon_index,
                    original_polygons: list[list[tuple[float, float]]] = polygons,
                ) -> None:
                    if self._on_polygon_changed is None:
                        return
                    if target_index < 0 or target_index >= len(original_polygons):
                        return
                    before_all = [list(points) for points in original_polygons]
                    after_all = [list(points) for points in original_polygons]
                    before_all[target_index] = list(before)
                    after_all[target_index] = list(after)
                    self._on_polygon_changed(annotation_key, before_all, after_all)

                polygon_item = AnnotationView._SelectablePolygonItem(
                    annotation_key=key,
                    interactive=is_select_mode,
                    on_selected=self._on_bbox_selected,
                    on_changed=_on_polygon_item_changed,
                    scene_bounds=self._scene.sceneRect(),
                )
                polygon_item.setPolygon(qpolygon)
                polygon_item.setPen(pen)
                polygon_item.setBrush(brush)
                self._scene.addItem(polygon_item)
                if is_selected and is_select_mode:
                    polygon_item.setSelected(True)
                self._track_overlay_item(polygon_item)
                created_items.append(polygon_item)

            label_items = self._create_overlay_labels(
                anchor,
                label,
                color,
                anno_id,
                id_font_size,
                annotation_key=key,
            )
            for item in label_items:
                if item is not None:
                    self._track_overlay_item(item)
                    created_items.append(item)

            self._polygon_overlay_items[key] = created_items
            self._polygon_overlay_state[key] = state

        stale_polygon_keys = [key for key in self._polygon_overlay_items.keys() if key not in seen_polygon_keys]
        for key in stale_polygon_keys:
            previous_items = self._polygon_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)
            self._polygon_overlay_state.pop(key, None)

        seen_mask_keys: set[str] = set()
        for index, overlay in enumerate(mask_overlays):
            if len(overlay) == 9:
                mask_array, anchor, id_anchor, mask_origin, label, color, anno_id, is_selected, annotation_key = overlay
            elif len(overlay) == 8:
                mask_array, anchor, mask_origin, label, color, anno_id, is_selected, annotation_key = overlay
                id_anchor = anchor
            elif len(overlay) == 7:
                mask_array, anchor, label, color, anno_id, is_selected, annotation_key = overlay
                id_anchor = anchor
                mask_origin = (0.0, 0.0)
            else:
                mask_array, anchor, label, color, anno_id, is_selected = overlay
                annotation_key = f"mask:{index}"
                id_anchor = anchor
                mask_origin = (0.0, 0.0)

            if mask_array.ndim == 3:
                mask_array = mask_array[:, :, 0]
            if mask_array.ndim != 2:
                continue

            key = annotation_key if isinstance(annotation_key, str) and annotation_key else f"mask:{index}"
            seen_mask_keys.add(key)
            cropped_mask = np.array(mask_array, dtype=np.uint8, copy=True)
            self._mask_overlay_arrays[key] = cropped_mask
            origin = mask_origin if isinstance(mask_origin, tuple) and len(mask_origin) == 2 else (0.0, 0.0)
            self._mask_overlay_origins[key] = (float(origin[0]), float(origin[1]))
            if bool(is_selected):
                self._selected_mask_annotation_key = key
            fill_color = QColor(color)
            # For selected masks, divide by 1.2; unselected by 1.5 - gentler to preserve slider responsiveness
            fill_color.setAlpha(max(20, (color.alpha() * 5 // 6) if is_selected else (color.alpha() * 2 // 3)))

            state = (
                int(id(cropped_mask)),
                cropped_mask.shape,
                self._mask_overlay_origins[key],
                anchor,
                id_anchor,
                label,
                fill_color.rgba(),
                anno_id,
                bool(is_selected),
                bool(is_select_mode),
                int(id_font_size),
            )

            mask_entry = self._mask_overlay_items.get(key)
            if mask_entry is None:
                pixmap_item = AnnotationView._SelectableMaskItem(
                    annotation_key=key,
                    interactive=is_select_mode,
                    on_selected=self._on_bbox_selected,
                )
                self._scene.addItem(pixmap_item)
                mask_entry = {
                    "pixmap_item": pixmap_item,
                    "label_item": None,
                    "id_item": None,
                    "origin": (0.0, 0.0),
                    "fill_rgba": int(fill_color.rgba()),
                    "suppress_async_overwrite": False,
                }
                self._track_overlay_item(mask_entry["pixmap_item"])
                self._mask_overlay_items[key] = mask_entry
            mask_entry["origin"] = self._mask_overlay_origins[key]
            mask_entry["fill_rgba"] = int(fill_color.rgba())
            mask_entry["suppress_async_overwrite"] = False

            pixmap_item = mask_entry.get("pixmap_item")
            if isinstance(pixmap_item, AnnotationView._SelectableMaskItem):
                pixmap_item.set_interactive(is_select_mode)
                if is_select_mode:
                    pixmap_item.setSelected(bool(is_selected))

            if self._mask_overlay_state.get(key) != state:
                rgba_color = (
                    fill_color.red(),
                    fill_color.green(),
                    fill_color.blue(),
                    fill_color.alpha(),
                )
                generation = self._mask_overlay_generation.get(key, 0) + 1
                self._mask_overlay_generation[key] = generation
                mask_copy = np.array(cropped_mask, copy=True)
                future = self._mask_raster_executor.submit(_build_mask_rgba, mask_copy, rgba_color)

                def _emit_ready(result_future, annotation_key: str = key, generation_id: int = generation) -> None:
                    try:
                        rgba_result = result_future.result()
                    except Exception:
                        return
                    self._mask_raster_bridge.raster_ready.emit(annotation_key, generation_id, rgba_result)

                future.add_done_callback(_emit_ready)
                self._mask_overlay_state[key] = state

            for label_item_key in ("label_item", "id_item"):
                previous_item = mask_entry.get(label_item_key)
                if previous_item is not None:
                    self._remove_scene_item(previous_item)
                    self._untrack_overlay_item(previous_item)
                mask_entry[label_item_key] = None

            label_item, id_item = self._create_overlay_labels(
                anchor,
                label,
                color,
                anno_id,
                id_font_size,
                id_anchor=id_anchor,
                annotation_key=key,
            )
            if label_item is not None:
                self._track_overlay_item(label_item)
            if id_item is not None:
                self._track_overlay_item(id_item)
            mask_entry["label_item"] = label_item
            mask_entry["id_item"] = id_item

        stale_mask_keys = [key for key in self._mask_overlay_items.keys() if key not in seen_mask_keys]
        for key in stale_mask_keys:
            mask_entry = self._mask_overlay_items.pop(key, None)
            if mask_entry is None:
                continue
            for item_key in ("pixmap_item", "label_item", "id_item"):
                item = mask_entry.get(item_key)
                if item is not None:
                    self._remove_scene_item(item)
                    self._untrack_overlay_item(item)
            self._mask_overlay_state.pop(key, None)
            self._mask_overlay_generation.pop(key, None)
            self._mask_overlay_arrays.pop(key, None)
            self._mask_overlay_origins.pop(key, None)

    def _set_mask_entry_pixmap(self, mask_entry: dict[str, Any], rgba: np.ndarray) -> None:
        if not isinstance(rgba, np.ndarray) or rgba.ndim != 3 or rgba.shape[2] != 4:
            return
        height, width = rgba.shape[:2]
        image = QImage(
            rgba.data,
            width,
            height,
            width * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()
        pixmap = QPixmap.fromImage(image)
        pixmap_item = mask_entry.get("pixmap_item")
        if pixmap_item is not None:
            pixmap_item.setPixmap(pixmap)

    def _render_mask_overlay(
        self,
        annotation_key: str,
        mask_array: np.ndarray,
        origin: tuple[float, float] | None = None,
        *,
        suppress_async_overwrite: bool = False,
    ) -> None:
        mask_entry = self._mask_overlay_items.get(annotation_key)
        if mask_entry is None:
            return
        if suppress_async_overwrite:
            mask_entry["suppress_async_overwrite"] = True
        fill_rgba = mask_entry.get("fill_rgba")
        if not isinstance(fill_rgba, int):
            state = self._mask_overlay_state.get(annotation_key)
            if isinstance(state, tuple) and len(state) > 6 and isinstance(state[6], int):
                fill_rgba = state[6]
            elif isinstance(state, tuple) and len(state) > 4 and isinstance(state[4], int):
                fill_rgba = state[4]
            else:
                fill_rgba = QColor(0, 255, 0, 120).rgba()
        color = QColor.fromRgba(fill_rgba)
        rgba = _build_mask_rgba(
            mask_array,
            (color.red(), color.green(), color.blue(), color.alpha()),
        )
        self._set_mask_entry_pixmap(mask_entry, rgba)
        pixmap_item = mask_entry.get("pixmap_item")
        if pixmap_item is not None:
            target_origin = origin if isinstance(origin, tuple) and len(origin) == 2 else mask_entry.get("origin")
            if isinstance(target_origin, tuple) and len(target_origin) == 2:
                pixmap_item.setPos(float(target_origin[0]), float(target_origin[1]))

    def _erase_mask_at(self, annotation_key: str, scene_pos: QPointF, *, render: bool = True) -> bool:
        mask_array = self._eraser_work_mask
        if mask_array is None or mask_array.ndim != 2:
            return False

        h, w = mask_array.shape
        cx = int(round(float(scene_pos.x())))
        cy = int(round(float(scene_pos.y())))
        radius = self._tool_radius_px(self._eraser_size_px)

        min_x = max(0, cx - radius)
        max_x = min(w - 1, cx + radius)
        min_y = max(0, cy - radius)
        max_y = min(h - 1, cy + radius)
        if min_x > max_x or min_y > max_y:
            return False

        region = mask_array[min_y : max_y + 1, min_x : max_x + 1]
        if region.size == 0:
            return False

        yy, xx = np.ogrid[min_y : max_y + 1, min_x : max_x + 1]
        disk = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius * radius
        foreground = region > 0
        to_clear = disk & foreground
        if not np.any(to_clear):
            return False

        region[to_clear] = 0
        if render:
            self._render_mask_overlay(
                annotation_key,
                mask_array,
                (0.0, 0.0),
                suppress_async_overwrite=True,
            )
            self.viewport().update()
        return True

    def _erase_mask_stroke(self, annotation_key: str, start_pos: QPointF, end_pos: QPointF) -> bool:
        radius = self._tool_radius_px(self._eraser_size_px)
        step = max(1.0, radius * 0.5)

        x0 = float(start_pos.x())
        y0 = float(start_pos.y())
        x1 = float(end_pos.x())
        y1 = float(end_pos.y())
        dx = x1 - x0
        dy = y1 - y0
        distance = float((dx * dx + dy * dy) ** 0.5)
        steps = max(1, int(distance / step))

        changed = False
        for idx in range(steps + 1):
            t = float(idx) / float(steps)
            point = QPointF(x0 + (dx * t), y0 + (dy * t))
            if self._erase_mask_at(annotation_key, point, render=False):
                changed = True

        if changed:
            mask_array = self._eraser_work_mask
            if isinstance(mask_array, np.ndarray):
                self._render_mask_overlay(
                    annotation_key,
                    mask_array,
                    (0.0, 0.0),
                    suppress_async_overwrite=True,
                )
                self.viewport().update()
        return changed

    def _paint_mask_at(self, annotation_key: str | None, scene_pos: QPointF) -> bool:
        mask_array = self._brush_session_mask
        if mask_array is None or mask_array.ndim != 2:
            return False

        h, w = mask_array.shape
        cx = int(round(float(scene_pos.x())))
        cy = int(round(float(scene_pos.y())))
        radius = self._tool_radius_px(self._brush_size_px)

        min_x = max(0, cx - radius)
        max_x = min(w - 1, cx + radius)
        min_y = max(0, cy - radius)
        max_y = min(h - 1, cy + radius)
        if min_x > max_x or min_y > max_y:
            return False

        region = mask_array[min_y : max_y + 1, min_x : max_x + 1]
        if region.size == 0:
            return False

        yy, xx = np.ogrid[min_y : max_y + 1, min_x : max_x + 1]
        disk = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius * radius
        to_set = disk & (region == 0)
        if not np.any(to_set):
            return False

        region[to_set] = 1
        self._brush_session_dirty = True
        return True

    def _render_brush_session_preview(self) -> None:
        key = self._brush_session_key
        mask = self._brush_session_mask
        if not isinstance(key, str):
            return
        if not isinstance(mask, np.ndarray) or mask.ndim != 2:
            return
        self._render_mask_overlay(key, mask, (0.0, 0.0), suppress_async_overwrite=True)
        self.viewport().update()

    def _materialize_brush_annotation_if_needed(self) -> None:
        if isinstance(self._brush_session_key, str):
            return
        if self._on_mask_brushed is None:
            return
        before = self._brush_session_before_mask
        after = self._brush_session_mask
        if not isinstance(before, np.ndarray) or not isinstance(after, np.ndarray):
            return
        if after.ndim != 2 or not np.any(after > 0):
            return

        created_key = self._on_mask_brushed(None, before, after)
        if not isinstance(created_key, str):
            return

        # Start a keyed session from the current painted mask so flush only commits subsequent deltas.
        self._brush_session_key = created_key
        self._brush_session_before_mask = np.array(after, dtype=np.uint8, copy=True)
        self._brush_session_dirty = False
        self._render_brush_session_preview()

    def mousePressEvent(self, event) -> None:
        if self._tool_mode == "select" and event.button() == Qt.MouseButton.LeftButton:
            self._suppress_select_release_once = False
            modifiers = event.modifiers()
            has_multi = bool(modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
            if not has_multi:
                clicked_item = self.itemAt(event.position().toPoint())
                clicked_key = self._annotation_key_for_item(clicked_item)
                _debug_trace(
                    f"mousePressEvent(select) clicked_key={clicked_key!s} item_type={type(clicked_item).__name__ if clicked_item is not None else 'None'}"
                )
                if clicked_key is None:
                    _debug_trace("mousePressEvent(select) -> clear selection")
                    self._schedule_annotation_selected(None, modifiers)
                    self._suppress_select_release_once = True
                    event.accept()
                    return
                if not self._is_selectable_annotation_item(clicked_item):
                    _debug_trace("mousePressEvent(select) non-selectable child -> select owning annotation")
                    self._schedule_annotation_selected(clicked_key, modifiers)
                    self._suppress_select_release_once = True
                    event.accept()
                    return

        if (
            self._tool_mode == "sam"
            and self._sam_input_mode == "point"
            and event.button() == Qt.MouseButton.LeftButton
        ):
            if self._pixmap_item is None:
                event.accept()
                return
            scene_pos = self.mapToScene(event.position().toPoint())
            scene_rect = self._scene.sceneRect()
            if not scene_rect.contains(scene_pos):
                event.accept()
                return
            if self._on_sam_point_prompt is not None:
                self._on_sam_point_prompt(
                    float(scene_pos.x()),
                    float(scene_pos.y()),
                    self._sam_point_label,
                )
            event.accept()
            return

        if (
            self._tool_mode == "sam"
            and self._sam_input_mode == "box"
            and event.button() == Qt.MouseButton.LeftButton
        ):
            if self._pixmap_item is None:
                event.accept()
                return
            scene_pos = self._clamp_scene_position(self.mapToScene(event.position().toPoint()))
            self._start_box_drag(scene_pos)
            event.accept()
            return

        if self._tool_mode == "bbox" and event.button() == Qt.MouseButton.LeftButton:
            if self._pixmap_item is None:
                event.accept()
                return
            scene_pos = self._clamp_scene_position(self.mapToScene(event.position().toPoint()))
            self._start_box_drag(scene_pos)
            event.accept()
            return

        if self._tool_mode == "polygon" and event.button() == Qt.MouseButton.LeftButton:
            if self._pixmap_item is None:
                event.accept()
                return
            scene_pos = self._clamp_scene_position(self.mapToScene(event.position().toPoint()))
            if not self._polygon_draw_points and self._on_polygon_draw_start is not None:
                if not self._on_polygon_draw_start():
                    event.accept()
                    return
            finished, points = self._add_polygon_point(scene_pos)
            if finished and points is not None and self._on_polygon_prompt is not None:
                self._on_polygon_prompt(points)
            event.accept()
            return

        if self._tool_mode == "polygon" and event.button() == Qt.MouseButton.RightButton:
            points = self._finish_polygon_draw()
            if points is not None and self._on_polygon_prompt is not None:
                self._on_polygon_prompt(points)
            event.accept()
            return

        if self._tool_mode == "brush" and event.button() == Qt.MouseButton.LeftButton:
            if self._can_edit_mask is not None and not self._can_edit_mask():
                event.accept()
                return

            selected_key = self._selected_mask_annotation_key
            if not self._ensure_brush_session(selected_key if isinstance(selected_key, str) else None):
                event.accept()
                return

            self._brush_drag_active = True
            scene_pos = self.mapToScene(event.position().toPoint())
            painted = self._paint_mask_at(self._brush_session_key, scene_pos)
            if painted:
                self._materialize_brush_annotation_if_needed()
            self._render_brush_session_preview()
            event.accept()
            return

        if self._tool_mode != "eraser" or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        if self._can_edit_mask is not None and not self._can_edit_mask():
            event.accept()
            return

        key = self._selected_mask_annotation_key
        if not isinstance(key, str):
            event.accept()
            return

        source_mask = self._mask_overlay_arrays.get(key)
        if not isinstance(source_mask, np.ndarray) or source_mask.ndim != 2:
            event.accept()
            return

        source_mask = self._mask_with_origin_to_canvas(source_mask, self._mask_overlay_origins.get(key))

        self._eraser_drag_active = True
        self._eraser_drag_key = key
        self._eraser_before_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        self._eraser_work_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        scene_pos = self.mapToScene(event.position().toPoint())
        self._eraser_last_scene_pos = scene_pos
        self._erase_mask_stroke(key, scene_pos, scene_pos)
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._tool_mode == "sam" and self._sam_input_mode == "box" and self._box_drag_active:
            self._update_box_drag(self._clamp_scene_position(self.mapToScene(event.position().toPoint())))
            event.accept()
            return
        if self._tool_mode == "bbox" and self._box_drag_active:
            self._update_box_drag(self._clamp_scene_position(self.mapToScene(event.position().toPoint())))
            event.accept()
            return
        if self._tool_mode == "polygon" and self._polygon_draw_points:
            self._polygon_hover_point = self._clamp_scene_position(self.mapToScene(event.position().toPoint()))
            self._update_polygon_preview()
            event.accept()
            return
        if self._tool_mode == "brush" and self._brush_drag_active:
            scene_pos = self.mapToScene(event.position().toPoint())
            painted = self._paint_mask_at(self._brush_session_key, scene_pos)
            if painted:
                self._materialize_brush_annotation_if_needed()
            self._render_brush_session_preview()
            event.accept()
            return
        if self._tool_mode == "eraser" and self._eraser_drag_active and self._eraser_drag_key is not None:
            scene_pos = self.mapToScene(event.position().toPoint())
            start_pos = self._eraser_last_scene_pos if isinstance(self._eraser_last_scene_pos, QPointF) else scene_pos
            self._erase_mask_stroke(self._eraser_drag_key, start_pos, scene_pos)
            self._eraser_last_scene_pos = scene_pos
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if (
            self._tool_mode == "select"
            and event.button() == Qt.MouseButton.LeftButton
            and self._suppress_select_release_once
        ):
            _debug_trace("mouseReleaseEvent(select) suppressed due to pre-handled click")
            self._suppress_select_release_once = False
            event.accept()
            return

        if (
            self._tool_mode == "sam"
            and self._sam_input_mode == "box"
            and event.button() == Qt.MouseButton.LeftButton
        ):
            box = self._finish_box_drag()
            if box is not None and self._on_sam_box_prompt is not None:
                self._on_sam_box_prompt(*box)
            event.accept()
            return

        if self._tool_mode == "bbox" and event.button() == Qt.MouseButton.LeftButton:
            box = self._finish_box_drag()
            if box is not None and self._on_bbox_prompt is not None:
                self._on_bbox_prompt(*box)
            event.accept()
            return

        if self._tool_mode == "polygon" and event.button() in {
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.RightButton,
        }:
            event.accept()
            return

        if self._tool_mode == "brush" and event.button() == Qt.MouseButton.LeftButton:
            if not self._brush_drag_active:
                event.accept()
                return
            self._brush_drag_active = False
            event.accept()
            return

        if self._tool_mode != "eraser" or event.button() != Qt.MouseButton.LeftButton:
            if self._tool_mode == "select" and event.button() == Qt.MouseButton.LeftButton:
                _debug_trace("mouseReleaseEvent(select) forwarding to super")
            super().mouseReleaseEvent(event)
            return

        if not self._eraser_drag_active:
            event.accept()
            return

        key = self._eraser_drag_key
        before = self._eraser_before_mask
        after = self._eraser_work_mask
        self._eraser_drag_active = False
        self._eraser_drag_key = None
        self._eraser_last_scene_pos = None
        self._eraser_before_mask = None
        self._eraser_work_mask = None

        if (
            isinstance(key, str)
            and isinstance(before, np.ndarray)
            and isinstance(after, np.ndarray)
            and not np.array_equal(before, after)
        ):
            if self._on_mask_erased is not None:
                self._on_mask_erased(key, before, after)
        event.accept()

    def keyPressEvent(self, event) -> None:
        if self._tool_mode == "polygon" and event.key() == Qt.Key.Key_Escape:
            self._cancel_polygon_draw()
            event.accept()
            return
        if self._tool_mode == "polygon" and event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            points = self._finish_polygon_draw()
            if points is not None and self._on_polygon_prompt is not None:
                self._on_polygon_prompt(points)
            event.accept()
            return
        super().keyPressEvent(event)

    def _create_overlay_labels(
        self,
        anchor: tuple[float, float] | None,
        label: str,
        color: QColor,
        anno_id: str,
        id_font_size: int,
        id_anchor: tuple[float, float] | None = None,
        annotation_key: str | None = None,
    ) -> tuple[Any | None, Any | None]:
        if anchor is None:
            return (None, None)

        x, y = anchor
        label_item: Any | None = None
        id_item: Any | None = None

        if label:
            label_item = _create_label_badge(label, color)
            label_item.setPos(float(x), max(0.0, float(y) - 24.0))
            if isinstance(annotation_key, str) and annotation_key:
                label_item.setData(0, annotation_key)
            self._scene.addItem(label_item)

        if anno_id:
            id_x = float(x)
            id_y = float(y)
            if isinstance(id_anchor, tuple) and len(id_anchor) == 2:
                id_x = float(id_anchor[0])
                id_y = float(id_anchor[1])
            id_font = QFont()
            id_font.setPointSize(max(1, int(id_font_size)))
            id_item = self._scene.addSimpleText(anno_id)
            id_item.setFont(id_font)
            id_item.setBrush(QColor("black"))
            if isinstance(annotation_key, str) and annotation_key:
                id_item.setData(0, annotation_key)
            br = id_item.boundingRect()
            id_item.setPos(id_x - br.width() / 2.0, id_y - br.height() / 2.0)

        return (label_item, id_item)

    def _add_overlay_labels(
        self,
        anchor: tuple[float, float] | None,
        label: str,
        color: QColor,
        anno_id: str,
        id_font_size: int,
    ) -> None:
        label_item, id_item = self._create_overlay_labels(anchor, label, color, anno_id, id_font_size)
        if label_item is not None:
            self._track_overlay_item(label_item)
        if id_item is not None:
            self._track_overlay_item(id_item)

    def set_point_overlays(
        self,
        points: list[tuple[float, float, QColor, str, str]],
        id_font_size: int = 9,
    ) -> None:
        """Draw a small cross marker and optional ID label at each point."""
        if self._pixmap_item is None:
            return

        seen_point_keys: set[str] = set()
        for index, point in enumerate(points):
            if len(point) == 5:
                x, y, color, anno_id, annotation_key = point
            else:
                x, y, color, anno_id = point
                annotation_key = f"point:{index}"

            key = annotation_key if isinstance(annotation_key, str) and annotation_key else f"point:{index}"
            seen_point_keys.add(key)
            state = (
                float(x),
                float(y),
                color.rgba(),
                anno_id,
                int(id_font_size),
            )
            if self._point_overlay_state.get(key) == state:
                continue

            previous_items = self._point_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)

            pen = QPen(color)
            pen.setWidth(2)
            r = 5.0
            h_item = self._scene.addLine(x - r, y, x + r, y, pen)
            v_item = self._scene.addLine(x, y - r, x, y + r, pen)
            created_items: list[Any] = [h_item, v_item]
            self._track_overlay_item(h_item)
            self._track_overlay_item(v_item)

            if anno_id:
                id_font = QFont()
                id_font.setPointSize(max(1, int(id_font_size)))
                id_item = self._scene.addSimpleText(anno_id)
                id_item.setFont(id_font)
                id_item.setBrush(QColor("black"))
                id_item.setPos(x + r + 3.0, y - id_item.boundingRect().height() / 2.0)
                self._track_overlay_item(id_item)
                created_items.append(id_item)

            self._point_overlay_items[key] = created_items
            self._point_overlay_state[key] = state

        stale_point_keys = [key for key in self._point_overlay_items.keys() if key not in seen_point_keys]
        for key in stale_point_keys:
            previous_items = self._point_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)
            self._point_overlay_state.pop(key, None)

    def set_sam_prompt_overlays(
        self,
        prompts: list[tuple[float, float, str]],
    ) -> None:
        if self._pixmap_item is None:
            return

        seen_prompt_keys: set[str] = set()
        for index, prompt in enumerate(prompts):
            if len(prompt) != 3:
                continue
            x, y, label = prompt
            key = f"sam_prompt:{index}"
            seen_prompt_keys.add(key)
            state = (float(x), float(y), str(label))
            if self._sam_prompt_overlay_state.get(key) == state:
                continue

            previous_items = self._sam_prompt_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)

            is_negative = str(label).strip().lower() == "neg"
            fill = QColor(215, 53, 63, 230) if is_negative else QColor(26, 166, 76, 230)
            pen = QPen(QColor(255, 255, 255, 240))
            pen.setWidth(1)
            radius = 3.0
            circle_item = self._scene.addEllipse(x - radius, y - radius, radius * 2.0, radius * 2.0, pen, QBrush(fill))
            self._track_overlay_item(circle_item)

            self._sam_prompt_overlay_items[key] = [circle_item]
            self._sam_prompt_overlay_state[key] = state

        stale_prompt_keys = [key for key in self._sam_prompt_overlay_items.keys() if key not in seen_prompt_keys]
        for key in stale_prompt_keys:
            previous_items = self._sam_prompt_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)
            self._sam_prompt_overlay_state.pop(key, None)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self._manual_zoom:
            self._fit_scene()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._pixmap_item is None:
            super().wheelEvent(event)
            return

        zoom_in_factor = 1.25
        zoom_out_factor = 1 / zoom_in_factor
        if event.angleDelta().y() > 0:
            self.scale(zoom_in_factor, zoom_in_factor)
        else:
            self.scale(zoom_out_factor, zoom_out_factor)
        self._manual_zoom = True
        self._refresh_cursor_for_mode()

    def keyPressEvent(self, event) -> None:
        if self._tool_mode == "sam" and event.key() == Qt.Key.Key_Escape:
            # Cancel an in-progress SAM box drag preview immediately.
            self._box_drag_active = False
            self._box_drag_start = None
            self._box_drag_current = None
            self._clear_box_preview()
            if self._on_sam_reset_requested is not None:
                self._on_sam_reset_requested()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._on_sam_commit_requested is not None:
                self._on_sam_commit_requested()
                event.accept()
                return
        super().keyPressEvent(event)

    def _fit_scene(self) -> None:
        if self._pixmap_item is None:
            return
        self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._refresh_cursor_for_mode()
