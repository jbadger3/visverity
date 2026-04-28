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
            import onnxruntime as ort  # type: ignore[import-not-found]
        except Exception as exc:
            raise RuntimeError("Unable to import ONNX Runtime") from exc

        available_providers = set(ort.get_available_providers())
        preferred_providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        configured_providers = [provider for provider in preferred_providers if provider in available_providers]
        if not configured_providers:
            configured_providers = ["CPUExecutionProvider"]

        try:
            self.model = ort.InferenceSession(str(self.checkpoint_path), providers=configured_providers)
        except Exception as exc:
            if configured_providers != ["CPUExecutionProvider"]:
                try:
                    self.model = ort.InferenceSession(
                        str(self.checkpoint_path),
                        providers=["CPUExecutionProvider"],
                    )
                except Exception as cpu_exc:
                    self.model = None
                    raise RuntimeError(
                        "Failed to initialize ONNX model "
                        f"with checkpoint '{self.checkpoint_path}'. "
                        f"CUDA attempt failed: {exc}; CPU fallback failed: {cpu_exc}"
                    ) from cpu_exc
            else:
                self.model = None
                raise RuntimeError(
                    "Failed to initialize ONNX model "
                    f"with checkpoint '{self.checkpoint_path}': {exc}"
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

    @staticmethod
    def _prepare_image_input(image: Any, expected_rank: int | None) -> np.ndarray:
        image_array = np.asarray(image)
        if image_array.ndim != 3 or image_array.shape[2] != 3:
            raise RuntimeError("Expected image input with shape [H, W, 3]")

        float_image = image_array.astype(np.float32, copy=False)
        if np.max(float_image) > 1.0:
            float_image = float_image / 255.0

        if expected_rank == 4:
            # Convert RGB HWC image to NCHW batch format.
            return np.expand_dims(np.transpose(float_image, (2, 0, 1)), axis=0)

        return float_image

    def _build_onnx_inputs(self) -> dict[str, np.ndarray]:
        if self.model is None:
            raise RuntimeError("ONNX model has not been initialized")

        session = self.model
        input_tensors: dict[str, np.ndarray] = {}

        image_array = np.asarray(self.current_image)
        image_height, image_width = image_array.shape[:2]

        for input_meta in session.get_inputs():
            input_name = input_meta.name
            lowered_name = input_name.lower()
            shape = input_meta.shape
            expected_rank = len(shape) if isinstance(shape, (list, tuple)) else None

            if "image" in lowered_name or "pixel" in lowered_name:
                input_tensors[input_name] = self._prepare_image_input(self.current_image, expected_rank)
                continue

            if "point" in lowered_name and ("coord" in lowered_name or lowered_name.endswith("points")):
                if not self.point_prompts:
                    continue
                point_coords = np.asarray(self.point_prompts, dtype=np.float32)
                if expected_rank == 3:
                    point_coords = np.expand_dims(point_coords, axis=0)
                input_tensors[input_name] = point_coords
                continue

            if "point" in lowered_name and "label" in lowered_name:
                if not self.point_prompts:
                    continue
                point_labels = np.asarray(
                    [1 if label == "pos" else 0 for label in self.point_prompt_labels],
                    dtype=np.int64,
                )
                if expected_rank == 2:
                    point_labels = np.expand_dims(point_labels, axis=0)
                input_tensors[input_name] = point_labels
                continue

            if "box" in lowered_name:
                if not self.box_prompts:
                    continue
                box = np.asarray(self.box_prompts[-1], dtype=np.float32)
                if expected_rank == 2:
                    box = np.expand_dims(box, axis=0)
                elif expected_rank == 3:
                    box = np.expand_dims(box, axis=(0, 1))
                input_tensors[input_name] = box
                continue

            if "orig_im_size" in lowered_name or "original_size" in lowered_name:
                original_size = np.asarray([image_height, image_width], dtype=np.float32)
                if expected_rank == 2:
                    original_size = np.expand_dims(original_size, axis=0)
                input_tensors[input_name] = original_size

        missing_required_inputs = [
            input_meta.name
            for input_meta in session.get_inputs()
            if input_meta.name not in input_tensors
        ]
        if missing_required_inputs:
            raise RuntimeError(
                "Unable to prepare ONNX model inputs. Missing required tensors: "
                + ", ".join(missing_required_inputs)
            )

        return input_tensors

    def perform_inference(self) -> Any:
        if self.model is None:
            raise RuntimeError("ONNX model has not been initialized")

        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        if not self.point_prompts and not self.box_prompts:
            raise ValueError("At least one point or box prompt is required for inference")

        inputs = self._build_onnx_inputs()
        session_outputs = self.model.run(None, inputs)
        output_names = [output_meta.name for output_meta in self.model.get_outputs()]

        output_by_name = {
            name: session_outputs[index]
            for index, name in enumerate(output_names)
            if index < len(session_outputs)
        }

        masks = (
            output_by_name.get("masks")
            or output_by_name.get("low_res_masks")
            or (session_outputs[0] if session_outputs else None)
        )
        scores = (
            output_by_name.get("scores")
            or output_by_name.get("iou_predictions")
            or (session_outputs[1] if len(session_outputs) > 1 else None)
        )

        return {
            "masks": masks,
            "scores": scores,
            "outputs": output_by_name,
        }
