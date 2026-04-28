from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np


PointPrompt = tuple[float, float]
BoxPrompt = tuple[float, float, float, float]
PointLabel = str


class SAM2Controller:
    def __init__(self, config: str, checkpoint_path: Path) -> None:
        self.config = config
        self.checkpoint_path = checkpoint_path
        self.model: Any | None = None
        self.current_image: Any | None = None
        self.point_prompts: list[PointPrompt] = []
        self.point_prompt_labels: list[PointLabel] = []
        self.box_prompts: list[BoxPrompt] = []

    def set_model(self, config: str, checkpoint_path: Path) -> bool | None:
        if self.config == config and self.checkpoint_path == checkpoint_path:
            return None

        self.config = config
        self.checkpoint_path = checkpoint_path
        return self.init_model()

    def init_model(self) -> bool:
        try:
            from sam2.build_sam import build_sam2  # type: ignore[import-not-found]
            from sam2.sam2_image_predictor import SAM2ImagePredictor
        except Exception as exc:
            raise RuntimeError("Unable to import SAM2 model builder") from exc

        try:
            self.model = SAM2ImagePredictor(build_sam2(self.config, str(self.checkpoint_path)))
        except Exception as exc:
            self.model = None
            raise RuntimeError(
                "Failed to initialize SAM2 model "
                f"with config '{self.config}' and checkpoint '{self.checkpoint_path}': {exc}"
            ) from exc

        return self.model is not None

    def add_point_prompt(self, point: PointPrompt, label: PointLabel) -> None:
        normalized_label = label.strip().lower()
        if normalized_label not in {"pos", "neg"}:
            raise ValueError("Point prompt label must be 'pos' or 'neg'")

        self.point_prompts.append(point)
        self.point_prompt_labels.append(normalized_label)

    def clear_point_prompts(self) -> None:
        self.point_prompts.clear()
        self.point_prompt_labels.clear()

    def add_box_prompt(self, box: BoxPrompt) -> None:
        self.box_prompts.append(box)

    def clear_box_prompts(self) -> None:
        self.box_prompts.clear()

    def clear_prompts(self) -> None:
        self.clear_point_prompts()
        self.clear_box_prompts()

    def set_current_image(self, image: Any) -> None:
        self.current_image = image
        if self.model is None:
            return

        set_image = getattr(self.model, "set_image", None)
        if callable(set_image):
            set_image(image)

    def perform_inference(self) -> Any:
        if self.model is None:
            raise RuntimeError("SAM2 model has not been initialized")

        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        if not self.point_prompts and not self.box_prompts:
            raise ValueError("At least one point or box prompt is required for inference")

        if callable(getattr(self.model, "set_image", None)):
            self.model.set_image(self.current_image)

        predict = getattr(self.model, "predict", None)
        if not callable(predict):
            raise RuntimeError("SAM2 model does not expose a predict method")

        point_coords = None
        point_labels = None
        if self.point_prompts:
            point_coords = np.asarray(self.point_prompts, dtype=np.float32)
            point_labels = np.asarray(
                [1 if label == "pos" else 0 for label in self.point_prompt_labels],
                dtype=np.int32,
            )

        box = None
        if self.box_prompts:
            box = np.asarray(self.box_prompts[-1], dtype=np.float32)

        return predict(
            point_coords=point_coords,
            point_labels=point_labels,
            box=box,
        )
