from __future__ import annotations

from typing import Any, Protocol

import numpy as np
from PySide6.QtCore import QPointF


class _InteractionHost(Protocol):
    _scene: Any
    _pixmap_item: Any
    _tool_mode: str
    _brush_size_px: int
    _eraser_size_px: int
    _overlay_renderer: Any

    _brush_drag_active: bool
    _brush_session_key: str | None
    _brush_session_before_mask: np.ndarray | None
    _brush_session_mask: np.ndarray | None
    _brush_session_dirty: bool

    _eraser_drag_active: bool
    _eraser_drag_key: str | None
    _eraser_last_scene_pos: QPointF | None
    _eraser_before_mask: np.ndarray | None
    _eraser_work_mask: np.ndarray | None

    _on_mask_brushed: Any

    def _tool_radius_px(self, size_px: int) -> int: ...

    def _render_mask_overlay(
        self,
        annotation_key: str,
        mask_array: np.ndarray,
        origin: tuple[float, float] | None = None,
        *,
        suppress_async_overwrite: bool = False,
    ) -> None: ...

    def viewport(self) -> Any: ...


class AnnotationInteractionCoordinator:
    """Owns mutable interaction workflows that were previously in AnnotationView."""

    def __init__(self, host: _InteractionHost) -> None:
        self._host = host

    def scene_mask_shape(self) -> tuple[int, int] | None:
        if self._host._pixmap_item is None:
            return None
        rect = self._host._scene.sceneRect()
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

    def ensure_brush_session(self, annotation_key: str | None) -> bool:
        scene_shape = self.scene_mask_shape()
        if scene_shape is None:
            return False

        if (
            self._host._brush_session_mask is not None
            and self._host._brush_session_mask.ndim == 2
            and self._host._brush_session_mask.shape == scene_shape
            and self._host._brush_session_key == annotation_key
        ):
            return True

        source_mask: np.ndarray | None = None
        if isinstance(annotation_key, str):
            cropped = self._host._overlay_renderer.mask_overlay_array(annotation_key)
            if isinstance(cropped, np.ndarray):
                source_mask = self.mask_with_origin_to_canvas(
                    cropped,
                    self._host._overlay_renderer.mask_overlay_origin(annotation_key),
                )

        if source_mask is None:
            source_mask = np.zeros(scene_shape, dtype=np.uint8)

        self._host._brush_session_key = annotation_key if isinstance(annotation_key, str) else None
        self._host._brush_session_before_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        self._host._brush_session_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        self._host._brush_session_dirty = False

        if isinstance(self._host._brush_session_key, str):
            self._host._render_mask_overlay(self._host._brush_session_key, self._host._brush_session_mask, (0.0, 0.0))
        return True

    def flush_brush_session(self) -> None:
        key = self._host._brush_session_key
        before = self._host._brush_session_before_mask
        after = self._host._brush_session_mask
        dirty = (
            self._host._brush_session_dirty
            and isinstance(before, np.ndarray)
            and isinstance(after, np.ndarray)
            and not np.array_equal(before, after)
        )

        if dirty and self._host._on_mask_brushed is not None:
            _ = self._host._on_mask_brushed(key if isinstance(key, str) else None, before, after)
        elif isinstance(key, str):
            cropped = self._host._overlay_renderer.mask_overlay_array(key)
            if isinstance(cropped, np.ndarray):
                self._host._render_mask_overlay(
                    key,
                    cropped,
                    self._host._overlay_renderer.mask_overlay_origin(key) or (0.0, 0.0),
                )

        self._host._brush_drag_active = False
        self._host._brush_session_key = None
        self._host._brush_session_before_mask = None
        self._host._brush_session_mask = None
        self._host._brush_session_dirty = False

    def prepare_brush_session(self, annotation_key: str | None) -> None:
        if self._host._tool_mode != "brush":
            return
        if self._host._brush_session_key == annotation_key and isinstance(self._host._brush_session_mask, np.ndarray):
            return
        self.ensure_brush_session(annotation_key)

    def is_brush_drag_active(self) -> bool:
        return bool(self._host._brush_drag_active)

    def erase_mask_at(self, annotation_key: str, scene_pos: QPointF, *, render: bool = True) -> bool:
        mask_array = self._host._eraser_work_mask
        if mask_array is None or mask_array.ndim != 2:
            return False

        h, w = mask_array.shape
        cx = int(round(float(scene_pos.x())))
        cy = int(round(float(scene_pos.y())))
        radius = self._host._tool_radius_px(self._host._eraser_size_px)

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
            self._host._render_mask_overlay(
                annotation_key,
                mask_array,
                (0.0, 0.0),
                suppress_async_overwrite=True,
            )
            self._host.viewport().update()
        return True

    def erase_mask_stroke(self, annotation_key: str, start_pos: QPointF, end_pos: QPointF) -> bool:
        radius = self._host._tool_radius_px(self._host._eraser_size_px)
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
            if self.erase_mask_at(annotation_key, point, render=False):
                changed = True

        if changed:
            mask_array = self._host._eraser_work_mask
            if isinstance(mask_array, np.ndarray):
                self._host._render_mask_overlay(
                    annotation_key,
                    mask_array,
                    (0.0, 0.0),
                    suppress_async_overwrite=True,
                )
                self._host.viewport().update()
        return changed

    def paint_mask_at(self, annotation_key: str | None, scene_pos: QPointF) -> bool:
        del annotation_key
        mask_array = self._host._brush_session_mask
        if mask_array is None or mask_array.ndim != 2:
            return False

        h, w = mask_array.shape
        cx = int(round(float(scene_pos.x())))
        cy = int(round(float(scene_pos.y())))
        radius = self._host._tool_radius_px(self._host._brush_size_px)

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
        self._host._brush_session_dirty = True
        return True

    def render_brush_session_preview(self) -> None:
        key = self._host._brush_session_key
        mask = self._host._brush_session_mask
        if not isinstance(key, str):
            return
        if not isinstance(mask, np.ndarray) or mask.ndim != 2:
            return
        self._host._render_mask_overlay(key, mask, (0.0, 0.0), suppress_async_overwrite=True)
        self._host.viewport().update()

    def materialize_brush_annotation_if_needed(self) -> None:
        if isinstance(self._host._brush_session_key, str):
            return
        if self._host._on_mask_brushed is None:
            return
        before = self._host._brush_session_before_mask
        after = self._host._brush_session_mask
        if not isinstance(before, np.ndarray) or not isinstance(after, np.ndarray):
            return
        if after.ndim != 2 or not np.any(after > 0):
            return

        created_key = self._host._on_mask_brushed(None, before, after)
        if not isinstance(created_key, str):
            return

        self._host._brush_session_key = created_key
        self._host._brush_session_before_mask = np.array(after, dtype=np.uint8, copy=True)
        self._host._brush_session_dirty = False
        self.render_brush_session_preview()
