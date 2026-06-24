from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import numpy as np


@runtime_checkable
class SamController(Protocol):
    """Runtime contract shared by SAM model controllers."""

    model: Any | None

    def init_model(self) -> bool:
        """Initialize model runtime resources."""

    def teardown(self) -> None:
        """Release runtime resources and invalidate sessions/prompts."""

    def clear_prompts(self) -> None:
        """Clear all active prompts."""

    def clear_box_prompts(self) -> None:
        """Clear active box prompts."""

    def add_point_prompt(self, point: tuple[float, float], label: str) -> None:
        """Add a point prompt with a model-specific label."""

    def add_box_prompt(self, box: tuple[float, float, float, float], label: str | None = None) -> None:
        """Add a box prompt."""

    def set_current_image(self, image: np.ndarray) -> None:
        """Set the image used for subsequent inference."""

    def perform_inference(self) -> Any:
        """Run model inference and return controller-selected preview masks.

        Contract: returns a dict containing "masks" with shape [N, H, W]
        (or [H, W] for a single mask) and optional "scores" aligned with N.
        """

    def set_text_prompt(self, prompt: str) -> None:
        """Set a text prompt when supported by the backend."""
