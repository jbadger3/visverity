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
    QGraphicsScene,
    QGraphicsView,
    QWidget,
)
from visverity.annotation.shared import AnnotationViewController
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
        self._default_tool_mode = "pan_zoom"
        self._suppress_select_release_once = False
        self._brush_size_px = 24
        self._eraser_size_px = 24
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
        self._scene_items: dict[str, QGraphicsItem] = {}
        self._view_controller: AnnotationViewController | None = None
        self._mask_raster_bridge.raster_ready.connect(self._overlay_renderer.on_mask_raster_ready)

        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.set_tool_mode(self._default_tool_mode)

    def set_view_controller(self, controller: AnnotationViewController) -> None:
        self._view_controller = controller
        controller.set_tool_mode(self._default_tool_mode)

    def _current_tool_mode(self) -> str:
        controller = self._view_controller
        if controller is None:
            return self._default_tool_mode
        return controller.tool_mode

    def _require_view_controller(self) -> AnnotationViewController:
        controller = self._view_controller
        if controller is None:
            raise RuntimeError("Annotation view controller is not configured")
        return controller

    def _reset_runtime_state(self) -> None:
        self._suppress_select_release_once = False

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

        controller = self._view_controller
        point_label = controller.sam_point_label() if controller is not None else "pos"
        is_negative = point_label == "neg"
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
        mode = self._current_tool_mode()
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
        elif mode == "sam" and (
            self._view_controller.sam_input_mode() if self._view_controller is not None else "point"
        ) == "point":
            self.setCursor(self._build_sam_point_cursor())
        elif mode == "sam" and (
            self._view_controller.sam_input_mode() if self._view_controller is not None else "point"
        ) == "box":
            self.setCursor(self._build_sam_box_cursor())
        else:
            self.unsetCursor()

    def set_brush_size(self, size_px: int) -> None:
        self._brush_size_px = max(4, int(size_px))
        if self._current_tool_mode() == "brush":
            self.setCursor(self._build_brush_cursor())

    def set_eraser_size(self, size_px: int) -> None:
        self._eraser_size_px = max(4, int(size_px))
        if self._current_tool_mode() == "eraser":
            self.setCursor(self._build_eraser_cursor())

    def set_sam_input_mode(self, mode: str) -> None:
        controller = self._view_controller
        if controller is not None:
            controller.set_sam_input_mode(mode)
        self._refresh_cursor_for_mode()

    def set_sam_point_label(self, label: str) -> None:
        controller = self._view_controller
        if controller is not None:
            controller.set_sam_point_label(label)
        self._refresh_cursor_for_mode()

    def _scene_mask_shape(self) -> tuple[int, int] | None:
        return self._require_view_controller().scene_mask_shape()

    def _mask_to_canvas(self, mask_array: np.ndarray) -> np.ndarray:
        return self._require_view_controller().mask_to_canvas(mask_array)

    def _mask_with_origin_to_canvas(
        self,
        mask_array: np.ndarray,
        origin: tuple[float, float] | None,
    ) -> np.ndarray:
        return self._require_view_controller().mask_with_origin_to_canvas(mask_array, origin)

    def flush_brush_session(self) -> None:
        controller = self._view_controller
        if controller is not None:
            controller.flush_brush_session()

    def prepare_brush_session(self, annotation_key: str | None) -> None:
        controller = self._view_controller
        if controller is not None:
            controller.prepare_brush_session(annotation_key)

    def is_brush_drag_active(self) -> bool:
        controller = self._view_controller
        if controller is None:
            return False
        return controller.is_brush_drag_active()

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

    def _cleanup_mode_handlers(self) -> None:
        controller = self._view_controller
        if controller is None:
            return
        controller.cleanup_mode_handlers()

    def clear_image(self) -> None:
        _debug_trace("clear_image start")
        self._cleanup_mode_handlers()
        self._replace_scene()
        self._pixmap_item = None
        self._overlay_renderer.reset_state()
        self._reset_runtime_state()
        self._polygon_preview_item = None
        self._manual_zoom = False
        self.resetTransform()
        _debug_trace("clear_image end")

    def set_image(self, pixmap: QPixmap) -> None:
        _debug_trace(
            f"set_image start width={pixmap.width()} height={pixmap.height()}"
        )
        self._cleanup_mode_handlers()
        self._replace_scene()
        self._pixmap_item = self._scene.addPixmap(pixmap)
        self._overlay_renderer.reset_state()
        self._reset_runtime_state()
        self._polygon_preview_item = None
        self._scene.setSceneRect(0, 0, pixmap.width(), pixmap.height())
        self._manual_zoom = False
        self.resetTransform()
        self._fit_scene()
        _debug_trace("set_image end")

    def clear_overlays(self) -> None:
        _debug_trace("clear_overlays start")
        self._cleanup_mode_handlers()
        self._overlay_renderer.clear_overlays()
        self._reset_runtime_state()
        self._clear_polygon_preview()
        _debug_trace("clear_overlays end")

    def __del__(self) -> None:
        try:
            self._mask_raster_executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    def set_scene_item(self, key: str, item: QGraphicsItem) -> QGraphicsItem:
        existing = self._scene_items.get(key)
        if existing is not None and existing is not item:
            self._remove_scene_item(existing)

        owner_scene = item.scene() if hasattr(item, "scene") else None
        if owner_scene is not None and owner_scene is not self._scene:
            owner_scene.removeItem(item)
        if item.scene() is not self._scene:
            self._scene.addItem(item)

        self._scene_items[key] = item
        return item

    def update_scene_item(self, key: str, updater: Callable[[QGraphicsItem], None]) -> QGraphicsItem | None:
        item = self._scene_items.get(key)
        if item is None:
            return None
        updater(item)
        item.update()
        return item

    def delete_scene_item(self, key: str) -> bool:
        item = self._scene_items.pop(key, None)
        if item is None:
            return False
        self._remove_scene_item(item)
        return True

    def _remove_scene_item(self, item: Any) -> None:
        keys_to_remove = [key for key, mapped_item in self._scene_items.items() if mapped_item is item]
        for key in keys_to_remove:
            self._scene_items.pop(key, None)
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
        self._scene_items = {}
        self.setScene(new_scene)
        self._overlay_renderer.rebind_scene(new_scene)
        if old_scene is not None and old_scene is not new_scene:
            old_scene.deleteLater()

    def set_tool_mode(self, mode: str) -> None:
        self._default_tool_mode = mode
        controller = self._view_controller
        if controller is not None:
            controller.set_tool_mode(mode)
        if mode != "select":
            self._suppress_select_release_once = False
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

    def _update_polygon_preview(self, draw_points: list[QPointF], hover_point: QPointF | None) -> None:
        if not draw_points:
            self._clear_polygon_preview()
            return

        path = QPainterPath()
        path.moveTo(draw_points[0])
        for point in draw_points[1:]:
            path.lineTo(point)

        if isinstance(hover_point, QPointF):
            path.lineTo(hover_point)

        if len(draw_points) >= 2:
            path.lineTo(draw_points[0])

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

    def set_bbox_overlays(
        self,
        overlays: list[tuple[tuple[float, float, float, float], str, QColor, str, bool, str]],
        id_font_size: int = 9,
    ) -> None:
        if self._pixmap_item is None:
            return
        self._overlay_renderer.set_bbox_overlays(
            overlays,
            is_select_mode=self._current_tool_mode() == "select",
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
            is_select_mode=self._current_tool_mode() == "select",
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

    def mousePressEvent(self, event) -> None:
        if self._require_view_controller().dispatch_mouse_press(event):
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._require_view_controller().dispatch_mouse_move(event):
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._require_view_controller().dispatch_mouse_release(event):
            return
        if self._current_tool_mode() == "select" and event.button() == Qt.MouseButton.LeftButton:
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
        if self._require_view_controller().dispatch_wheel(event):
            return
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
        if self._require_view_controller().dispatch_key_press(event):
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
