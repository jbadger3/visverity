from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class BrushInteractionContext:
    drag_active: bool = False
    session_key: str | None = None
    session_before_mask: np.ndarray | None = None
    session_mask: np.ndarray | None = None
    session_dirty: bool = False

    def reset_runtime_state(self) -> None:
        self.drag_active = False
        self.session_key = None
        self.session_before_mask = None
        self.session_mask = None
        self.session_dirty = False
