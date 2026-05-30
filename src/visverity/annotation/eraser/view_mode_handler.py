from __future__ import annotations

from typing import Any

import numpy as np
from PySide6.QtCore import Qt


class EraserModeHandler:
    def on_mouse_press(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if view._can_edit_mask is not None and not view._can_edit_mask():
            event.accept()
            return True

        key = view._overlay_renderer.selected_mask_annotation_key
        if not isinstance(key, str):
            event.accept()
            return True

        source_mask = view._overlay_renderer.mask_overlay_array(key)
        if not isinstance(source_mask, np.ndarray) or source_mask.ndim != 2:
            event.accept()
            return True

        source_mask = view._mask_with_origin_to_canvas(source_mask, view._overlay_renderer.mask_overlay_origin(key))

        view._eraser_drag_active = True
        view._eraser_drag_key = key
        view._eraser_before_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        view._eraser_work_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        scene_pos = view.mapToScene(event.position().toPoint())
        view._eraser_last_scene_pos = scene_pos
        view._erase_mask_stroke(key, scene_pos, scene_pos)
        event.accept()
        return True

    def on_mouse_move(self, view: Any, event: Any) -> bool:
        if not view._eraser_drag_active or view._eraser_drag_key is None:
            return False

        scene_pos = view.mapToScene(event.position().toPoint())
        start_pos = view._eraser_last_scene_pos if view._eraser_last_scene_pos is not None else scene_pos
        view._erase_mask_stroke(view._eraser_drag_key, start_pos, scene_pos)
        view._eraser_last_scene_pos = scene_pos
        event.accept()
        return True

    def on_mouse_release(self, view: Any, event: Any) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if not view._eraser_drag_active:
            event.accept()
            return True

        key = view._eraser_drag_key
        before = view._eraser_before_mask
        after = view._eraser_work_mask
        view._eraser_drag_active = False
        view._eraser_drag_key = None
        view._eraser_last_scene_pos = None
        view._eraser_before_mask = None
        view._eraser_work_mask = None

        if (
            isinstance(key, str)
            and isinstance(before, np.ndarray)
            and isinstance(after, np.ndarray)
            and not np.array_equal(before, after)
        ):
            if view._on_mask_erased is not None:
                view._on_mask_erased(key, before, after)
        event.accept()
        return True
