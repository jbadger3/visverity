from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

import numpy as np
from PySide6.QtCore import Qt

from visverity.ui.main_window.annotation_view.annotation_interaction_context import AnnotationInteractionContext


class _AnnotationViewModeHost(Protocol):
    _interaction: AnnotationInteractionContext
    _pixmap_item: Any
    _box_drag_active: bool
    _brush_drag_active: bool
    _brush_session_key: str | None
    _eraser_drag_active: bool
    _eraser_drag_key: str | None
    _eraser_last_scene_pos: Any
    _eraser_before_mask: np.ndarray | None
    _eraser_work_mask: np.ndarray | None
    _sam_input_mode: str
    _sam_point_label: str
    _can_edit_mask: Callable[[], bool] | None
    _on_mask_erased: Callable[[str, np.ndarray, np.ndarray], None] | None
    _overlay_renderer: Any
    _on_bbox_prompt: Callable[[float, float, float, float], None] | None
    _on_sam_point_prompt: Callable[[float, float, str], None] | None
    _on_sam_box_prompt: Callable[[float, float, float, float], None] | None
    _on_sam_reset_requested: Callable[[], None] | None
    _polygon_draw_points: list[Any]
    _polygon_hover_point: Any
    _on_polygon_draw_start: Callable[[], bool] | None
    _on_polygon_prompt: Callable[[list[tuple[float, float]]], None] | None

    def itemAt(self, point): ...

    def mapToScene(self, point): ...

    def _scene_rect_contains(self, scene_pos) -> bool: ...

    def _annotation_key_for_item(self, item: Any) -> str | None: ...

    def _is_selectable_annotation_item(self, item: Any) -> bool: ...

    def _schedule_annotation_selected(self, annotation_key: str | None, modifiers: Qt.KeyboardModifier) -> None: ...

    def _clamp_scene_position(self, scene_pos): ...

    def _start_box_drag(self, scene_pos) -> None: ...

    def _update_box_drag(self, scene_pos) -> None: ...

    def _finish_box_drag(self) -> tuple[float, float, float, float] | None: ...

    def _add_polygon_point(self, scene_pos) -> tuple[bool, list[tuple[float, float]] | None]: ...

    def _finish_polygon_draw(self) -> list[tuple[float, float]] | None: ...

    def _update_polygon_preview(self) -> None: ...

    def _ensure_brush_session(self, annotation_key: str | None) -> bool: ...

    def _paint_mask_at(self, annotation_key: str | None, scene_pos) -> bool: ...

    def _materialize_brush_annotation_if_needed(self) -> None: ...

    def _render_brush_session_preview(self) -> None: ...

    def _mask_with_origin_to_canvas(self, mask_array: np.ndarray, origin: tuple[float, float] | None) -> np.ndarray: ...

    def _erase_mask_stroke(self, annotation_key: str, start_pos, end_pos) -> bool: ...

    def _cancel_polygon_draw(self) -> None: ...

    def _clear_box_preview(self) -> None: ...


class SelectModeHandler:
    def __init__(self, *, debug_trace: Callable[[str], None]) -> None:
        self._debug_trace = debug_trace

    def on_mouse_press(self, view: _AnnotationViewModeHost, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        context = view._interaction
        context.suppress_select_release_once = False
        modifiers = event.modifiers()
        has_multi = bool(modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
        if has_multi:
            return False

        clicked_item = view.itemAt(event.position().toPoint())
        clicked_key = view._annotation_key_for_item(clicked_item)
        self._debug_trace(
            f"mousePressEvent(select) clicked_key={clicked_key!s} item_type={type(clicked_item).__name__ if clicked_item is not None else 'None'}"
        )
        if clicked_key is None:
            self._debug_trace("mousePressEvent(select) -> clear selection")
            view._schedule_annotation_selected(None, modifiers)
            context.suppress_select_release_once = True
            event.accept()
            return True
        if not view._is_selectable_annotation_item(clicked_item):
            self._debug_trace("mousePressEvent(select) non-selectable child -> select owning annotation")
            view._schedule_annotation_selected(clicked_key, modifiers)
            context.suppress_select_release_once = True
            event.accept()
            return True

        return False

    def on_mouse_release(self, view: _AnnotationViewModeHost, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        context = view._interaction
        if not context.suppress_select_release_once:
            return False

        self._debug_trace("mouseReleaseEvent(select) suppressed due to pre-handled click")
        context.suppress_select_release_once = False
        event.accept()
        return True


class BBoxModeHandler:
    def on_mouse_press(self, view: _AnnotationViewModeHost, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        if view._pixmap_item is None:
            event.accept()
            return True
        scene_pos = view._clamp_scene_position(view.mapToScene(event.position().toPoint()))
        view._start_box_drag(scene_pos)
        event.accept()
        return True

    def on_mouse_move(self, view: _AnnotationViewModeHost, event) -> bool:
        if not view._box_drag_active:
            return False
        view._update_box_drag(view._clamp_scene_position(view.mapToScene(event.position().toPoint())))
        event.accept()
        return True

    def on_mouse_release(self, view: _AnnotationViewModeHost, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        box = view._finish_box_drag()
        if box is not None and view._on_bbox_prompt is not None:
            view._on_bbox_prompt(*box)
        event.accept()
        return True


class PolygonModeHandler:
    def on_mouse_press(self, view: _AnnotationViewModeHost, event) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            if view._pixmap_item is None:
                event.accept()
                return True
            scene_pos = view._clamp_scene_position(view.mapToScene(event.position().toPoint()))
            if not view._polygon_draw_points and view._on_polygon_draw_start is not None:
                if not view._on_polygon_draw_start():
                    event.accept()
                    return True
            finished, points = view._add_polygon_point(scene_pos)
            if finished and points is not None and view._on_polygon_prompt is not None:
                view._on_polygon_prompt(points)
            event.accept()
            return True

        if event.button() == Qt.MouseButton.RightButton:
            points = view._finish_polygon_draw()
            if points is not None and view._on_polygon_prompt is not None:
                view._on_polygon_prompt(points)
            event.accept()
            return True

        return False

    def on_mouse_move(self, view: _AnnotationViewModeHost, event) -> bool:
        if not view._polygon_draw_points:
            return False
        view._polygon_hover_point = view._clamp_scene_position(view.mapToScene(event.position().toPoint()))
        view._update_polygon_preview()
        event.accept()
        return True

    def on_mouse_release(self, view: _AnnotationViewModeHost, event) -> bool:
        if event.button() in {
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.RightButton,
        }:
            event.accept()
            return True
        return False

    def on_key_press(self, view: _AnnotationViewModeHost, event) -> bool:
        if event.key() == Qt.Key.Key_Escape:
            view._cancel_polygon_draw()
            event.accept()
            return True
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            points = view._finish_polygon_draw()
            if points is not None and view._on_polygon_prompt is not None:
                view._on_polygon_prompt(points)
            event.accept()
            return True
        return False


class SamModeHandler:
    def on_mouse_press(self, view: _AnnotationViewModeHost, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if view._sam_input_mode == "point":
            if view._pixmap_item is None:
                event.accept()
                return True
            scene_pos = view.mapToScene(event.position().toPoint())
            if not view._scene_rect_contains(scene_pos):
                event.accept()
                return True
            if view._on_sam_point_prompt is not None:
                view._on_sam_point_prompt(
                    float(scene_pos.x()),
                    float(scene_pos.y()),
                    view._sam_point_label,
                )
            event.accept()
            return True

        if view._sam_input_mode == "box":
            if view._pixmap_item is None:
                event.accept()
                return True
            scene_pos = view._clamp_scene_position(view.mapToScene(event.position().toPoint()))
            view._start_box_drag(scene_pos)
            event.accept()
            return True

        return False

    def on_mouse_move(self, view: _AnnotationViewModeHost, event) -> bool:
        if view._sam_input_mode != "box" or not view._box_drag_active:
            return False
        view._update_box_drag(view._clamp_scene_position(view.mapToScene(event.position().toPoint())))
        event.accept()
        return True

    def on_mouse_release(self, view: _AnnotationViewModeHost, event) -> bool:
        if view._sam_input_mode != "box" or event.button() != Qt.MouseButton.LeftButton:
            return False
        box = view._finish_box_drag()
        if box is not None and view._on_sam_box_prompt is not None:
            view._on_sam_box_prompt(*box)
        event.accept()
        return True

    def on_key_press(self, view: _AnnotationViewModeHost, event) -> bool:
        if event.key() != Qt.Key.Key_Escape:
            return False
        # Cancel an in-progress SAM box drag preview immediately.
        view._box_drag_active = False
        view._box_drag_start = None
        view._box_drag_current = None
        view._clear_box_preview()
        if view._on_sam_reset_requested is not None:
            view._on_sam_reset_requested()
        event.accept()
        return True


class BrushModeHandler:
    def on_mouse_press(self, view: _AnnotationViewModeHost, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if view._can_edit_mask is not None and not view._can_edit_mask():
            event.accept()
            return True

        selected_key = view._overlay_renderer.selected_mask_annotation_key
        if not view._ensure_brush_session(selected_key if isinstance(selected_key, str) else None):
            event.accept()
            return True

        view._brush_drag_active = True
        scene_pos = view.mapToScene(event.position().toPoint())
        painted = view._paint_mask_at(view._brush_session_key, scene_pos)
        if painted:
            view._materialize_brush_annotation_if_needed()
        view._render_brush_session_preview()
        event.accept()
        return True

    def on_mouse_move(self, view: _AnnotationViewModeHost, event) -> bool:
        if not view._brush_drag_active:
            return False

        scene_pos = view.mapToScene(event.position().toPoint())
        painted = view._paint_mask_at(view._brush_session_key, scene_pos)
        if painted:
            view._materialize_brush_annotation_if_needed()
        view._render_brush_session_preview()
        event.accept()
        return True

    def on_mouse_release(self, view: _AnnotationViewModeHost, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False

        if not view._brush_drag_active:
            event.accept()
            return True

        view._brush_drag_active = False
        event.accept()
        return True


class EraserModeHandler:
    def on_mouse_press(self, view: _AnnotationViewModeHost, event) -> bool:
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

    def on_mouse_move(self, view: _AnnotationViewModeHost, event) -> bool:
        if not view._eraser_drag_active or view._eraser_drag_key is None:
            return False

        scene_pos = view.mapToScene(event.position().toPoint())
        start_pos = view._eraser_last_scene_pos if view._eraser_last_scene_pos is not None else scene_pos
        view._erase_mask_stroke(view._eraser_drag_key, start_pos, scene_pos)
        view._eraser_last_scene_pos = scene_pos
        event.accept()
        return True

    def on_mouse_release(self, view: _AnnotationViewModeHost, event) -> bool:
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
