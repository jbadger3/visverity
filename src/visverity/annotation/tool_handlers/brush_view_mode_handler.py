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


class BrushModeHandler(ToolModeHandler):
    def __init__(self, owner: AnnotationViewController) -> None:
        self._owner = owner
        self._drag_active = False
        self._session_key: str | None = None
        self._session_before_mask: np.ndarray | None = None
        self._session_mask: np.ndarray | None = None
        self._session_dirty = False

    def _reset_runtime_state(self) -> None:
        self._drag_active = False
        self._session_key = None
        self._session_before_mask = None
        self._session_mask = None
        self._session_dirty = False

    def _ensure_session(self, view: Any, annotation_key: str | None) -> bool:
        scene_shape = view._scene_mask_shape()
        if scene_shape is None:
            return False

        if (
            self._session_mask is not None
            and self._session_mask.ndim == 2
            and self._session_mask.shape == scene_shape
            and self._session_key == annotation_key
        ):
            return True

        source_mask: np.ndarray | None = None
        if isinstance(annotation_key, str):
            cropped = view.overlay_renderer.mask_overlay_array(annotation_key)
            if isinstance(cropped, np.ndarray):
                source_mask = view._mask_with_origin_to_canvas(
                    cropped,
                    view.overlay_renderer.mask_overlay_origin(annotation_key),
                )

        if source_mask is None:
            source_mask = np.zeros(scene_shape, dtype=np.uint8)

        self._session_key = annotation_key if isinstance(annotation_key, str) else None
        self._session_before_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        self._session_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        self._session_dirty = False

        if isinstance(self._session_key, str):
            view._render_mask_overlay(self._session_key, self._session_mask, (0.0, 0.0))
        return True

    def _paint_mask_at(self, view: Any, scene_pos: QPointF) -> bool:
        mask_array = self._session_mask
        if mask_array is None or mask_array.ndim != 2:
            return False

        h, w = mask_array.shape
        cx = int(round(float(scene_pos.x())))
        cy = int(round(float(scene_pos.y())))
        radius = view._tool_radius_px(view._brush_size_px)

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
        self._session_dirty = True
        return True

    def _render_session_preview(self, view: Any) -> None:
        key = self._session_key
        mask = self._session_mask
        if not isinstance(key, str):
            return
        if not isinstance(mask, np.ndarray) or mask.ndim != 2:
            return
        view._render_mask_overlay(key, mask, (0.0, 0.0), suppress_async_overwrite=True)
        view.viewport().update()

    def _materialize_annotation_if_needed(self, view: Any) -> None:
        if isinstance(self._session_key, str):
            return
        before = self._session_before_mask
        after = self._session_mask
        if not isinstance(before, np.ndarray) or not isinstance(after, np.ndarray):
            return
        if after.ndim != 2 or not np.any(after > 0):
            return

        created_key = self._owner.request_apply_mask_brush(None, before, after)
        if not isinstance(created_key, str):
            return

        self._session_key = created_key
        self._session_before_mask = np.array(after, dtype=np.uint8, copy=True)
        self._session_dirty = False
        self._render_session_preview(view)

    def flush_session(self, view: Any) -> None:
        key = self._session_key
        before = self._session_before_mask
        after = self._session_mask
        dirty = (
            self._session_dirty
            and isinstance(before, np.ndarray)
            and isinstance(after, np.ndarray)
            and not np.array_equal(before, after)
        )

        if dirty:
            assert after is not None and isinstance(after, np.ndarray), (
                "After mask must be a valid numpy array"
            )
            _ = self._owner.request_apply_mask_brush(
                key if isinstance(key, str) else None, before, after
            )
        elif isinstance(key, str):
            cropped = view.overlay_renderer.mask_overlay_array(key)
            if isinstance(cropped, np.ndarray):
                view._render_mask_overlay(
                    key,
                    cropped,
                    view.overlay_renderer.mask_overlay_origin(key) or (0.0, 0.0),
                )

        self._reset_runtime_state()

    def prepare_session(self, view: Any, annotation_key: str | None) -> None:
        if self._owner.tool_mode != "brush":
            return
        if self._session_key == annotation_key and isinstance(
            self._session_mask, np.ndarray
        ):
            return
        self._ensure_session(view, annotation_key)

    def is_drag_active(self) -> bool:
        return bool(self._drag_active)

    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if not self._owner.can_edit_mask():
            event.accept()
            return True

        selected_key = view.overlay_renderer.selected_mask_annotation_key
        if not isinstance(selected_key, str) and not self._owner.can_create_mask():
            event.accept()
            return True

        if not self._ensure_session(
            view, selected_key if isinstance(selected_key, str) else None
        ):
            event.accept()
            return True

        self._drag_active = True
        scene_pos = view.mapToScene(event.position().toPoint())
        painted = self._paint_mask_at(view, scene_pos)
        if painted:
            self._materialize_annotation_if_needed(view)
        self._render_session_preview(view)
        event.accept()
        return True

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        if not self._drag_active:
            return False

        scene_pos = view.mapToScene(event.position().toPoint())
        painted = self._paint_mask_at(view, scene_pos)
        if painted:
            self._materialize_annotation_if_needed(view)
        self._render_session_preview(view)
        event.accept()
        return True

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if not self._drag_active:
            event.accept()
            return True

        self._drag_active = False
        self.flush_session(view)
        event.accept()
        return True

    def on_key_press(self, view: Any, event: Any) -> bool:
        del view, event
        return False

    def cleanup(self, view: Any) -> None:
        del view
        self._reset_runtime_state()
