from __future__ import annotations

import gc
import logging
from visverity.app_support import performance_trace as perf
from pathlib import Path
from typing import Any

import numpy as np

from visverity.app_support.runtime.onnx_runtime import (
    create_onnx_session,
    preload_onnx_runtime_libraries,
    select_onnx_providers,
)
from visverity.sam.sam_controller import SamController

PointPrompt = tuple[float, float]
BoxPrompt = tuple[float, float, float, float]
PointLabel = str

_logger = logging.getLogger(__name__)


def _describe_debug_value(name: str, value: Any) -> str:
    if value is None:
        return f"{name}=None"
    if isinstance(value, np.ndarray):
        return f"{name}=ndarray shape={value.shape} dtype={value.dtype}"
    if isinstance(value, dict):
        preview_keys = list(value.keys())[:6]
        return f"{name}=dict len={len(value)} keys={preview_keys}"
    if isinstance(value, (list, tuple)):
        return f"{name}={type(value).__name__} len={len(value)}"

    shape = getattr(value, "shape", None)
    dtype = getattr(value, "dtype", None)
    if shape is not None or dtype is not None:
        return f"{name}={type(value).__name__} shape={shape} dtype={dtype}"

    return f"{name}={type(value).__name__} value={value!r}"


def _describe_array_min_max(name: str, value: Any) -> str:
    try:
        array = np.asarray(value)
    except Exception:
        return f"{name}_min_max=unavailable"

    if array.size == 0:
        return f"{name}_min_max=empty"

    return (
        f"{name}_min={float(np.min(array)):.6f} {name}_max={float(np.max(array)):.6f}"
    )


def _looks_like_mask_tensor(value: Any) -> bool:
    try:
        array = np.asarray(value)
    except Exception:
        return False
    return array.ndim >= 3


def _looks_like_score_tensor(value: Any) -> bool:
    try:
        array = np.asarray(value)
    except Exception:
        return False
    return array.ndim <= 2


class SAM2Controller(SamController):
    max_box_prompts: int = 1

    _IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    _IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

    def __init__(
        self,
        config: str,
        encoder_checkpoint_path: Path,
        decoder_checkpoint_path: Path,
        *,
        runtime_path: Path | None = None,
    ) -> None:
        self.config = config
        self.encoder_checkpoint_path = encoder_checkpoint_path
        self.decoder_checkpoint_path = decoder_checkpoint_path
        self.runtime_path = runtime_path
        self.encoder_model: Any | None = None
        self.decoder_model: Any | None = None
        # Backward-compatible alias used by app-level readiness checks.
        self.model: Any | None = None
        self.current_image: np.ndarray | None = None
        self._current_image_path: str | None = None
        self._encoder_outputs: dict[str, np.ndarray] | None = None
        self.point_prompts: list[PointPrompt] = []
        self.point_prompt_labels: list[PointLabel] = []
        self.box_prompts: list[BoxPrompt] = []

    @property
    def current_image_path(self) -> str | None:
        return self._current_image_path

    def set_model(
        self,
        config: str,
        encoder_checkpoint_path: Path,
        decoder_checkpoint_path: Path,
    ) -> bool | None:
        if (
            self.config == config
            and self.encoder_checkpoint_path == encoder_checkpoint_path
            and self.decoder_checkpoint_path == decoder_checkpoint_path
        ):
            return None

        self.config = config
        self.encoder_checkpoint_path = encoder_checkpoint_path
        self.decoder_checkpoint_path = decoder_checkpoint_path
        return self.init_model()

    def init_model(self) -> bool:
        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
        except Exception as exc:
            raise RuntimeError(f"Unable to import ONNX Runtime: {exc}") from exc

        configured_providers = select_onnx_providers(ort)

        def _create_session(checkpoint_path: Path, checkpoint_label: str) -> Any:
            try:
                if "CUDAExecutionProvider" in configured_providers:
                    preload_onnx_runtime_libraries(ort, self.runtime_path)
                return create_onnx_session(
                    ort,
                    checkpoint_path,
                    configured_providers,
                    label=f"SAM2 {checkpoint_label}",
                    coreml_model_format="MLProgram",
                    coreml_compute_units="CPUAndGPU",
                )
            except Exception as exc:
                if configured_providers != ["CPUExecutionProvider"]:
                    _logger.warning(
                        "SAM2 accelerated session initialization failed; retrying on CPU",
                        exc_info=True,
                    )
                    try:
                        return create_onnx_session(
                            ort,
                            checkpoint_path,
                            ["CPUExecutionProvider"],
                            label=f"SAM2 {checkpoint_label}",
                        )
                    except Exception as cpu_exc:
                        raise RuntimeError(
                            "Failed to initialize ONNX model "
                            f"for {checkpoint_label} with checkpoint '{checkpoint_path}'. "
                            f"Accelerated attempt failed: {exc}; CPU fallback failed: {cpu_exc}"
                        ) from cpu_exc

                raise RuntimeError(
                    "Failed to initialize ONNX model "
                    f"for {checkpoint_label} with checkpoint '{checkpoint_path}': {exc}"
                ) from exc

        try:
            self.encoder_model = _create_session(
                self.encoder_checkpoint_path, "encoder"
            )
            self.decoder_model = _create_session(
                self.decoder_checkpoint_path, "decoder"
            )
            if perf.enabled():
                for label, session in (
                    ("image_encoder", self.encoder_model),
                    ("decoder", self.decoder_model),
                ):
                    if session is not None:
                        perf.event(
                            "sam.providers",
                            stage=label,
                            providers=",".join(session.get_providers()),
                        )
            self.model = self.decoder_model
            self._encoder_outputs = None
        except Exception:
            self.encoder_model = None
            self.decoder_model = None
            self.model = None
            self._encoder_outputs = None
            raise

        return self.encoder_model is not None and self.decoder_model is not None

    @staticmethod
    def _release_ort_session(session: Any, *, label: str) -> None:
        if session is None:
            return
        close_fn = getattr(session, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:
                _logger.warning(
                    "SAM2 session close failed",
                    exc_info=True,
                    extra={"fields": {"session": label}},
                )

    def teardown(self) -> None:
        """Best-effort release of ORT sessions and cached arrays."""
        self._release_ort_session(self.encoder_model, label="encoder")
        self._release_ort_session(self.decoder_model, label="decoder")

        self.encoder_model = None
        self.decoder_model = None
        self.model = None

        self.current_image = None
        self._current_image_path = None
        self._encoder_outputs = None
        self.clear_prompts()

        # Ensure C++-backed session objects are promptly collected.
        gc.collect()

    def add_point_prompt(self, point: PointPrompt, label: PointLabel) -> None:
        normalized_label = label.strip().lower()
        if normalized_label not in {"pos", "neg"}:
            raise ValueError("Point prompt label must be 'pos' or 'neg'")

        self.point_prompts.append(point)
        self.point_prompt_labels.append(normalized_label)

    def clear_point_prompts(self) -> None:
        self.point_prompts.clear()
        self.point_prompt_labels.clear()

    def add_box_prompt(self, box: BoxPrompt, label: str | None = None) -> None:
        # SAM2 does not support positive/negative box labels in this ONNX path.
        del label
        self.clear_box_prompts()
        self.box_prompts.append(box)

    def clear_box_prompts(self) -> None:
        self.box_prompts.clear()

    def clear_prompts(self) -> None:
        self.clear_point_prompts()
        self.clear_box_prompts()

    def set_text_prompt(self, prompt: str) -> None:
        # SAM2 ONNX runtime path currently ignores text prompts.
        del prompt

    def set_current_image(self, image_path: str) -> None:
        if self._current_image_path == image_path:
            return
        self._current_image_path = image_path

        with perf.span("sam.image_load"):
            self.current_image = self.load_image_from_path(image_path)
        self._encoder_outputs = None
        self._original_image_height: int = 0
        self._original_image_width: int = 0
        self._preprocess_scale: float = 1.0
        self._preprocess_pad_x: int = 0
        self._preprocess_pad_y: int = 0
        self._preprocess_resized_height: int = 0
        self._preprocess_resized_width: int = 0

        if self.encoder_model is not None:
            self._encoder_outputs = self._run_encoder()

    # SAM2 encoder expects images resized to this square side length.
    _ENCODER_IMAGE_SIZE: int = 1024

    @perf.timed("sam2.image_encoder")
    def _run_encoder(self) -> dict[str, np.ndarray]:
        if self.encoder_model is None:
            raise RuntimeError("Encoder ONNX model has not been initialized")
        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        image_array = np.asarray(self.current_image)
        _logger.debug(_describe_debug_value("current_image", image_array))
        if image_array.ndim != 3 or image_array.shape[2] != 3:
            raise RuntimeError("Expected image input with shape [H, W, 3]")

        self._original_image_height = image_array.shape[0]
        self._original_image_width = image_array.shape[1]
        orig_h = self._original_image_height
        orig_w = self._original_image_width
        perf.event("sam2.image_dimensions", width=orig_w, height=orig_h)

        encoder_size = self._ENCODER_IMAGE_SIZE
        scale = min(encoder_size / float(orig_w), encoder_size / float(orig_h))
        resized_w = max(1, min(encoder_size, int(round(orig_w * scale))))
        resized_h = max(1, min(encoder_size, int(round(orig_h * scale))))
        pad_x = (encoder_size - resized_w) // 2
        pad_y = (encoder_size - resized_h) // 2
        self._preprocess_scale = scale
        self._preprocess_pad_x = pad_x
        self._preprocess_pad_y = pad_y
        self._preprocess_resized_width = resized_w
        self._preprocess_resized_height = resized_h
        _logger.debug(
            "preprocess_transform "
            f"orig=({orig_w},{orig_h}) resized=({resized_w},{resized_h}) "
            f"pad=({pad_x},{pad_y}) scale={scale:.6f}"
        )

        # Resize with aspect-ratio preservation and letterbox pad to encoder square.
        try:
            from PIL import Image as _PILImage  # type: ignore[import-not-found]

            pil_img = _PILImage.fromarray(image_array.astype(np.uint8))
            resampling: Any = getattr(_PILImage, "Resampling", _PILImage)
            pil_img = pil_img.resize((resized_w, resized_h), resampling.BILINEAR)
            resized = np.asarray(pil_img, dtype=np.float32)
        except ImportError:
            # Fallback: nearest-neighbour resize via numpy slicing.
            h_idx = (
                np.linspace(0, image_array.shape[0] - 1, resized_h)
                .round()
                .astype(np.int32)
            )
            w_idx = (
                np.linspace(0, image_array.shape[1] - 1, resized_w)
                .round()
                .astype(np.int32)
            )
            resized = image_array[np.ix_(h_idx, w_idx)].astype(np.float32)

        letterboxed = np.zeros((encoder_size, encoder_size, 3), dtype=np.float32)
        letterboxed[pad_y : pad_y + resized_h, pad_x : pad_x + resized_w] = resized

        # Normalize using ImageNet mean/std and convert HWC -> NCHW [1, 3, H, W].
        letterboxed /= 255.0
        letterboxed = (letterboxed - self._IMAGENET_MEAN) / self._IMAGENET_STD
        encoder_input = np.expand_dims(np.transpose(letterboxed, (2, 0, 1)), axis=0)
        _logger.debug(_describe_debug_value("encoder_input", encoder_input))

        try:
            with perf.span("sam2.image_encoder_onnx"):
                encoder_outputs_raw = self.encoder_model.run(
                    None, {"image": encoder_input}
                )
        except Exception as exc:
            _logger.debug(
                f"_run_encoder ONNX Runtime exception {type(exc).__name__}: {exc}"
            )
            raise RuntimeError(
                "SAM2 encoder inference failed while running ONNX Runtime.\n"
                f"checkpoint={self.encoder_checkpoint_path}\n"
                f"error={type(exc).__name__}: {exc}"
            ) from exc
        encoder_output_names = [
            output_meta.name for output_meta in self.encoder_model.get_outputs()
        ]
        encoder_outputs = {
            name: encoder_outputs_raw[index]
            for index, name in enumerate(encoder_output_names)
            if index < len(encoder_outputs_raw)
        }
        _logger.debug(
            "encoder_outputs "
            + ", ".join(
                _describe_debug_value(name, value)
                for name, value in encoder_outputs.items()
            )
        )
        return encoder_outputs

    @staticmethod
    def _normalized_name(name: str) -> str:
        return "".join(ch for ch in name.lower() if ch.isalnum())

    @staticmethod
    def _probe_single_onnx_file(model_path: Path) -> dict[str, Any]:
        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
        except Exception as exc:
            raise RuntimeError("Unable to import ONNX Runtime") from exc

        configured_providers = select_onnx_providers(ort)
        try:
            session = create_onnx_session(
                ort, model_path, configured_providers, label="SAM2 metadata probe"
            )
        except Exception:
            if configured_providers == ["CPUExecutionProvider"]:
                raise
            _logger.warning(
                "SAM2 accelerated probe failed; retrying on CPU", exc_info=True
            )
            configured_providers = ["CPUExecutionProvider"]
            session = create_onnx_session(
                ort, model_path, configured_providers, label="SAM2 metadata probe"
            )
        model_meta = session.get_modelmeta()

        return {
            "path": str(model_path),
            "providers": configured_providers,
            "inputs": [
                {
                    "name": input_meta.name,
                    "shape": input_meta.shape,
                    "type": input_meta.type,
                }
                for input_meta in session.get_inputs()
            ],
            "outputs": [
                {
                    "name": output_meta.name,
                    "shape": output_meta.shape,
                    "type": output_meta.type,
                }
                for output_meta in session.get_outputs()
            ],
            "metadata": {
                "producer_name": model_meta.producer_name,
                "graph_name": model_meta.graph_name,
                "domain": model_meta.domain,
                "description": model_meta.description,
                "graph_description": model_meta.graph_description,
                "version": model_meta.version,
                "custom_metadata_map": dict(model_meta.custom_metadata_map or {}),
            },
        }

    @classmethod
    def probe_model_pair(
        cls,
        encoder_checkpoint_path: Path,
        decoder_checkpoint_path: Path,
    ) -> dict[str, Any]:
        encoder_info = cls._probe_single_onnx_file(encoder_checkpoint_path)
        decoder_info = cls._probe_single_onnx_file(decoder_checkpoint_path)

        encoder_output_names = {
            cls._normalized_name(str(item.get("name", ""))): str(item.get("name", ""))
            for item in encoder_info.get("outputs", [])
        }
        decoder_input_names = {
            cls._normalized_name(str(item.get("name", ""))): str(item.get("name", ""))
            for item in decoder_info.get("inputs", [])
        }
        matched_keys = sorted(set(encoder_output_names) & set(decoder_input_names))
        suggested_mapping = {
            decoder_input_names[key]: encoder_output_names[key]
            for key in matched_keys
            if key
        }

        return {
            "encoder": encoder_info,
            "decoder": decoder_info,
            "suggested_encoder_to_decoder_mapping": suggested_mapping,
        }

    def _build_decoder_inputs(
        self, encoder_outputs: dict[str, np.ndarray]
    ) -> dict[str, np.ndarray]:
        if self.decoder_model is None:
            raise RuntimeError("Decoder ONNX model has not been initialized")

        scale = self._preprocess_scale if self._preprocess_scale > 0 else 1.0
        pad_x = float(self._preprocess_pad_x)
        pad_y = float(self._preprocess_pad_y)

        # Build a flat list of (x, y, label_float) for all prompts.
        # Point prompts: pos=1.0, neg=0.0
        # Box prompts: encoded as two corner points with labels 2.0 (top-left) and 3.0 (bottom-right)
        all_coords: list[list[float]] = []
        all_labels: list[float] = []

        for (px, py), label in zip(self.point_prompts, self.point_prompt_labels):
            all_coords.append([px * scale + pad_x, py * scale + pad_y])
            all_labels.append(1.0 if label == "pos" else 0.0)

        if self.box_prompts:
            x0, y0, x1, y1 = self.box_prompts[-1]
            all_coords.append([x0 * scale + pad_x, y0 * scale + pad_y])
            all_labels.append(2.0)  # SAM2 top-left corner label
            all_coords.append([x1 * scale + pad_x, y1 * scale + pad_y])
            all_labels.append(3.0)  # SAM2 bottom-right corner label

        # point_coords: [1, num_points, 2]  float32
        # point_labels: [1, num_points]     float32  (NOT int64 — SAM2 decoder expects float)
        point_coords = np.array(all_coords, dtype=np.float32).reshape(1, -1, 2)
        point_labels = np.array(all_labels, dtype=np.float32).reshape(1, -1)

        # No prior mask — supply zeros so the decoder skips the mask branch.
        mask_input = np.zeros((1, 1, 256, 256), dtype=np.float32)
        has_mask_input = np.zeros((1,), dtype=np.float32)

        decoder_inputs = {
            "image_embed": encoder_outputs["image_embed"],
            "high_res_feats_0": encoder_outputs["high_res_feats_0"],
            "high_res_feats_1": encoder_outputs["high_res_feats_1"],
            "point_coords": point_coords,
            "point_labels": point_labels,
            "mask_input": mask_input,
            "has_mask_input": has_mask_input,
        }
        _logger.debug(
            "decoder_inputs "
            f"point_count={point_coords.shape[1]} box_count={len(self.box_prompts)} "
            + ", ".join(
                _describe_debug_value(name, value)
                for name, value in decoder_inputs.items()
            )
        )
        return decoder_inputs

    def _select_decoder_output(
        self,
        output_by_name: dict[str, Any],
        session_outputs: list[Any] | tuple[Any, ...],
        exact_names: tuple[str, ...],
        fuzzy_tokens: tuple[str, ...],
        predicate: Any,
        fallback_index: int | None = None,
    ) -> Any:
        for name in exact_names:
            value = output_by_name.get(name)
            if value is not None and predicate(value):
                _logger.debug(f"_select_decoder_output exact name={name!r}")
                return value

        normalized_items = [
            (name, self._normalized_name(name), value)
            for name, value in output_by_name.items()
        ]
        for name, normalized_name, value in normalized_items:
            if any(token in normalized_name for token in fuzzy_tokens) and predicate(
                value
            ):
                _logger.debug(f"_select_decoder_output fuzzy name={name!r}")
                return value

        for name, _normalized_name, value in normalized_items:
            if predicate(value):
                _logger.debug(f"_select_decoder_output shape fallback name={name!r}")
                return value

        if fallback_index is not None and len(session_outputs) > fallback_index:
            value = session_outputs[fallback_index]
            if predicate(value):
                _logger.debug(
                    f"_select_decoder_output positional fallback index={fallback_index}"
                )
                return value

        _logger.debug(
            "_select_decoder_output no match "
            f"exact_names={exact_names!r} fuzzy_tokens={fuzzy_tokens!r}"
        )
        return None

    def predict(self) -> Any:
        if self.decoder_model is None:
            raise RuntimeError("Decoder ONNX model has not been initialized")

        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        if not self.point_prompts and not self.box_prompts:
            raise ValueError(
                "At least one point or box prompt is required for inference"
            )

        try:
            _logger.debug(
                "predict start "
                f"points={len(self.point_prompts)} point_labels={self.point_prompt_labels!r} "
                f"boxes={len(self.box_prompts)}"
            )
            encoder_outputs = self._encoder_outputs
            if encoder_outputs is None:
                encoder_outputs = self._run_encoder()
                self._encoder_outputs = encoder_outputs
            inputs = self._build_decoder_inputs(encoder_outputs)
            with perf.span("sam2.decoder_onnx"):
                session_outputs = self.decoder_model.run(None, inputs)
            _logger.debug(_describe_debug_value("session_outputs", session_outputs))
            output_names = [
                output_meta.name for output_meta in self.decoder_model.get_outputs()
            ]
            _logger.debug(f"decoder_output_names={output_names!r}")

            output_by_name = {
                name: session_outputs[index]
                for index, name in enumerate(output_names)
                if index < len(session_outputs)
            }
            _logger.debug(
                "output_by_name "
                + ", ".join(
                    _describe_debug_value(name, value)
                    for name, value in output_by_name.items()
                )
            )

            # masks: float logits [1, num_candidates, H, W] — H/W may be 1024 or original size.
            # iou_predictions: [1, num_candidates] float32 — pick candidate with highest score.
            masks_raw = self._select_decoder_output(
                output_by_name=output_by_name,
                session_outputs=session_outputs,
                exact_names=("masks", "mask", "low_res_masks"),
                fuzzy_tokens=("mask",),
                predicate=_looks_like_mask_tensor,
                fallback_index=0,
            )

            scores = self._select_decoder_output(
                output_by_name=output_by_name,
                session_outputs=session_outputs,
                exact_names=(
                    "iou_predictions",
                    "iou_prediction",
                    "scores",
                    "object_scores",
                ),
                fuzzy_tokens=("iou", "score"),
                predicate=_looks_like_score_tensor,
                fallback_index=1,
            )

            _logger.debug(_describe_debug_value("masks_raw", masks_raw))
            if masks_raw is not None and _logger.isEnabledFor(logging.DEBUG):
                _logger.debug(_describe_array_min_max("masks_raw", masks_raw))
            _logger.debug(_describe_debug_value("scores", scores))

            masks_raw = np.asarray(masks_raw) if masks_raw is not None else None
            if isinstance(masks_raw, np.ndarray) and masks_raw.ndim == 4:
                with perf.span("sam2.mask_morphology"):
                    masks_raw = self._postprocess_mask_logits(masks_raw)

            _logger.debug(_describe_debug_value("masks_processed", masks_raw))
            # Resize mask logits back to original image dimensions if needed.
            with perf.span("sam2.mask_resize"):
                masks = self._resize_masks_to_original(masks_raw)
            masks_array: Any = masks
            if masks_array is not None:
                masks_array = np.asarray(masks_array)
                # Convert [batch, candidates, H, W] to [candidates, H, W].
                if masks_array.ndim == 4 and masks_array.shape[0] >= 1:
                    masks_array = masks_array[0]

            scores_array: Any = scores
            if scores_array is not None:
                scores_array = np.asarray(scores_array).reshape(-1)

            return {
                "masks": masks_array,
                "scores": scores_array,
                "outputs": output_by_name,
            }
        except Exception:
            raise

    def get_prediction_outputs(self, prediction: Any) -> dict[str, np.ndarray]:
        masks, scores = self.extract_masks_from_prediction(prediction)
        outputs = {
            "masks": np.asarray(
                masks if masks is not None else np.empty((0, 1, 1), dtype=np.uint8)
            ),
            "scores": np.asarray(
                scores if scores is not None else np.empty((0,), dtype=np.float32)
            ),
        }
        raw_outputs = (
            prediction.get("outputs", {}) if isinstance(prediction, dict) else {}
        )
        if isinstance(raw_outputs, dict):
            outputs.update(
                {
                    f"decoder:{name}": np.asarray(value)
                    for name, value in raw_outputs.items()
                    if isinstance(value, np.ndarray)
                }
            )
        return outputs

    def extract_masks_from_prediction(
        self, prediction: Any
    ) -> tuple[np.ndarray | None, np.ndarray | None]:
        """Extract preview masks and optional scores from a SAM2 prediction payload."""
        masks: Any = None
        scores: Any = None

        _logger.debug(_describe_debug_value("prediction", prediction))

        if isinstance(prediction, dict):
            masks = prediction.get("masks")
            scores = prediction.get("scores")
            if scores is None:
                scores = prediction.get("iou_predictions")
        elif isinstance(prediction, (tuple, list)) and prediction:
            masks = prediction[0]
            if len(prediction) > 1:
                scores = prediction[1]
        else:
            masks = prediction

        if masks is None:
            _logger.debug("extract_masks_from_prediction masks=None")
            return (None, None)

        masks_array = np.asarray(masks)
        _logger.debug(_describe_debug_value("masks_array", masks_array))
        if masks_array.ndim == 4 and masks_array.shape[1] == 1:
            masks_array = masks_array[:, 0]
            _logger.debug(
                _describe_debug_value("masks_array_channel_squeezed", masks_array)
            )
        if masks_array.ndim == 2:
            masks_array = masks_array.reshape(
                1, masks_array.shape[0], masks_array.shape[1]
            )
            _logger.debug(
                _describe_debug_value("masks_array_single_expanded", masks_array)
            )
        if masks_array.ndim != 3:
            _logger.debug(
                f"extract_masks_from_prediction unsupported_ndim={masks_array.ndim}"
            )
            return (None, None)

        masks_result = np.array(masks_array > 0, dtype=np.uint8, copy=True)
        score_array: np.ndarray | None = None
        if scores is not None:
            score_array = np.asarray(scores).reshape(-1)
            _logger.debug(_describe_debug_value("score_array", score_array))
            if score_array.size >= masks_result.shape[0]:
                score_array = score_array[: masks_result.shape[0]]
            elif score_array.size == 0:
                score_array = None
            else:
                # Keep score alignment strict; partial score vectors are ignored.
                score_array = None

        _logger.debug(_describe_debug_value("masks_result", masks_result))
        return (masks_result, score_array)

    def _resize_masks_to_original(self, masks_raw: Any) -> Any:
        if masks_raw is None:
            _logger.debug("_resize_masks_to_original masks_raw=None")
            return None
        if self._original_image_height == 0 or self._original_image_width == 0:
            _logger.debug(
                "_resize_masks_to_original original_size_unset "
                f"height={self._original_image_height} width={self._original_image_width}"
            )
            return masks_raw

        masks_array = np.asarray(masks_raw)
        _logger.debug(_describe_debug_value("masks_array", masks_array))
        # Expected shape: [batch, candidates, H, W]
        if masks_array.ndim != 4:
            _logger.debug(f"_resize_masks_to_original bypass ndim={masks_array.ndim}")
            return masks_raw

        out_h = self._original_image_height
        out_w = self._original_image_width
        mask_h = masks_array.shape[2]
        mask_w = masks_array.shape[3]

        if mask_h == out_h and mask_w == out_w:
            _logger.debug("_resize_masks_to_original bypass already_original_size")
            return masks_array

        # Undo letterbox padding in mask space before resizing back to original image size.
        encoder_size = float(self._ENCODER_IMAGE_SIZE)
        pad_x = float(self._preprocess_pad_x)
        pad_y = float(self._preprocess_pad_y)
        resized_w = float(self._preprocess_resized_width)
        resized_h = float(self._preprocess_resized_height)
        if resized_w <= 0 or resized_h <= 0:
            resized_w = encoder_size
            resized_h = encoder_size

        scale_to_mask_x = mask_w / encoder_size
        scale_to_mask_y = mask_h / encoder_size
        crop_left = int(round(pad_x * scale_to_mask_x))
        crop_top = int(round(pad_y * scale_to_mask_y))
        crop_right = int(round((pad_x + resized_w) * scale_to_mask_x))
        crop_bottom = int(round((pad_y + resized_h) * scale_to_mask_y))
        crop_left = max(0, min(mask_w - 1, crop_left))
        crop_top = max(0, min(mask_h - 1, crop_top))
        crop_right = max(crop_left + 1, min(mask_w, crop_right))
        crop_bottom = max(crop_top + 1, min(mask_h, crop_bottom))
        masks_cropped = masks_array[:, :, crop_top:crop_bottom, crop_left:crop_right]
        _logger.debug(
            "_resize_masks_to_original crop "
            f"mask_shape=({mask_h},{mask_w}) crop=({crop_left},{crop_top})-({crop_right},{crop_bottom}) "
            f"cropped_shape={masks_cropped.shape}"
        )

        # Resize each mask candidate back to original image dimensions.
        try:
            from PIL import Image as _PILImage  # type: ignore[import-not-found]

            batch, candidates = masks_cropped.shape[:2]
            crop_h = masks_cropped.shape[2]
            crop_w = masks_cropped.shape[3]
            resampling: Any = getattr(_PILImage, "Resampling", _PILImage)
            _logger.debug(
                "_resize_masks_to_original resample filter=BILINEAR "
                f"from=({crop_w},{crop_h}) to=({out_w},{out_h})"
            )
            resized = np.empty((batch, candidates, out_h, out_w), dtype=np.float32)
            for b in range(batch):
                for c in range(candidates):
                    pil_mask = _PILImage.fromarray(
                        masks_cropped[b, c].astype(np.float32), mode="F"
                    )
                    pil_mask = pil_mask.resize((out_w, out_h), resampling.BILINEAR)
                    resized[b, c] = np.asarray(pil_mask)
            return resized
        except ImportError:
            # Nearest-neighbour fallback without PIL.
            crop_h = masks_cropped.shape[2]
            crop_w = masks_cropped.shape[3]
            h_idx = np.linspace(0, crop_h - 1, out_h).round().astype(np.int32)
            w_idx = np.linspace(0, crop_w - 1, out_w).round().astype(np.int32)
            h_idx_grid, w_idx_grid = np.ix_(h_idx, w_idx)
            return masks_cropped[:, :, h_idx_grid, w_idx_grid]

    # Logit value used to decide foreground vs background (matches SAM2 default).
    _MASK_THRESHOLD: float = 0.0
    # Boost applied to logits when filling holes or removing sprinkles.
    _POSTPROCESS_LOGIT_BOOST: float = 10.0
    # Morphology kernel size for opening+closing.  Keep fixed at 3 to avoid
    # over-smoothing while removing tiny artefacts.
    _POSTPROCESS_MORPH_KERNEL: int = 3

    def _postprocess_mask_logits(self, masks_array: np.ndarray) -> np.ndarray:
        """Fill small holes and remove small sprinkles from mask logits.

        Approximates the connected-components post-processing from the original
        SAM2 implementation using binary morphology (opening + closing)
        implemented via PIL MinFilter/MaxFilter. Pixels whose binary label
        flips after morphology are pushed away from the threshold
        by *_POSTPROCESS_LOGIT_BOOST* so the change survives downstream
        binarisation at any reasonable threshold.

        Args:
            masks_array: float32 logits with shape [batch, candidates, H, W].

        Returns:
            Post-processed logits, same shape and dtype.
        """
        try:
            from PIL import Image as _PILImage  # type: ignore[import-not-found]
            from PIL import ImageFilter as _PILImageFilter  # type: ignore[import-not-found]
        except ImportError:
            _logger.debug("_postprocess_mask_logits skipped: PIL unavailable")
            return masks_array

        threshold = self._MASK_THRESHOLD
        boost = self._POSTPROCESS_LOGIT_BOOST
        kernel = self._POSTPROCESS_MORPH_KERNEL
        # Kernel must be a positive odd integer.
        if kernel < 3:
            _logger.debug("_postprocess_mask_logits skipped: kernel < 3")
            return masks_array
        if kernel % 2 == 0:
            kernel += 1

        batch, candidates = masks_array.shape[:2]
        result = masks_array.copy()

        for b in range(batch):
            for c in range(candidates):
                logits = masks_array[b, c]  # [H, W]

                # Threshold to a binary image [0, 255] for morphology.
                binary_u8 = ((logits > threshold).astype(np.uint8)) * 255
                pil_binary = _PILImage.fromarray(binary_u8, mode="L")

                # Opening: erosion then dilation (remove small foreground specks).
                pil_filtered = pil_binary.filter(_PILImageFilter.MinFilter(kernel))
                pil_filtered = pil_filtered.filter(_PILImageFilter.MaxFilter(kernel))
                # Closing: dilation then erosion (fill small background holes).
                pil_filtered = pil_filtered.filter(_PILImageFilter.MaxFilter(kernel))
                pil_filtered = pil_filtered.filter(_PILImageFilter.MinFilter(kernel))

                filtered_fg = np.asarray(pil_filtered) > 127

                original_fg = logits > threshold

                # Pixels that were background but become foreground → holes.
                is_hole = (~original_fg) & filtered_fg
                # Pixels that were foreground but become background → sprinkles.
                is_sprinkle = original_fg & (~filtered_fg)

                if is_hole.any() or is_sprinkle.any():
                    _logger.debug(
                        f"_postprocess_mask_logits b={b} c={c} "
                        f"holes={int(is_hole.sum())} sprinkles={int(is_sprinkle.sum())}"
                    )
                    result[b, c] = np.where(
                        is_hole,
                        threshold + boost,
                        np.where(is_sprinkle, threshold - boost, logits),
                    )

        return result
