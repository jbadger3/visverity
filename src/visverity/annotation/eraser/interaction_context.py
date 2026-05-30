from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class EraserInteractionContext:
    drag_active: bool = False
    drag_key: str | None = None
    last_scene_pos: Any | None = None
    before_mask: np.ndarray | None = None
    work_mask: np.ndarray | None = None

    def reset_runtime_state(self) -> None:
        self.drag_active = False
        self.drag_key = None
        self.last_scene_pos = None
        self.before_mask = None
        self.work_mask = None
