from __future__ import annotations

from typing import Any

import numpy as np

from visverity.sam.sam_controller import SamController


class InferenceProcessSamController(SamController):
    """GUI-side proxy to the inference process; native predictors exist only in the worker."""

    def __init__(self, *, max_box_prompts: int) -> None:
        if max_box_prompts < 1:
            raise ValueError("max_box_prompts must be positive")
        self.max_box_prompts = max_box_prompts
        self.model: Any | None = None
        self._current_image_path: str | None = None
        self._points: list[list[Any]] = []
        self._boxes: list[list[Any]] = []
        self._text = ""

    @property
    def current_image_path(self) -> str | None:
        return self._current_image_path

    def init_model(self) -> bool:
        return True

    def teardown(self) -> None:
        self.model = None
        self.clear_prompts()

    def clear_prompts(self) -> None:
        self._points.clear()
        self._boxes.clear()
        self._text = ""

    def clear_box_prompts(self) -> None:
        self._boxes.clear()

    def add_point_prompt(self, point: tuple[float, float], label: str) -> None:
        self._points.append([*point, label])

    def add_box_prompt(
        self, box: tuple[float, float, float, float], label: str | None = None
    ) -> None:
        self._boxes.append([*box, label or "pos"])
        del self._boxes[: -self.max_box_prompts]

    def set_current_image(self, image_path: str) -> None:
        self._current_image_path = image_path

    def set_text_prompt(self, prompt: str) -> None:
        self._text = prompt

    def prompt_snapshot(self) -> dict[str, Any]:
        return {
            "points": [list(point) for point in self._points],
            "boxes": [list(box) for box in self._boxes],
            "text": self._text,
        }

    def predict(self) -> Any:
        raise RuntimeError("Process inference must be submitted asynchronously")

    def get_prediction_outputs(self, prediction: Any) -> dict[str, np.ndarray]:
        raise RuntimeError("Process inference must be submitted asynchronously")
