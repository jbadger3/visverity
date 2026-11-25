from __future__ import annotations

from typing import Any
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtCore import Qt

from visverity.annotation.shared.tool_mode_handler import ToolModeHandler

if TYPE_CHECKING:
    from visverity.annotation.shared.annotation_view_controller import (
        AnnotationViewController,
    )


class EraserModeHandler(ToolModeHandler):
    def __init__(self, owner: AnnotationViewController) -> None:
        self._owner = owner
        self._drag_active = False
        self._drag_key: str | None = None
        self._last_scene_pos: QPointF | None = None
        self._before_mask: np.ndarray | None = None
        self._work_mask: np.ndarray | None = None

    def _reset_runtime_state(self) -> None:
        self._drag_active = False
        self._drag_key = None
        self._last_scene_pos = None
        self._before_mask = None
        self._work_mask = None

    def _erase_mask_at(
        self, view: Any, annotation_key: str, scene_pos: QPointF, *, render: bool = True
    ) -> bool:
        mask_array = self._work_mask
        if mask_array is None or mask_array.ndim != 2:
            return False

        h, w = mask_array.shape
        cx = int(round(float(scene_pos.x())))
        cy = int(round(float(scene_pos.y())))
        radius = view._tool_radius_px(view._eraser_size_px)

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
            view._render_mask_overlay(
                annotation_key,
                mask_array,
                (0.0, 0.0),
                suppress_async_overwrite=True,
            )
            view.viewport().update()
        return True

    def _erase_mask_stroke(
        self, view: Any, annotation_key: str, start_pos: QPointF, end_pos: QPointF
    ) -> bool:
        radius = view._tool_radius_px(view._eraser_size_px)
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
            if self._erase_mask_at(view, annotation_key, point, render=False):
                changed = True

        if changed and isinstance(self._work_mask, np.ndarray):
            view._render_mask_overlay(
                annotation_key,
                self._work_mask,
                (0.0, 0.0),
                suppress_async_overwrite=True,
            )
            view.viewport().update()
        return changed

    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if not self._owner.can_edit_mask():
            event.accept()
            return True

        key = view.overlay_renderer.selected_mask_annotation_key
        if not isinstance(key, str):
            event.accept()
            return True

        source_mask = view.overlay_renderer.mask_overlay_array(key)
        if not isinstance(source_mask, np.ndarray) or source_mask.ndim != 2:
            event.accept()
            return True

        source_mask = view._mask_with_origin_to_canvas(
            source_mask, view.overlay_renderer.mask_overlay_origin(key)
        )

        self._drag_active = True
        self._drag_key = key
        self._before_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        self._work_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        scene_pos = view.mapToScene(event.position().toPoint())
        self._last_scene_pos = scene_pos
        self._erase_mask_stroke(view, key, scene_pos, scene_pos)
        event.accept()
        return True

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        if not self._drag_active or self._drag_key is None:
            return False

        scene_pos = view.mapToScene(event.position().toPoint())
        start_pos = (
            self._last_scene_pos if self._last_scene_pos is not None else scene_pos
        )
        self._erase_mask_stroke(view, self._drag_key, start_pos, scene_pos)
        self._last_scene_pos = scene_pos
        event.accept()
        return True

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if not self._drag_active:
            event.accept()
            return True

        key = self._drag_key
        before = self._before_mask
        after = self._work_mask
        self._reset_runtime_state()

        if (
            isinstance(key, str)
            and isinstance(before, np.ndarray)
            and isinstance(after, np.ndarray)
            and not np.array_equal(before, after)
        ):
            self._owner.request_apply_mask_erase(key, before, after)
        event.accept()
        return True

    def on_key_press(self, view: Any, event: Any) -> bool:
        del view, event
        return False

    def cleanup(self, view: Any) -> None:
        del view
        self._reset_runtime_state()
