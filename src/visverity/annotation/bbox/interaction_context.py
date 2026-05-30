from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class BBoxInteractionContext:
    drag_active: bool = False
    drag_start: Any | None = None
    drag_current: Any | None = None

    def reset_runtime_state(self) -> None:
        self.drag_active = False
        self.drag_start = None
        self.drag_current = None
