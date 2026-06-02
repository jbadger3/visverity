from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QObject, Signal
from visverity.annotation.shared.tool_mode_handler import ToolModeHandler
from visverity.annotation.tool_handlers import BBoxModeHandler
from visverity.annotation.tool_handlers import BrushModeHandler
from visverity.annotation.tool_handlers import EraserModeHandler
from visverity.annotation.tool_handlers import PanZoomModeHandler
from visverity.annotation.tool_handlers import PolygonModeHandler
from visverity.annotation.tool_handlers import SamModeHandler
from visverity.annotation.tool_handlers import SelectModeHandler
from visverity.app_support.debug_trace import is_enabled as is_debug_trace_enabled

if TYPE_CHECKING:
    from visverity.ui.main_window.annotation_view.annotation_view import AnnotationView


_DEBUG_TRACE_COUNTER = 0


def _debug_trace(message: str) -> None:
    if not is_debug_trace_enabled():
        return
    global _DEBUG_TRACE_COUNTER
    _DEBUG_TRACE_COUNTER += 1
    print(f"[TRACE coord {_DEBUG_TRACE_COUNTER:05d}] {message}", flush=True)


class AnnotationViewController(QObject):
    """Owns view-level interaction routing and tool mode handler orchestration."""

    tool_mode_changed = Signal(str)
    request_add_bbox = Signal(float, float, float, float)
    request_add_polygon = Signal(object)
    request_overlay_selected = Signal(object, object)
    request_update_bbox_geometry = Signal(str, object, object)
    request_update_polygon_geometry = Signal(str, object, object)
    request_add_sam_point = Signal(float, float, str)
    request_add_sam_box = Signal(float, float, float, float)
    request_reset_sam_preview = Signal()

    def __init__(self, annotation_view: AnnotationView) -> None:
        super().__init__(annotation_view)
        self._annotation_view = annotation_view
        self._tool_mode = "pan_zoom"
        self._polygon_draw_start_guard: Callable[[], bool] | None = None
        self._can_edit_mask_handler: Callable[[], bool] | None = None
        self._request_apply_mask_brush_handler: Callable[
            [str | None, np.ndarray | None, np.ndarray],
            str | None,
        ] | None = None
        self._request_apply_mask_erase_handler: Callable[[str, np.ndarray, np.ndarray], None] | None = None
        self._request_commit_sam_handler: Callable[[], None] | None = None
        self._mode_handlers: dict[str, ToolModeHandler] = {
            "pan_zoom": PanZoomModeHandler(),
            "select": SelectModeHandler(debug_trace=_debug_trace),
            "bbox": BBoxModeHandler(self),
            "polygon": PolygonModeHandler(self),
            "sam": SamModeHandler(self),
            "brush": BrushModeHandler(self),
            "eraser": EraserModeHandler(self),
        }

    def set_mask_edit_handlers(
        self,
        *,
        can_edit_mask: Callable[[], bool] | None = None,
        on_request_apply_mask_brush: Callable[[str | None, np.ndarray | None, np.ndarray], str | None] | None = None,
        on_request_apply_mask_erase: Callable[[str, np.ndarray, np.ndarray], None] | None = None,
        on_request_commit_sam: Callable[[], None] | None = None,
    ) -> None:
        self._can_edit_mask_handler = can_edit_mask
        self._request_apply_mask_brush_handler = on_request_apply_mask_brush
        self._request_apply_mask_erase_handler = on_request_apply_mask_erase
        self._request_commit_sam_handler = on_request_commit_sam

    def can_edit_mask(self) -> bool:
        handler = self._can_edit_mask_handler
        if handler is None:
            return False
        return bool(handler())

    def request_apply_mask_brush(
        self,
        annotation_key: str | None,
        before_mask: np.ndarray | None,
        after_mask: np.ndarray,
    ) -> str | None:
        handler = self._request_apply_mask_brush_handler
        if handler is None:
            return None
        return handler(annotation_key, before_mask, after_mask)

    def request_apply_mask_erase(
        self,
        annotation_key: str,
        before_mask: np.ndarray,
        after_mask: np.ndarray,
    ) -> None:
        handler = self._request_apply_mask_erase_handler
        if handler is None:
            return
        handler(annotation_key, before_mask, after_mask)

    def request_commit_sam_preview(self) -> None:
        handler = self._request_commit_sam_handler
        if handler is None:
            return
        handler()

    def set_polygon_draw_start_guard(self, guard: Callable[[], bool] | None) -> None:
        self._polygon_draw_start_guard = guard

    def can_start_polygon_draw(self) -> bool:
        guard = self._polygon_draw_start_guard
        if guard is None:
            return False
        return bool(guard())

    def request_add_bbox_annotation(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
    ) -> None:
        self.request_add_bbox.emit(float(x0), float(y0), float(x1), float(y1))

    def request_add_polygon_annotation(
        self,
        points: list[tuple[float, float]],
    ) -> None:
        self.request_add_polygon.emit(list(points))

    def request_overlay_selection(
        self,
        annotation_key: str | None,
        modifiers: object,
    ) -> None:
        self.request_overlay_selected.emit(annotation_key, modifiers)

    def request_bbox_geometry_update(
        self,
        annotation_key: str,
        old_bbox: tuple[float, float, float, float],
        new_bbox: tuple[float, float, float, float],
    ) -> None:
        self.request_update_bbox_geometry.emit(annotation_key, old_bbox, new_bbox)

    def request_polygon_geometry_update(
        self,
        annotation_key: str,
        old_polygons: list[list[tuple[float, float]]],
        new_polygons: list[list[tuple[float, float]]],
    ) -> None:
        self.request_update_polygon_geometry.emit(annotation_key, old_polygons, new_polygons)

    def request_add_sam_point_prompt(
        self,
        x: float,
        y: float,
        label: str,
    ) -> None:
        self.request_add_sam_point.emit(float(x), float(y), str(label))

    def request_add_sam_box_prompt(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
    ) -> None:
        self.request_add_sam_box.emit(float(x0), float(y0), float(x1), float(y1))

    def request_reset_sam_preview_state(self) -> None:
        self.request_reset_sam_preview.emit()

    @property
    def tool_mode(self) -> str:
        return self._tool_mode

    def set_tool_mode(self, mode: str) -> None:
        previous_mode = self._tool_mode
        if mode in self._mode_handlers:
            self._tool_mode = mode
        else:
            self._tool_mode = "pan_zoom"

        if self._tool_mode != previous_mode:
            self.tool_mode_changed.emit(self._tool_mode)

    def _mode_handler(self) -> ToolModeHandler:
        return self._mode_handlers.get(self._tool_mode, self._mode_handlers["pan_zoom"])

    def dispatch_mouse_press(self, event) -> bool:
        handler = self._mode_handler()
        return bool(handler.on_mouse_press(self._annotation_view, event))

    def dispatch_mouse_move(self, event) -> bool:
        handler = self._mode_handler()
        return bool(handler.on_mouse_move(self._annotation_view, event))

    def dispatch_mouse_release(self, event) -> bool:
        handler = self._mode_handler()
        return bool(handler.on_mouse_release(self._annotation_view, event))

    def dispatch_key_press(self, event) -> bool:
        handler = self._mode_handler()
        return bool(handler.on_key_press(self._annotation_view, event))

    def dispatch_wheel(self, event) -> bool:
        del event
        return False

    def cleanup_mode_handlers(self) -> None:
        for handler in self._mode_handlers.values():
            try:
                handler.cleanup(self._annotation_view)
            except Exception:
                continue

    def set_sam_input_mode(self, mode: str) -> None:
        handler = self._mode_handlers.get("sam")
        if isinstance(handler, SamModeHandler):
            handler.set_input_mode(mode)

    def set_sam_point_label(self, label: str) -> None:
        handler = self._mode_handlers.get("sam")
        if isinstance(handler, SamModeHandler):
            handler.set_point_label(label)

    def sam_input_mode(self) -> str:
        handler = self._mode_handlers.get("sam")
        if isinstance(handler, SamModeHandler):
            return handler.input_mode
        return "point"

    def sam_point_label(self) -> str:
        handler = self._mode_handlers.get("sam")
        if isinstance(handler, SamModeHandler):
            return handler.point_label
        return "pos"

    def flush_brush_session(self) -> None:
        handler = self._mode_handlers.get("brush")
        if isinstance(handler, BrushModeHandler):
            handler.flush_session(self._annotation_view)

    def prepare_brush_session(self, annotation_key: str | None) -> None:
        handler = self._mode_handlers.get("brush")
        if isinstance(handler, BrushModeHandler):
            handler.prepare_session(self._annotation_view, annotation_key)

    def is_brush_drag_active(self) -> bool:
        handler = self._mode_handlers.get("brush")
        if isinstance(handler, BrushModeHandler):
            return handler.is_drag_active()
        return False

    def scene_mask_shape(self) -> tuple[int, int] | None:
        if self._annotation_view._pixmap_item is None:
            return None
        rect = self._annotation_view._scene.sceneRect()
        height = max(0, int(round(float(rect.height()))))
        width = max(0, int(round(float(rect.width()))))
        if height <= 0 or width <= 0:
            return None
        return (height, width)

    def mask_to_canvas(self, mask_array: np.ndarray) -> np.ndarray:
        shape = self.scene_mask_shape()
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

    def mask_with_origin_to_canvas(
        self,
        mask_array: np.ndarray,
        origin: tuple[float, float] | None,
    ) -> np.ndarray:
        shape = self.scene_mask_shape()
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
