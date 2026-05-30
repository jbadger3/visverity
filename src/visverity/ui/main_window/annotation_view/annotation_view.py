from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QWidget,
)
from visverity.annotation.bbox import BBoxModeHandler
from visverity.annotation.brush import BrushModeHandler
from visverity.annotation.eraser import EraserModeHandler
from visverity.annotation.polygon import PolygonModeHandler
from visverity.annotation.sam import SamModeHandler
from visverity.annotation.shared import AnnotationInteractionContext
from visverity.annotation.shared import AnnotationInteractionCoordinator
from visverity.annotation.shared import PanZoomModeHandler
from visverity.annotation.shared import SelectModeHandler
from visverity.app_support.debug_trace import is_enabled as is_debug_trace_enabled
from visverity.ui.main_window.annotation_view.annotation_overlay_renderer import (
    AnnotationOverlayRenderer,
    MaskRasterBridge,
)
from visverity.ui.main_window.annotation_view.label_primitives import (
    BBoxQGraphicItem,
    MaskQGraphicItem,
    PolygonQGraphicItem,
)


_DEBUG_TRACE_COUNTER = 0


def _debug_trace(message: str) -> None:
    if not is_debug_trace_enabled():
        return
    global _DEBUG_TRACE_COUNTER
    _DEBUG_TRACE_COUNTER += 1
    print(f"[TRACE view {_DEBUG_TRACE_COUNTER:05d}] {message}", flush=True)


class AnnotationView(QGraphicsView):
    """Graphics view with fit-to-window behavior and wheel zoom."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._pixmap_item = None
        self._manual_zoom = False
        self._interaction = AnnotationInteractionContext()
        self._tool_mode = self._interaction.mode
        self._brush_size_px = 24
        self._eraser_size_px = 24
        self._sam_input_mode = "point"
        self._sam_point_label = "pos"
        self._box_preview_item: QGraphicsRectItem | None = None
        self._polygon_preview_item: QGraphicsPathItem | None = None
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
        self._mask_raster_executor = ThreadPoolExecutor(max_workers=2)
        self._mask_raster_bridge = MaskRasterBridge(self)
        self._overlay_renderer = AnnotationOverlayRenderer(
            self._scene,
            self._mask_raster_executor,
            self._mask_raster_bridge,
        )
        self._interaction_coordinator = AnnotationInteractionCoordinator(self)
        self._mask_raster_bridge.raster_ready.connect(self._overlay_renderer.on_mask_raster_ready)
        self._mode_handlers = {
            "pan_zoom": PanZoomModeHandler(),
            "select": SelectModeHandler(debug_trace=_debug_trace),
            "bbox": BBoxModeHandler(),
            "polygon": PolygonModeHandler(),
            "sam": SamModeHandler(),
            "brush": BrushModeHandler(),
            "eraser": EraserModeHandler(),
        }

        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.set_tool_mode(self._tool_mode)

    @property
    def _box_drag_active(self) -> bool:
        return bool(self._interaction.box_drag_active)

    @_box_drag_active.setter
    def _box_drag_active(self, value: bool) -> None:
        self._interaction.box_drag_active = bool(value)

    @property
    def _box_drag_start(self):
        return self._interaction.box_drag_start

    @_box_drag_start.setter
    def _box_drag_start(self, value) -> None:
        self._interaction.box_drag_start = value

    @property
    def _box_drag_current(self):
        return self._interaction.box_drag_current

    @_box_drag_current.setter
    def _box_drag_current(self, value) -> None:
        self._interaction.box_drag_current = value

    @property
    def _polygon_draw_points(self) -> list[QPointF]:
        return self._interaction.polygon_draw_points

    @_polygon_draw_points.setter
    def _polygon_draw_points(self, value: list[QPointF]) -> None:
        self._interaction.polygon_draw_points = list(value)

    @property
    def _polygon_hover_point(self):
        return self._interaction.polygon_hover_point

    @_polygon_hover_point.setter
    def _polygon_hover_point(self, value) -> None:
        self._interaction.polygon_hover_point = value

    @property
    def _brush_drag_active(self) -> bool:
        return bool(self._interaction.brush_drag_active)

    @_brush_drag_active.setter
    def _brush_drag_active(self, value: bool) -> None:
        self._interaction.brush_drag_active = bool(value)

    @property
    def _brush_session_key(self) -> str | None:
        return self._interaction.brush_session_key

    @_brush_session_key.setter
    def _brush_session_key(self, value: str | None) -> None:
        self._interaction.brush_session_key = value

    @property
    def _brush_session_before_mask(self) -> np.ndarray | None:
        return self._interaction.brush_session_before_mask

    @_brush_session_before_mask.setter
    def _brush_session_before_mask(self, value: np.ndarray | None) -> None:
        self._interaction.brush_session_before_mask = value

    @property
    def _brush_session_mask(self) -> np.ndarray | None:
        return self._interaction.brush_session_mask

    @_brush_session_mask.setter
    def _brush_session_mask(self, value: np.ndarray | None) -> None:
        self._interaction.brush_session_mask = value

    @property
    def _brush_session_dirty(self) -> bool:
        return bool(self._interaction.brush_session_dirty)

    @_brush_session_dirty.setter
    def _brush_session_dirty(self, value: bool) -> None:
        self._interaction.brush_session_dirty = bool(value)

    @property
    def _eraser_drag_active(self) -> bool:
        return bool(self._interaction.eraser_drag_active)

    @_eraser_drag_active.setter
    def _eraser_drag_active(self, value: bool) -> None:
        self._interaction.eraser_drag_active = bool(value)

    @property
    def _eraser_drag_key(self) -> str | None:
        return self._interaction.eraser_drag_key

    @_eraser_drag_key.setter
    def _eraser_drag_key(self, value: str | None) -> None:
        self._interaction.eraser_drag_key = value

    @property
    def _eraser_last_scene_pos(self):
        return self._interaction.eraser_last_scene_pos

    @_eraser_last_scene_pos.setter
    def _eraser_last_scene_pos(self, value) -> None:
        self._interaction.eraser_last_scene_pos = value

    @property
    def _eraser_before_mask(self) -> np.ndarray | None:
        return self._interaction.eraser_before_mask

    @_eraser_before_mask.setter
    def _eraser_before_mask(self, value: np.ndarray | None) -> None:
        self._interaction.eraser_before_mask = value

    @property
    def _eraser_work_mask(self) -> np.ndarray | None:
        return self._interaction.eraser_work_mask

    @_eraser_work_mask.setter
    def _eraser_work_mask(self, value: np.ndarray | None) -> None:
        self._interaction.eraser_work_mask = value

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
        return self._interaction_coordinator.scene_mask_shape()

    def _mask_to_canvas(self, mask_array: np.ndarray) -> np.ndarray:
        return self._interaction_coordinator.mask_to_canvas(mask_array)

    def _mask_with_origin_to_canvas(
        self,
        mask_array: np.ndarray,
        origin: tuple[float, float] | None,
    ) -> np.ndarray:
        return self._interaction_coordinator.mask_with_origin_to_canvas(mask_array, origin)

    def _ensure_brush_session(self, annotation_key: str | None) -> bool:
        return self._interaction_coordinator.ensure_brush_session(annotation_key)

    def flush_brush_session(self) -> None:
        self._interaction_coordinator.flush_brush_session()

    def prepare_brush_session(self, annotation_key: str | None) -> None:
        self._interaction_coordinator.prepare_brush_session(annotation_key)

    def is_brush_drag_active(self) -> bool:
        return self._interaction_coordinator.is_brush_drag_active()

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

    def clear_image(self) -> None:
        _debug_trace("clear_image start")
        self._replace_scene()
        self._pixmap_item = None
        self._overlay_renderer.reset_state()
        self._interaction.reset_runtime_state()
        self._box_preview_item = None
        self._polygon_preview_item = None
        self._manual_zoom = False
        self.resetTransform()
        _debug_trace("clear_image end")

    def set_image(self, pixmap: QPixmap) -> None:
        _debug_trace(
            f"set_image start width={pixmap.width()} height={pixmap.height()}"
        )
        self._replace_scene()
        self._pixmap_item = self._scene.addPixmap(pixmap)
        self._overlay_renderer.reset_state()
        self._interaction.reset_runtime_state()
        self._box_preview_item = None
        self._polygon_preview_item = None
        self._scene.setSceneRect(0, 0, pixmap.width(), pixmap.height())
        self._manual_zoom = False
        self.resetTransform()
        self._fit_scene()
        _debug_trace("set_image end")

    def clear_overlays(self) -> None:
        _debug_trace("clear_overlays start")
        self._overlay_renderer.clear_overlays()
        self._interaction.reset_runtime_state()
        self._clear_box_preview()
        self._clear_polygon_preview()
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
        self._overlay_renderer.rebind_scene(new_scene)
        if old_scene is not None and old_scene is not new_scene:
            old_scene.deleteLater()

    def set_tool_mode(self, mode: str) -> None:
        self._interaction.mode = mode
        self._tool_mode = mode
        if mode != "select":
            self._interaction.suppress_select_release_once = False
        self._refresh_cursor_for_mode()

    def _mode_handler(self):
        return self._mode_handlers.get(self._tool_mode)

    def _dispatch_mode_mouse_press(self, event) -> bool:
        handler = self._mode_handler()
        callback = getattr(handler, "on_mouse_press", None)
        if callback is None:
            return False
        return bool(callback(self, event))

    def _dispatch_mode_mouse_move(self, event) -> bool:
        handler = self._mode_handler()
        callback = getattr(handler, "on_mouse_move", None)
        if callback is None:
            return False
        return bool(callback(self, event))

    def _dispatch_mode_mouse_release(self, event) -> bool:
        handler = self._mode_handler()
        callback = getattr(handler, "on_mouse_release", None)
        if callback is None:
            return False
        return bool(callback(self, event))

    def _dispatch_mode_key_press(self, event) -> bool:
        handler = self._mode_handler()
        callback = getattr(handler, "on_key_press", None)
        if callback is None:
            return False
        return bool(callback(self, event))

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
                    BBoxQGraphicItem,
                    PolygonQGraphicItem,
                    MaskQGraphicItem,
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
                    BBoxQGraphicItem,
                    PolygonQGraphicItem,
                    MaskQGraphicItem,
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

    def _scene_rect_contains(self, scene_pos: QPointF) -> bool:
        return bool(self._scene.sceneRect().contains(scene_pos))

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
        self._overlay_renderer.set_bbox_overlays(
            overlays,
            is_select_mode=self._tool_mode == "select",
            on_bbox_selected=self._on_bbox_selected,
            on_bbox_changed=self._on_bbox_changed,
            id_font_size=id_font_size,
        )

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
        self._overlay_renderer.set_segmentation_overlays(
            polygon_overlays,
            mask_overlays,
            is_select_mode=self._tool_mode == "select",
            on_bbox_selected=self._on_bbox_selected,
            on_polygon_changed=self._on_polygon_changed,
            id_font_size=id_font_size,
        )

    def _render_mask_overlay(
        self,
        annotation_key: str,
        mask_array: np.ndarray,
        origin: tuple[float, float] | None = None,
        *,
        suppress_async_overwrite: bool = False,
    ) -> None:
        self._overlay_renderer.render_mask_overlay(
            annotation_key,
            mask_array,
            origin,
            suppress_async_overwrite=suppress_async_overwrite,
        )

    def _erase_mask_at(self, annotation_key: str, scene_pos: QPointF, *, render: bool = True) -> bool:
        return self._interaction_coordinator.erase_mask_at(annotation_key, scene_pos, render=render)

    def _erase_mask_stroke(self, annotation_key: str, start_pos: QPointF, end_pos: QPointF) -> bool:
        return self._interaction_coordinator.erase_mask_stroke(annotation_key, start_pos, end_pos)

    def _paint_mask_at(self, annotation_key: str | None, scene_pos: QPointF) -> bool:
        return self._interaction_coordinator.paint_mask_at(annotation_key, scene_pos)

    def _render_brush_session_preview(self) -> None:
        self._interaction_coordinator.render_brush_session_preview()

    def _materialize_brush_annotation_if_needed(self) -> None:
        self._interaction_coordinator.materialize_brush_annotation_if_needed()

    def mousePressEvent(self, event) -> None:
        if self._dispatch_mode_mouse_press(event):
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dispatch_mode_mouse_move(event):
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._dispatch_mode_mouse_release(event):
            return
        if self._tool_mode == "select" and event.button() == Qt.MouseButton.LeftButton:
            _debug_trace("mouseReleaseEvent(select) forwarding to super")
        super().mouseReleaseEvent(event)

    def set_point_overlays(
        self,
        points: list[tuple[float, float, QColor, str, str]],
        id_font_size: int = 9,
    ) -> None:
        if self._pixmap_item is None:
            return
        self._overlay_renderer.set_point_overlays(points, id_font_size=id_font_size)

    def set_sam_prompt_overlays(
        self,
        prompts: list[tuple[float, float, str]],
    ) -> None:
        if self._pixmap_item is None:
            return
        self._overlay_renderer.set_sam_prompt_overlays(prompts)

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
        if self._dispatch_mode_key_press(event):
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
