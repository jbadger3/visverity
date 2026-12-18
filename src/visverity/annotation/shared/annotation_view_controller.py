from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QPixmap
from visverity.annotation.shared.tool_mode_handler import ToolModeHandler
from visverity.annotation.tool_handlers import BBoxModeHandler
from visverity.annotation.tool_handlers import BrushModeHandler
from visverity.annotation.tool_handlers import EraserModeHandler
from visverity.annotation.tool_handlers import PanZoomModeHandler
from visverity.annotation.tool_handlers import PolygonModeHandler
from visverity.annotation.tool_handlers import SamModeHandler
from visverity.annotation.tool_handlers import SelectModeHandler
from visverity.annotation.types import (
    BBox,
    BBoxAnnotation,
    KeypointsAnnotation,
    MaskAnnotation,
    Point,
    Polygon,
    PolygonAnnotation,
)
from visverity.services.settings import settings_defaults as defaults
from visverity.ui.main_window.annotation_view.annotation_item_presentation import (
    AnnotationItemPresentation,
)

if TYPE_CHECKING:
    from visverity.ui.main_window.annotation_view.annotation_view import AnnotationView


class AnnotationViewController(QObject):
    """Owns view-level interaction routing and tool mode handler orchestration."""

    tool_mode_changed = Signal(
        str
    )  # consumed by annotation view to update presented tool mode
    request_add_bbox = Signal(float, float, float, float)
    request_add_polygon = Signal(object)
    request_overlay_selected = Signal(object, object)
    request_update_bbox_geometry = Signal(str, object, object)
    request_update_polygon_geometry = Signal(str, object, object)
    request_add_sam_point = Signal(float, float, str)
    request_add_sam_box = Signal(float, float, float, float, str)
    request_reset_sam_preview = Signal()

    def __init__(self, annotation_view: AnnotationView) -> None:
        super().__init__(annotation_view)
        self._annotation_view = annotation_view
        self._tool_mode = "pan_zoom"
        self._geometry_editable = True
        self._bbox_border_width = defaults.BBOX_BORDER_WIDTH
        self._polygon_draw_start_guard: Callable[[], bool] | None = None
        self._can_edit_mask_handler: Callable[[], bool] | None = None
        self._can_create_mask_handler: Callable[[], bool] | None = None
        self._request_apply_mask_brush_handler: (
            Callable[
                [str | None, np.ndarray | None, np.ndarray],
                str | None,
            ]
            | None
        ) = None
        self._request_apply_mask_erase_handler: (
            Callable[[str, np.ndarray, np.ndarray], None] | None
        ) = None
        self._request_commit_sam_handler: Callable[[], None] | None = None
        self._mode_handlers: dict[str, ToolModeHandler] = {
            "pan_zoom": PanZoomModeHandler(),
            "select": SelectModeHandler(self),
            "bbox": BBoxModeHandler(self),
            "polygon": PolygonModeHandler(self),
            "sam": SamModeHandler(self),
            "brush": BrushModeHandler(self),
            "eraser": EraserModeHandler(self),
        }
        set_input_event_handlers = getattr(
            annotation_view, "set_input_event_handlers", None
        )
        if callable(set_input_event_handlers):
            set_input_event_handlers(
                on_mouse_press=self.dispatch_mouse_press,
                on_mouse_move=self.dispatch_mouse_move,
                on_mouse_release=self.dispatch_mouse_release,
                on_wheel=self.dispatch_wheel,
                on_key_press=self.dispatch_key_press,
            )
        self._wire_presented_tool_mode()

    def _wire_presented_tool_mode(self) -> None:
        set_presented_tool_mode = getattr(
            self._annotation_view, "set_presented_tool_mode", None
        )
        if callable(set_presented_tool_mode):
            self.tool_mode_changed.connect(set_presented_tool_mode)
            set_presented_tool_mode(str(self.tool_mode))

    @property
    def annotation_view(self) -> AnnotationView:
        return self._annotation_view

    def set_mask_edit_handlers(
        self,
        *,
        can_edit_mask: Callable[[], bool] | None = None,
        can_create_mask: Callable[[], bool] | None = None,
        on_request_apply_mask_brush: Callable[
            [str | None, np.ndarray | None, np.ndarray], str | None
        ]
        | None = None,
        on_request_apply_mask_erase: Callable[[str, np.ndarray, np.ndarray], None]
        | None = None,
        on_request_commit_sam: Callable[[], None] | None = None,
    ) -> None:
        self._can_edit_mask_handler = can_edit_mask
        self._can_create_mask_handler = can_create_mask
        self._request_apply_mask_brush_handler = on_request_apply_mask_brush
        self._request_apply_mask_erase_handler = on_request_apply_mask_erase
        self._request_commit_sam_handler = on_request_commit_sam

    def can_edit_mask(self) -> bool:
        handler = self._can_edit_mask_handler
        if handler is None:
            return False
        return bool(handler())

    def can_create_mask(self) -> bool:
        handler = self._can_create_mask_handler
        if handler is None:
            return True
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
        self.request_update_polygon_geometry.emit(
            annotation_key, old_polygons, new_polygons
        )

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
        label: str,
    ) -> None:
        self.request_add_sam_box.emit(
            float(x0), float(y0), float(x1), float(y1), str(label)
        )

    def request_reset_sam_preview_state(self) -> None:
        self.request_reset_sam_preview.emit()

    @property
    def tool_mode(self) -> str:
        return self._tool_mode

    @property
    def geometry_editable(self) -> bool:
        return self._geometry_editable

    def set_geometry_editable(self, editable: bool) -> None:
        """Allow or block moving and reshaping selected overlays.

        Selection remains available when blocked so read-only projects can be
        inspected. Callers re-render overlays to apply the change.
        """
        self._geometry_editable = bool(editable)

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

    def clear_image(self) -> None:
        self.cleanup_mode_handlers()
        self._annotation_view.clear_image()

    def show_unavailable_image(self, message: str) -> None:
        self.cleanup_mode_handlers()
        self._annotation_view.show_unavailable_image(message)

    def set_image(self, pixmap: QPixmap) -> None:
        self.cleanup_mode_handlers()
        self._annotation_view.set_image(pixmap)

    def clear_overlays(self) -> None:
        self.cleanup_mode_handlers()
        self._annotation_view.clear_overlays()

    def set_brush_size(self, size_px: int) -> None:
        self._annotation_view.apply_brush_size(size_px)

    def set_eraser_size(self, size_px: int) -> None:
        self._annotation_view.apply_eraser_size(size_px)

    def set_sam_input_mode(self, mode: str) -> None:
        handler = self._mode_handlers.get("sam")
        if isinstance(handler, SamModeHandler):
            handler.set_input_mode(mode)
        self._annotation_view.apply_sam_input_mode(mode)

    def set_sam_point_label(self, label: str) -> None:
        handler = self._mode_handlers.get("sam")
        if isinstance(handler, SamModeHandler):
            handler.set_point_label(label)
        self._annotation_view.apply_sam_point_label(label)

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

    @property
    def bbox_border_width(self) -> float:
        return self._bbox_border_width

    def set_bbox_border_width(self, width: float) -> None:
        self._bbox_border_width = float(width)

    def set_show_mask_borders(self, show: bool) -> None:
        self._annotation_view.overlay_renderer.set_show_mask_borders(show)

    def set_mask_border_width(self, width: float) -> None:
        self._annotation_view.overlay_renderer.set_mask_border_width(width)

    def set_bbox_overlays(
        self,
        overlays: list[
            tuple[BBoxAnnotation | None, BBox | None, AnnotationItemPresentation]
        ],
        id_font_size: int = 9,
    ) -> None:
        view = self._annotation_view
        if view._pixmap_item is None:
            return
        view.overlay_renderer.set_bbox_overlays(
            overlays,
            is_select_mode=view._current_tool_mode() == "select",
            on_overlay_selected=self.request_overlay_selection,
            on_bbox_geometry_changed=self.request_bbox_geometry_update,
            id_font_size=id_font_size,
            border_width=self._bbox_border_width,
            geometry_editable=self._geometry_editable,
        )

    def set_segmentation_overlays(
        self,
        polygon_overlays: list[
            tuple[
                PolygonAnnotation | None,
                tuple[Polygon, ...] | None,
                AnnotationItemPresentation,
            ]
        ],
        mask_overlays: list[
            tuple[
                MaskAnnotation | None,
                np.ndarray,
                Point | None,
                Point | None,
                Point,
                AnnotationItemPresentation,
            ]
        ],
        id_font_size: int = 9,
    ) -> None:
        view = self._annotation_view
        if view._pixmap_item is None:
            return
        view.overlay_renderer.set_segmentation_overlays(
            polygon_overlays,
            mask_overlays,
            is_select_mode=view._current_tool_mode() == "select",
            on_overlay_selected=self.request_overlay_selection,
            on_polygon_geometry_changed=self.request_polygon_geometry_update,
            id_font_size=id_font_size,
            geometry_editable=self._geometry_editable,
        )

    def set_point_overlays(
        self,
        points: list[
            tuple[KeypointsAnnotation | None, Point, AnnotationItemPresentation]
        ],
        id_font_size: int = 9,
    ) -> None:
        view = self._annotation_view
        if view._pixmap_item is None:
            return
        view.overlay_renderer.set_point_overlays(points, id_font_size=id_font_size)
