from __future__ import annotations

import sys
from typing import Any, Callable
from visverity.app_support import performance_trace as perf

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, QSize, Qt, Slot
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QIcon,
    QPainter,
    QPaintEvent,
    QPainterPath,
    QPen,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QVBoxLayout,
    QWidget,
)
import logging
import visverity.resources.resources_rc  # noqa: F401
from visverity.ui.main_window.annotation_view.annotation_overlay_renderer import (
    AnnotationOverlayRenderer,
    MaskRasterBridge,
)
from visverity.services.runtime_jobs import RuntimeJobsService
from visverity.ui.main_window.annotation_view.label_primitives import (
    BBoxQGraphicItem,
    MaskQGraphicItem,
    PolygonQGraphicItem,
)

_logger = logging.getLogger(__name__)


class AnnotationView(QGraphicsView):
    """Graphics view with fit-to-window behavior and wheel zoom."""

    def __init__(
        self,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._pixmap_item = None
        self._manual_zoom = False
        self._presented_tool_mode = "pan_zoom"
        self._current_sam_input_mode = "point"
        self._current_sam_point_label = "pos"
        self._suppress_select_release_once = False
        self._brush_size_px = 24
        self._eraser_size_px = 24
        self._polygon_preview_item: QGraphicsPathItem | None = None
        self._mask_raster_bridge = MaskRasterBridge(self)
        self._mask_runtime_jobs = RuntimeJobsService()
        self.overlay_renderer = AnnotationOverlayRenderer(
            self._scene,
            self._mask_raster_bridge,
            runtime_jobs=self._mask_runtime_jobs,
        )
        self._scene_items: dict[str, QGraphicsItem] = {}
        self._on_mouse_press_event: Callable[[Any], bool] | None = None
        self._on_mouse_move_event: Callable[[Any], bool] | None = None
        self._on_mouse_release_event: Callable[[Any], bool] | None = None
        self._on_wheel_event: Callable[[Any], bool] | None = None
        self._on_key_press_event: Callable[[Any], bool] | None = None
        self._mask_raster_bridge.raster_ready.connect(
            self._on_mask_raster_ready,
            Qt.ConnectionType.QueuedConnection,
        )

        self.setScene(self._scene)
        self._unavailable_panel = QWidget(self.viewport())
        self._unavailable_panel.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        panel_layout = QVBoxLayout(self._unavailable_panel)
        panel_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        icon = QLabel(self._unavailable_panel)
        icon.setObjectName("unavailableImageIcon")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pixmap = QIcon(":/icons/image-broken.svg").pixmap(
            QSize(175, 175), self.devicePixelRatioF()
        )
        if pixmap.isNull():
            raise RuntimeError(
                "The unavailable-image icon resource could not be loaded."
            )
        painter = QPainter(pixmap)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(pixmap.rect(), QColor("#888888"))
        painter.end()
        icon.setPixmap(pixmap)
        panel_layout.addWidget(icon)
        self._unavailable_message = QLabel(self._unavailable_panel)
        self._unavailable_message.setObjectName("unavailableImageMessage")
        self._unavailable_message.setTextFormat(Qt.TextFormat.PlainText)
        self._unavailable_message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._unavailable_message.setWordWrap(True)
        panel_layout.addWidget(self._unavailable_message)
        self._unavailable_panel.hide()
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self._apply_presented_tool_mode(self._presented_tool_mode)

    def set_input_event_handlers(
        self,
        *,
        on_mouse_press: Callable[[Any], bool] | None = None,
        on_mouse_move: Callable[[Any], bool] | None = None,
        on_mouse_release: Callable[[Any], bool] | None = None,
        on_wheel: Callable[[Any], bool] | None = None,
        on_key_press: Callable[[Any], bool] | None = None,
    ) -> None:
        self._on_mouse_press_event = on_mouse_press
        self._on_mouse_move_event = on_mouse_move
        self._on_mouse_release_event = on_mouse_release
        self._on_wheel_event = on_wheel
        self._on_key_press_event = on_key_press

    def set_presented_tool_mode(self, mode: str) -> None:
        self._apply_presented_tool_mode(mode)

    def _current_tool_mode(self) -> str:
        return self._presented_tool_mode

    def paintEvent(self, event: QPaintEvent) -> None:
        with perf.span(
            "render.paint",
            viewport_width=self.viewport().width(),
            viewport_height=self.viewport().height(),
        ):
            super().paintEvent(event)

    def _reset_runtime_state(self) -> None:
        self._suppress_select_release_once = False

    @Slot(str, int)
    def _on_mask_raster_ready(self, annotation_key: str, generation: int) -> None:
        # Raster jobs complete on worker threads; scene updates must be marshaled to UI thread.
        self.overlay_renderer.on_mask_raster_ready(annotation_key, generation)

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
        painter.setBrush(
            QBrush(QColor(255, 255, 255, max(0, min(255, int(fill_alpha)))))
        )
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
        return self._build_circle_cursor(
            self._cursor_diameter_screen_px(image_diameter), 180
        )

    def _build_eraser_cursor(self) -> QCursor:
        image_diameter = self._tool_diameter_px(self._eraser_size_px)
        return self._build_circle_cursor(
            self._cursor_diameter_screen_px(image_diameter), 0
        )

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

        is_negative = self._current_sam_point_label == "neg"
        fill_color = (
            QColor(215, 53, 63, 220) if is_negative else QColor(26, 166, 76, 220)
        )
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
        painter.drawLine(QLineF(center - arm, center, center + arm, center))
        painter.drawLine(QLineF(center, center - arm, center, center + arm))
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
        elif mode == "sam" and self._current_sam_input_mode == "point":
            self.setCursor(self._build_sam_point_cursor())
        elif mode == "sam" and self._current_sam_input_mode == "box":
            self.setCursor(self._build_sam_box_cursor())
        else:
            self.unsetCursor()

    def apply_brush_size(self, size_px: int) -> None:
        self._brush_size_px = max(4, int(size_px))
        if self._current_tool_mode() == "brush":
            self.setCursor(self._build_brush_cursor())

    def apply_eraser_size(self, size_px: int) -> None:
        self._eraser_size_px = max(4, int(size_px))
        if self._current_tool_mode() == "eraser":
            self.setCursor(self._build_eraser_cursor())

    def apply_sam_input_mode(self, mode: str) -> None:
        self._current_sam_input_mode = "box" if mode == "box" else "point"
        self._refresh_cursor_for_mode()

    def apply_sam_point_label(self, label: str) -> None:
        self._current_sam_point_label = "neg" if label == "neg" else "pos"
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

        ox = (
            int(round(float(origin[0])))
            if isinstance(origin, tuple) and len(origin) == 2
            else 0
        )
        oy = (
            int(round(float(origin[1])))
            if isinstance(origin, tuple) and len(origin) == 2
            else 0
        )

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

    def clear_image(self) -> None:
        _logger.debug("clear_image start")
        self._replace_scene()
        self._pixmap_item = None
        self.overlay_renderer.reset_state()
        self._reset_runtime_state()
        self._polygon_preview_item = None
        self._manual_zoom = False
        self.resetTransform()
        self._unavailable_panel.hide()
        _logger.debug("clear_image end")

    def show_unavailable_image(self, message: str) -> None:
        self.clear_image()
        self._unavailable_message.setText(message)
        self._unavailable_panel.setGeometry(self.viewport().rect())
        self._unavailable_panel.show()

    def set_image(self, pixmap: QPixmap) -> None:
        _logger.debug(
            f"set_image start width={pixmap.width()} height={pixmap.height()}"
        )
        self._replace_scene()
        self._unavailable_panel.hide()
        self._pixmap_item = self._scene.addPixmap(pixmap)
        self.overlay_renderer.reset_state()
        self._reset_runtime_state()
        self._polygon_preview_item = None
        self._scene.setSceneRect(0, 0, pixmap.width(), pixmap.height())
        self._manual_zoom = False
        self.resetTransform()
        self._fit_scene()
        _logger.debug("set_image end")

    def clear_overlays(self) -> None:
        _logger.debug("clear_overlays start")
        self.overlay_renderer.clear_overlays()
        self._reset_runtime_state()
        self._clear_polygon_preview()
        _logger.debug("clear_overlays end")

    def __del__(self) -> None:
        try:
            self.overlay_renderer.reset_state()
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

    def update_scene_item(
        self, key: str, updater: Callable[[QGraphicsItem], None]
    ) -> QGraphicsItem | None:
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
        keys_to_remove = [
            key for key, mapped_item in self._scene_items.items() if mapped_item is item
        ]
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
        self.overlay_renderer.rebind_scene(new_scene)
        if old_scene is not None and old_scene is not new_scene:
            old_scene.deleteLater()

    def _apply_presented_tool_mode(self, mode: str) -> None:
        self._presented_tool_mode = mode
        if mode != "select":
            self._suppress_select_release_once = False
        self._refresh_cursor_for_mode()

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

    def annotation_key_for_item(self, item: Any) -> str | None:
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
        clamped_x = min(
            max(float(scene_pos.x()), float(scene_rect.left())),
            float(scene_rect.right()),
        )
        clamped_y = min(
            max(float(scene_pos.y()), float(scene_rect.top())),
            float(scene_rect.bottom()),
        )
        return QPointF(clamped_x, clamped_y)

    def _scene_rect_contains(self, scene_pos: QPointF) -> bool:
        return bool(self._scene.sceneRect().contains(scene_pos))

    def _update_polygon_preview(
        self, draw_points: list[QPointF], hover_point: QPointF | None
    ) -> None:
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

    def _render_mask_overlay(
        self,
        annotation_key: str,
        mask_array: np.ndarray,
        origin: tuple[float, float] | None = None,
        *,
        suppress_async_overwrite: bool = False,
    ) -> None:
        self.overlay_renderer.render_mask_overlay(
            annotation_key,
            mask_array,
            origin,
            suppress_async_overwrite=suppress_async_overwrite,
        )

    def mousePressEvent(self, event) -> None:
        handler = self._on_mouse_press_event
        if handler is not None and handler(event):
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        handler = self._on_mouse_move_event
        if handler is not None and handler(event):
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        handler = self._on_mouse_release_event
        if handler is not None and handler(event):
            return
        if (
            self._current_tool_mode() == "select"
            and event.button() == Qt.MouseButton.LeftButton
        ):
            _logger.debug("mouseReleaseEvent(select) forwarding to super")
        super().mouseReleaseEvent(event)

    def set_sam_prompt_overlays(
        self,
        prompts: list[tuple[float, float, str]],
    ) -> None:
        if self._pixmap_item is None:
            return
        self.overlay_renderer.set_sam_prompt_overlays(prompts)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._unavailable_panel.setGeometry(self.viewport().rect())
        if not self._manual_zoom:
            self._fit_scene()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if _logger.isEnabledFor(logging.DEBUG):
            pixel_delta = event.pixelDelta()
            angle_delta = event.angleDelta()
            _logger.debug(
                "Annotation wheel input",
                extra={
                    "fields": {
                        "pixel_x": pixel_delta.x(),
                        "pixel_y": pixel_delta.y(),
                        "angle_x": angle_delta.x(),
                        "angle_y": angle_delta.y(),
                        "inverted": event.inverted(),
                        "phase": event.phase().name,
                        "device_type": event.device().type().name,
                        "has_image": self._pixmap_item is not None,
                        "view_scale": self.transform().m11(),
                    }
                },
            )
        handler = self._on_wheel_event
        if handler is not None and handler(event):
            return
        if self._pixmap_item is None:
            super().wheelEvent(event)
            return

        delta = event.angleDelta().y()
        if delta == 0:
            event.accept()
            return
        if sys.platform == "darwin" and event.inverted():
            delta = -delta
        zoom_factor = 1.25 ** (delta / 120)
        self.scale(zoom_factor, zoom_factor)
        self._manual_zoom = True
        self._refresh_cursor_for_mode()
        event.accept()

    def keyPressEvent(self, event) -> None:
        handler = self._on_key_press_event
        if handler is not None and handler(event):
            return
        super().keyPressEvent(event)

    def _fit_scene(self) -> None:
        if self._pixmap_item is None:
            return
        self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._refresh_cursor_for_mode()
