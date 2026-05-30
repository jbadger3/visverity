from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from typing import Any


@dataclass
class PolygonInteractionContext:
    draw_points: list[Any] = field(default_factory=list)
    hover_point: Any | None = None

    def reset_runtime_state(self) -> None:
        self.draw_points = []
        self.hover_point = None
