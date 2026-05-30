from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from typing import Any

import numpy as np

from visverity.annotation.bbox import BBoxInteractionContext
from visverity.annotation.brush import BrushInteractionContext
from visverity.annotation.eraser import EraserInteractionContext
from visverity.annotation.polygon import PolygonInteractionContext
from visverity.annotation.sam import SamInteractionContext
from visverity.annotation.shared.interaction_context import SharedInteractionContext


@dataclass
class AnnotationInteractionContext:
    shared: SharedInteractionContext = field(default_factory=SharedInteractionContext)
    bbox: BBoxInteractionContext = field(default_factory=BBoxInteractionContext)
    polygon: PolygonInteractionContext = field(default_factory=PolygonInteractionContext)
    brush: BrushInteractionContext = field(default_factory=BrushInteractionContext)
    eraser: EraserInteractionContext = field(default_factory=EraserInteractionContext)
    sam: SamInteractionContext = field(default_factory=SamInteractionContext)

    @property
    def mode(self) -> str:
        return self.shared.mode

    @mode.setter
    def mode(self, value: str) -> None:
        self.shared.mode = value

    @property
    def suppress_select_release_once(self) -> bool:
        return bool(self.shared.suppress_select_release_once)

    @suppress_select_release_once.setter
    def suppress_select_release_once(self, value: bool) -> None:
        self.shared.suppress_select_release_once = bool(value)

    @property
    def box_drag_active(self) -> bool:
        return bool(self.bbox.drag_active)

    @box_drag_active.setter
    def box_drag_active(self, value: bool) -> None:
        self.bbox.drag_active = bool(value)

    @property
    def box_drag_start(self) -> Any | None:
        return self.bbox.drag_start

    @box_drag_start.setter
    def box_drag_start(self, value: Any | None) -> None:
        self.bbox.drag_start = value

    @property
    def box_drag_current(self) -> Any | None:
        return self.bbox.drag_current

    @box_drag_current.setter
    def box_drag_current(self, value: Any | None) -> None:
        self.bbox.drag_current = value

    @property
    def polygon_draw_points(self) -> list[Any]:
        return self.polygon.draw_points

    @polygon_draw_points.setter
    def polygon_draw_points(self, value: list[Any]) -> None:
        self.polygon.draw_points = list(value)

    @property
    def polygon_hover_point(self) -> Any | None:
        return self.polygon.hover_point

    @polygon_hover_point.setter
    def polygon_hover_point(self, value: Any | None) -> None:
        self.polygon.hover_point = value

    @property
    def brush_drag_active(self) -> bool:
        return bool(self.brush.drag_active)

    @brush_drag_active.setter
    def brush_drag_active(self, value: bool) -> None:
        self.brush.drag_active = bool(value)

    @property
    def brush_session_key(self) -> str | None:
        return self.brush.session_key

    @brush_session_key.setter
    def brush_session_key(self, value: str | None) -> None:
        self.brush.session_key = value

    @property
    def brush_session_before_mask(self) -> np.ndarray | None:
        return self.brush.session_before_mask

    @brush_session_before_mask.setter
    def brush_session_before_mask(self, value: np.ndarray | None) -> None:
        self.brush.session_before_mask = value

    @property
    def brush_session_mask(self) -> np.ndarray | None:
        return self.brush.session_mask

    @brush_session_mask.setter
    def brush_session_mask(self, value: np.ndarray | None) -> None:
        self.brush.session_mask = value

    @property
    def brush_session_dirty(self) -> bool:
        return bool(self.brush.session_dirty)

    @brush_session_dirty.setter
    def brush_session_dirty(self, value: bool) -> None:
        self.brush.session_dirty = bool(value)

    @property
    def eraser_drag_active(self) -> bool:
        return bool(self.eraser.drag_active)

    @eraser_drag_active.setter
    def eraser_drag_active(self, value: bool) -> None:
        self.eraser.drag_active = bool(value)

    @property
    def eraser_drag_key(self) -> str | None:
        return self.eraser.drag_key

    @eraser_drag_key.setter
    def eraser_drag_key(self, value: str | None) -> None:
        self.eraser.drag_key = value

    @property
    def eraser_last_scene_pos(self) -> Any | None:
        return self.eraser.last_scene_pos

    @eraser_last_scene_pos.setter
    def eraser_last_scene_pos(self, value: Any | None) -> None:
        self.eraser.last_scene_pos = value

    @property
    def eraser_before_mask(self) -> np.ndarray | None:
        return self.eraser.before_mask

    @eraser_before_mask.setter
    def eraser_before_mask(self, value: np.ndarray | None) -> None:
        self.eraser.before_mask = value

    @property
    def eraser_work_mask(self) -> np.ndarray | None:
        return self.eraser.work_mask

    @eraser_work_mask.setter
    def eraser_work_mask(self, value: np.ndarray | None) -> None:
        self.eraser.work_mask = value

    def reset_transient(self) -> None:
        self.shared.reset_transient()

    def reset_runtime_state(self) -> None:
        self.shared.reset_runtime_state()
        self.bbox.reset_runtime_state()
        self.polygon.reset_runtime_state()
        self.brush.reset_runtime_state()
        self.eraser.reset_runtime_state()
        self.sam.reset_runtime_state()
