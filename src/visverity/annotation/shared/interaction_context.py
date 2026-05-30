from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SharedInteractionContext:
    mode: str = "pan_zoom"
    suppress_select_release_once: bool = False

    def reset_transient(self) -> None:
        self.suppress_select_release_once = False

    def reset_runtime_state(self) -> None:
        self.suppress_select_release_once = False
