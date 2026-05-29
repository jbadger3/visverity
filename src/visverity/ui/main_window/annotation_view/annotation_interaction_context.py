from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from typing import Any

import numpy as np


@dataclass
class AnnotationInteractionContext:
    mode: str = "pan_zoom"
    suppress_select_release_once: bool = False
    box_drag_active: bool = False
    box_drag_start: Any | None = None
    box_drag_current: Any | None = None
    polygon_draw_points: list[Any] = field(default_factory=list)
    polygon_hover_point: Any | None = None
    brush_drag_active: bool = False
    brush_session_key: str | None = None
    brush_session_before_mask: np.ndarray | None = None
    brush_session_mask: np.ndarray | None = None
    brush_session_dirty: bool = False
    eraser_drag_active: bool = False
    eraser_drag_key: str | None = None
    eraser_last_scene_pos: Any | None = None
    eraser_before_mask: np.ndarray | None = None
    eraser_work_mask: np.ndarray | None = None

    def reset_transient(self) -> None:
        self.suppress_select_release_once = False

    def reset_runtime_state(self) -> None:
        self.suppress_select_release_once = False
        self.box_drag_active = False
        self.box_drag_start = None
        self.box_drag_current = None
        self.polygon_draw_points = []
        self.polygon_hover_point = None
        self.brush_drag_active = False
        self.brush_session_key = None
        self.brush_session_before_mask = None
        self.brush_session_mask = None
        self.brush_session_dirty = False
        self.eraser_drag_active = False
        self.eraser_drag_key = None
        self.eraser_last_scene_pos = None
        self.eraser_before_mask = None
        self.eraser_work_mask = None
