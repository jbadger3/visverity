from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SamInteractionContext:
    input_mode: str = "point"
    point_label: str = "pos"

    def reset_runtime_state(self) -> None:
        # Keep operator-selected input profile across image swaps while resetting runtime state.
        pass
