from __future__ import annotations

import gc
import logging
from pathlib import Path
from typing import Any

from PIL.Image import Resampling
from PIL import Image
import numpy as np

from visverity.app_support.runtime.onnx_runtime import (
    CoreMLComputeUnits,
    CoreMLModelFormat,
    create_onnx_session,
    preload_onnx_runtime_libraries,
    select_onnx_providers,
)
from visverity.sam.text_tokenizer import SimpleTokenizer
from visverity.sam.sam_controller import SamController

BoxPrompt = tuple[float, float, float, float]
BoxPromptWithLabel = tuple[BoxPrompt, str]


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


def _format_ort_tensor_info(info: Any) -> str:
    name = getattr(info, "name", "<unknown>")
    shape = getattr(info, "shape", None)
    dtype = getattr(info, "type", None)
    return f"{name} shape={shape} type={dtype}"


class SAM3Controller(SamController):
    """SAM3 runtime controller focused on model loading and session startup.

    Inference and prompt behavior are intentionally stubbed for a later pass.
    """

    max_box_prompts: int = 20

    def __init__(
        self,
        *,
        image_encoder_checkpoint_path: Path,
        image_encoder_data_path: Path | None,
        language_encoder_checkpoint_path: Path,
        language_encoder_data_path: Path | None,
        decoder_checkpoint_path: Path,
        decoder_data_path: Path | None,
        runtime_path: Path | None = None,
    ) -> None:
        self.image_encoder_checkpoint_path = image_encoder_checkpoint_path
        self.image_encoder_data_path = image_encoder_data_path
        self.language_encoder_checkpoint_path = language_encoder_checkpoint_path
        self.language_encoder_data_path = language_encoder_data_path
        self.decoder_checkpoint_path = decoder_checkpoint_path
        self.decoder_data_path = decoder_data_path
        self.runtime_path = runtime_path

        self.image_encoder_model: Any | None = None
        self.language_encoder_model: Any | None = None
        self.decoder_model: Any | None = None
        # Backward-compatible alias expected by manager readiness checks.
        self.model: Any | None = None

        self.current_image: np.ndarray | None = None
        self._current_image_path: str | None = None
        self._image_encoder_outputs: dict[str, np.ndarray] | None = None
        self._original_image_height: int = 0
        self._original_image_width: int = 0
        self._preprocess_scale: float = 1.0
        self._preprocess_pad_x: int = 0
        self._preprocess_pad_y: int = 0
        self._preprocess_resized_height: int = 0
        self._preprocess_resized_width: int = 0
        self.box_prompts: list[BoxPromptWithLabel] = []
        self.text_prompt: str = ""
        self._ENCODER_IMAGE_SIZE: int = 1008
        self._LANGUAGE_TOKEN_LENGTH: int = 32
        self._language_encoder_outputs: dict[str, np.ndarray] | None = None
        self._POSTPROCESS_CONF_THRESHOLD: float = 0.3
        self._language_tokenizer = SimpleTokenizer(
            Path(__file__).resolve().parent / "bpe_simple_vocab_16e6.txt.gz",
            context_length=self._LANGUAGE_TOKEN_LENGTH,
        )

    @property
    def current_image_path(self) -> str | None:
        """Get the current image path used for inference, if any."""
        return self._current_image_path

    def _validate_required_files(self) -> None:
        required_paths = [
            self.image_encoder_checkpoint_path,
            self.language_encoder_checkpoint_path,
            self.decoder_checkpoint_path,
        ]
        optional_companions = (
            self.image_encoder_data_path,
            self.language_encoder_data_path,
            self.decoder_data_path,
        )
        required_paths.extend(path for path in optional_companions if path is not None)
        missing = [str(path) for path in required_paths if not path.exists()]
        if missing:
            raise RuntimeError("Missing SAM3 model artifacts:\n" + "\n".join(missing))

    def init_model(self) -> bool:
        self._validate_required_files()

        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
        except Exception as exc:
            raise RuntimeError(f"Unable to import ONNX Runtime: {exc}") from exc

        configured_providers = select_onnx_providers(ort)

        def _create_session(
            checkpoint_path: Path,
            label: str,
            external_data_path: Path | None,
            coreml_model_format: CoreMLModelFormat,
            coreml_compute_units: CoreMLComputeUnits | None = None,
        ) -> Any:
            def _create_with_providers(providers: list[str]) -> Any:
                return create_onnx_session(
                    ort,
                    checkpoint_path,
                    providers,
                    label=f"SAM3 {label}",
                    external_data_path=external_data_path,
                    coreml_model_format=coreml_model_format,
                    coreml_compute_units=coreml_compute_units,
                )

            try:
                if "CUDAExecutionProvider" in configured_providers:
                    preload_onnx_runtime_libraries(ort, self.runtime_path)
                return _create_with_providers(configured_providers)
            except Exception as exc:
                if configured_providers != ["CPUExecutionProvider"]:
                    _logger.warning(
                        "SAM3 accelerated session initialization failed; retrying on CPU",
                        exc_info=True,
                    )
                    try:
                        return _create_with_providers(["CPUExecutionProvider"])
                    except Exception as cpu_exc:
                        raise RuntimeError(
                            "Failed to initialize SAM3 ONNX model "
                            f"for {label} with checkpoint '{checkpoint_path}'. "
                            f"Accelerated attempt failed: {exc}; CPU fallback failed: {cpu_exc}"
                        ) from cpu_exc
                raise RuntimeError(
                    "Failed to initialize SAM3 ONNX model "
                    f"for {label} with checkpoint '{checkpoint_path}': {exc}"
                ) from exc

        try:
            self.image_encoder_model = _create_session(
                self.image_encoder_checkpoint_path,
                "image encoder",
                self.image_encoder_data_path,
                "MLProgram",
                "CPUAndGPU",
            )
            self.language_encoder_model = _create_session(
                self.language_encoder_checkpoint_path,
                "language encoder",
                self.language_encoder_data_path,
                "MLProgram",
                "CPUOnly",
            )
            self.decoder_model = _create_session(
                self.decoder_checkpoint_path,
                "decoder",
                self.decoder_data_path,
                "MLProgram",
            )
            self.model = self.decoder_model
            self._image_encoder_outputs = None
            self._log_model_signatures()
        except Exception:
            self.image_encoder_model = None
            self.language_encoder_model = None
            self.decoder_model = None
            self.model = None
            self._image_encoder_outputs = None
            raise

        return (
            self.image_encoder_model is not None
            and self.language_encoder_model is not None
            and self.decoder_model is not None
        )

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
                    "SAM3 session close failed",
                    exc_info=True,
                    extra={"fields": {"session": label}},
                )

    def teardown(self) -> None:
        """Best-effort release of ORT sessions and cached arrays."""
        self._release_ort_session(self.image_encoder_model, label="image_encoder")
        self._release_ort_session(self.language_encoder_model, label="language_encoder")
        self._release_ort_session(self.decoder_model, label="decoder")

        self.image_encoder_model = None
        self.language_encoder_model = None
        self.decoder_model = None
        self.model = None

        self.current_image = None
        self._current_image_path = None
        self._image_encoder_outputs = None
        self._language_encoder_outputs = None
        self.clear_prompts()

        # Ensure C++-backed session objects are promptly collected.
        gc.collect()

    def clear_prompts(self) -> None:
        self.box_prompts.clear()
        self.text_prompt = ""
        self._language_encoder_outputs = None

    def clear_box_prompts(self) -> None:
        self.box_prompts.clear()

    def add_point_prompt(self, point: tuple[float, float], label: str) -> None:
        _logger.debug(
            "add_point_prompt ignored for SAM3: "
            f"point=({float(point[0]):.3f},{float(point[1]):.3f}) label={label!r}"
        )

    def add_box_prompt(
        self, box: tuple[float, float, float, float], label: str | None = None
    ) -> None:
        normalized_label = "neg" if str(label or "").strip().lower() == "neg" else "pos"
        normalized_box = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
        self.box_prompts.append((normalized_box, normalized_label))
        del self.box_prompts[: -self.max_box_prompts]

    def set_current_image(self, image_path: str) -> None:
        if self.current_image_path == image_path:
            return
        self._current_image_path = image_path

        self.current_image = self.load_image_from_path(image_path)
        self._image_encoder_outputs = None
        self._original_image_height: int = 0
        self._original_image_width: int = 0
        self._preprocess_scale: float = 1.0
        self._preprocess_pad_x: int = 0
        self._preprocess_pad_y: int = 0
        self._preprocess_resized_height: int = 0
        self._preprocess_resized_width: int = 0

        if self.image_encoder_model is not None:
            self._image_encoder_outputs = self._run_image_encoder()

    def set_text_prompt(self, prompt: str) -> None:
        stripped_prompt = prompt.strip()
        if self.text_prompt == stripped_prompt:
            return
        self.text_prompt = stripped_prompt
        self._language_encoder_outputs = None

    def _log_model_signatures(self) -> None:
        if not _logger.isEnabledFor(logging.DEBUG):
            return

        def _emit_signature(model: Any, label: str) -> None:
            if model is None:
                _logger.debug(f"{label} session=None")
                return

            try:
                inputs = [
                    _format_ort_tensor_info(value_info)
                    for value_info in model.get_inputs()
                ]
                outputs = [
                    _format_ort_tensor_info(value_info)
                    for value_info in model.get_outputs()
                ]
                _logger.debug(
                    f"{label} inputs: {'; '.join(inputs) if inputs else '<none>'}"
                )
                _logger.debug(
                    f"{label} outputs: {'; '.join(outputs) if outputs else '<none>'}"
                )
            except Exception as exc:
                _logger.debug(
                    f"Failed to read {label} signature: {type(exc).__name__}: {exc}"
                )

        _emit_signature(self.image_encoder_model, "sam3_image_encoder_mixed")
        _emit_signature(self.language_encoder_model, "sam3_text_encoder_mixed")
        _emit_signature(self.decoder_model, "sam3_decoder_mixed")

    def _run_image_encoder(self) -> dict[str, np.ndarray]:
        if self.image_encoder_model is None:
            raise RuntimeError("Image encoder ONNX model has not been initialized")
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

        encoder_size = int(self._ENCODER_IMAGE_SIZE)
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

        try:
            pil_img = Image.fromarray(image_array.astype(np.uint8))
            pil_img.resize
            pil_img = pil_img.resize((resized_w, resized_h), Resampling.BILINEAR)
            resized = np.asarray(pil_img, dtype=np.uint8)
        except ImportError:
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
            resized = image_array[np.ix_(h_idx, w_idx)].astype(np.uint8)

        letterboxed = np.zeros((encoder_size, encoder_size, 3), dtype=np.uint8)
        letterboxed[pad_y : pad_y + resized_h, pad_x : pad_x + resized_w] = resized

        encoder_input = np.transpose(letterboxed, (2, 0, 1)).astype(np.float32)
        encoder_input = encoder_input.reshape(1, 3, encoder_size, encoder_size)
        _logger.debug(_describe_debug_value("image_encoder_input", encoder_input))

        try:
            image_encoder_outputs_raw = self.image_encoder_model.run(
                None, {"images": encoder_input}
            )
        except Exception as exc:
            _logger.debug(
                f"_run_image_encoder ONNX Runtime exception {type(exc).__name__}: {exc}"
            )
            raise RuntimeError(
                "SAM3 image encoder inference failed while running ONNX Runtime.\n"
                f"checkpoint={self.image_encoder_checkpoint_path}\n"
                f"error={type(exc).__name__}: {exc}"
            ) from exc
        image_encoder_output_names = [
            output_meta.name for output_meta in self.image_encoder_model.get_outputs()
        ]
        image_encoder_outputs = {
            name: image_encoder_outputs_raw[index]
            for index, name in enumerate(image_encoder_output_names)
            if index < len(image_encoder_outputs_raw)
        }
        _logger.debug(
            "image_encoder_outputs "
            + ", ".join(
                _describe_debug_value(name, value)
                for name, value in image_encoder_outputs.items()
            )
        )
        return image_encoder_outputs

    def _build_language_tokens(self, prompt: str) -> tuple[np.ndarray, np.ndarray]:
        text = (prompt or "").strip()
        if not text:
            text = "visual"

        token_array = self._language_tokenizer(
            text, context_length=self._LANGUAGE_TOKEN_LENGTH
        )
        input_ids = np.asarray(token_array, dtype=np.int64)
        if input_ids.shape == (self._LANGUAGE_TOKEN_LENGTH,):
            input_ids = input_ids.reshape(1, self._LANGUAGE_TOKEN_LENGTH)
        if input_ids.shape != (1, self._LANGUAGE_TOKEN_LENGTH):
            raise RuntimeError(
                "SAM3 language tokens must have shape "
                f"[1, {self._LANGUAGE_TOKEN_LENGTH}], got {input_ids.shape}"
            )
        attention_mask = (input_ids != 0).astype(np.int64)
        return (input_ids, attention_mask)

    def _run_language_encoder(self) -> dict[str, np.ndarray]:
        if self.language_encoder_model is None:
            raise RuntimeError("Language encoder ONNX model has not been initialized")

        if self._language_encoder_outputs is not None:
            return self._language_encoder_outputs

        input_ids, attention_mask = self._build_language_tokens(self.text_prompt)
        _logger.debug(_describe_debug_value("language_input_ids", input_ids))
        _logger.debug(_describe_debug_value("language_attention_mask", attention_mask))
        try:
            language_outputs_raw = self.language_encoder_model.run(
                None,
                {
                    "input_ids": input_ids,
                    "attention_mask": attention_mask,
                },
            )
        except Exception as exc:
            _logger.debug(
                f"_run_language_encoder ONNX Runtime exception {type(exc).__name__}: {exc}"
            )
            raise RuntimeError(
                "SAM3 language encoder inference failed while running ONNX Runtime.\n"
                f"checkpoint={self.language_encoder_checkpoint_path}\n"
                f"error={type(exc).__name__}: {exc}"
            ) from exc
        language_output_names = [
            output_meta.name
            for output_meta in self.language_encoder_model.get_outputs()
        ]
        language_outputs = {
            name: language_outputs_raw[index]
            for index, name in enumerate(language_output_names)
            if index < len(language_outputs_raw)
        }
        _logger.debug(
            "language_encoder_outputs "
            + ", ".join(
                _describe_debug_value(name, value)
                for name, value in language_outputs.items()
            )
        )

        self._language_encoder_outputs = language_outputs
        return language_outputs

    @staticmethod
    def _normalize_xyxy_box(
        box: tuple[float, float, float, float],
        image_width: int,
        image_height: int,
    ) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = box
        left = min(float(x0), float(x1))
        right = max(float(x0), float(x1))
        top = min(float(y0), float(y1))
        bottom = max(float(y0), float(y1))

        w = max(1e-6, float(image_width))
        h = max(1e-6, float(image_height))

        cx = np.clip(((left + right) * 0.5) / w, 0.0, 1.0)
        cy = np.clip(((top + bottom) * 0.5) / h, 0.0, 1.0)
        bw = np.clip((right - left) / w, 1e-6, 1.0)
        bh = np.clip((bottom - top) / h, 1e-6, 1.0)
        return (float(cx), float(cy), float(bw), float(bh))

    def _build_decoder_box_inputs(
        self,
        *,
        max_boxes: int | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        image_height = int(self.current_image.shape[0])
        image_width = int(self.current_image.shape[1])

        box_prompt_items = self.box_prompts
        if (
            max_boxes is not None
            and max_boxes > 0
            and len(box_prompt_items) > max_boxes
        ):
            box_prompt_items = box_prompt_items[-max_boxes:]

        if box_prompt_items:
            box_coords_list = [
                self._normalize_xyxy_box(
                    prompt,
                    image_width=image_width,
                    image_height=image_height,
                )
                for prompt, _label in box_prompt_items
            ]
            box_labels_list = [
                0 if label == "neg" else 1 for _prompt, label in box_prompt_items
            ]
            if max_boxes is not None and len(self.box_prompts) > len(box_prompt_items):
                _logger.debug(
                    "decoder_prompt_capped "
                    f"box_count={len(self.box_prompts)} used={len(box_prompt_items)}"
                )
        else:
            box_coords_list = []
            box_labels_list = []

        if box_prompt_items:
            input_boxes = np.asarray(box_coords_list, dtype=np.float32).reshape(
                1, -1, 4
            )
            input_boxes_labels = np.asarray(box_labels_list, dtype=np.int64).reshape(
                1, -1
            )
        else:
            # Provide a single no-box token for dynamic-N models when no box prompts are active.
            input_boxes = np.zeros((1, 1, 4), dtype=np.float32)
            input_boxes_labels = np.asarray([[-10]], dtype=np.int64)
            _logger.debug("decoder_prompt_no_boxes using_no_box_token")

        if max_boxes is not None and input_boxes.shape[1] < max_boxes:
            padding = max_boxes - input_boxes.shape[1]
            input_boxes = np.pad(input_boxes, ((0, 0), (0, padding), (0, 0)))
            input_boxes_labels = np.pad(
                input_boxes_labels,
                ((0, 0), (0, padding)),
                constant_values=-10,
            )

        _logger.debug(_describe_debug_value("decoder_input_boxes", input_boxes))
        _logger.debug(
            _describe_debug_value("decoder_input_boxes_labels", input_boxes_labels)
        )
        return (input_boxes, input_boxes_labels)

    def _run_decoder(
        self,
        image_outputs: dict[str, np.ndarray],
        language_outputs: dict[str, np.ndarray],
    ) -> dict[str, np.ndarray]:
        if self.decoder_model is None:
            raise RuntimeError("Decoder ONNX model has not been initialized")
        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        decoder_input_metadata = {
            input_meta.name: input_meta
            for input_meta in self.decoder_model.get_inputs()
        }
        decoder_input_names = set(decoder_input_metadata)
        box_slot_counts = {
            input_meta.shape[1]
            for name, input_meta in decoder_input_metadata.items()
            if name in ("input_boxes", "input_boxes_labels")
            and isinstance(input_meta.shape[1], int)
        }
        if len(box_slot_counts) > 1 or any(count <= 0 for count in box_slot_counts):
            raise RuntimeError("SAM3 decoder box inputs have incompatible slot counts")
        max_boxes = next(iter(box_slot_counts), None)

        def _assemble_decoder_inputs() -> dict[str, np.ndarray]:
            input_boxes, input_boxes_labels = self._build_decoder_box_inputs(
                max_boxes=max_boxes
            )

            decoder_inputs: dict[str, np.ndarray] = {
                "input_boxes": input_boxes,
                "input_boxes_labels": input_boxes_labels,
            }

            image_input_keys = (
                "fpn_feat_0",
                "fpn_feat_1",
                "fpn_feat_2",
                "fpn_pos_2",
            )
            for key in image_input_keys:
                if key not in decoder_input_names:
                    continue
                if key not in image_outputs:
                    raise RuntimeError(
                        "Missing required SAM3 image encoder output "
                        f"for decoder input '{key}'"
                    )
                decoder_inputs[key] = np.asarray(image_outputs[key], dtype=np.float32)

            language_input_mapping = {
                "text_features": ("text_features", np.float32),
                "text_mask": ("text_mask", bool),
            }
            for decoder_name, (
                language_name,
                cast_dtype,
            ) in language_input_mapping.items():
                if decoder_name not in decoder_input_names:
                    continue
                if language_name not in language_outputs:
                    raise RuntimeError(
                        "Missing required SAM3 language encoder output "
                        f"'{language_name}' for decoder input '{decoder_name}'"
                    )
                decoder_inputs[decoder_name] = np.asarray(
                    language_outputs[language_name], dtype=cast_dtype
                )

            decoder_inputs = {
                key: value
                for key, value in decoder_inputs.items()
                if key in decoder_input_names
            }

            missing_decoder_inputs = sorted(
                decoder_input_names - set(decoder_inputs.keys())
            )
            if missing_decoder_inputs:
                raise RuntimeError(
                    "Missing SAM3 decoder inputs: "
                    f"{missing_decoder_inputs}; "
                    f"available image outputs={sorted(image_outputs.keys())}; "
                    f"available language outputs={sorted(language_outputs.keys())}"
                )

            return decoder_inputs

        decoder_inputs = _assemble_decoder_inputs()
        _logger.debug(
            "decoder_inputs "
            + ", ".join(
                _describe_debug_value(name, value)
                for name, value in decoder_inputs.items()
            )
        )

        try:
            decoder_outputs_raw = self.decoder_model.run(None, decoder_inputs)
        except Exception as exc:
            _logger.debug(
                f"_run_decoder ONNX Runtime exception {type(exc).__name__}: {exc}"
            )
            raise RuntimeError(
                "SAM3 decoder inference failed while running ONNX Runtime.\n"
                f"checkpoint={self.decoder_checkpoint_path}\n"
                f"error={type(exc).__name__}: {exc}"
            ) from exc
        decoder_output_names = [
            output_meta.name for output_meta in self.decoder_model.get_outputs()
        ]
        decoder_outputs = {
            name: decoder_outputs_raw[index]
            for index, name in enumerate(decoder_output_names)
            if index < len(decoder_outputs_raw)
        }
        _logger.debug(
            "decoder_outputs "
            + ", ".join(
                _describe_debug_value(name, value)
                for name, value in decoder_outputs.items()
            )
        )
        return decoder_outputs

    @staticmethod
    def _resize_nearest_masks(
        masks: np.ndarray,
        out_height: int,
        out_width: int,
    ) -> np.ndarray:
        in_height = int(masks.shape[1])
        in_width = int(masks.shape[2])
        if in_height == out_height and in_width == out_width:
            return np.array(masks, copy=True)

        row_idx = np.linspace(0, in_height - 1, out_height).round().astype(np.int32)
        col_idx = np.linspace(0, in_width - 1, out_width).round().astype(np.int32)
        return masks[:, row_idx[:, None], col_idx]

    def _normalize_decoder_masks_to_original(
        self,
        masks_array: np.ndarray,
    ) -> np.ndarray:
        if self.current_image is None:
            return np.asarray(masks_array, dtype=bool)

        target_height = int(self.current_image.shape[0])
        target_width = int(self.current_image.shape[1])
        masks = np.asarray(masks_array)
        if masks.ndim != 3:
            return np.asarray(masks, dtype=bool)

        in_height = int(masks.shape[1])
        in_width = int(masks.shape[2])
        if in_height == target_height and in_width == target_width:
            return np.asarray(masks, dtype=bool)

        # Fallback for exports that still emit encoder-space masks.
        if (
            in_height == self._ENCODER_IMAGE_SIZE
            and in_width == self._ENCODER_IMAGE_SIZE
            and self._preprocess_resized_height > 0
            and self._preprocess_resized_width > 0
        ):
            top = max(0, int(self._preprocess_pad_y))
            left = max(0, int(self._preprocess_pad_x))
            bottom = min(in_height, top + int(self._preprocess_resized_height))
            right = min(in_width, left + int(self._preprocess_resized_width))
            if top < bottom and left < right:
                masks = masks[:, top:bottom, left:right]
                in_height = int(masks.shape[1])
                in_width = int(masks.shape[2])
                _logger.debug(
                    "normalize_decoder_masks letterbox_crop "
                    f"in=({self._ENCODER_IMAGE_SIZE},{self._ENCODER_IMAGE_SIZE}) "
                    f"crop=({left},{top})-({right},{bottom}) "
                    f"cropped=({in_width},{in_height})"
                )

        if in_height != target_height or in_width != target_width:
            masks = self._resize_nearest_masks(
                masks,
                out_height=target_height,
                out_width=target_width,
            )
            _logger.debug(
                "normalize_decoder_masks resized "
                f"in=({in_width},{in_height}) out=({target_width},{target_height})"
            )

        return np.asarray(masks, dtype=bool)

    @staticmethod
    def _sigmoid(values: np.ndarray) -> np.ndarray:
        return 1.0 / (1.0 + np.exp(-values))

    @staticmethod
    def _ensure_batch_first(values: np.ndarray, *, expected_ndim: int) -> np.ndarray:
        array = np.asarray(values)
        if array.ndim == expected_ndim - 1:
            array = np.expand_dims(array, axis=0)
        return array

    def _resize_masks_linear_to_original(self, masks: np.ndarray) -> np.ndarray:
        if self.current_image is None:
            return np.asarray(masks, dtype=np.float32)

        out_h = int(self.current_image.shape[0])
        out_w = int(self.current_image.shape[1])
        masks_array = np.asarray(masks, dtype=np.float32)
        if masks_array.ndim != 3:
            return np.zeros((0, out_h, out_w), dtype=np.float32)
        if masks_array.shape[1] == out_h and masks_array.shape[2] == out_w:
            return np.asarray(masks_array, dtype=np.float32, copy=True)

        # Decoder outputs may be in square encoder space; remove letterbox padding
        # before resizing back to original image dimensions.
        mask_h = int(masks_array.shape[1])
        mask_w = int(masks_array.shape[2])
        encoder_size = float(self._ENCODER_IMAGE_SIZE)
        if (
            self._preprocess_resized_width > 0
            and self._preprocess_resized_height > 0
            and mask_h > 0
            and mask_w > 0
            and encoder_size > 0
        ):
            scale_to_mask_x = float(mask_w) / encoder_size
            scale_to_mask_y = float(mask_h) / encoder_size
            crop_left = int(round(float(self._preprocess_pad_x) * scale_to_mask_x))
            crop_top = int(round(float(self._preprocess_pad_y) * scale_to_mask_y))
            crop_right = int(
                round(
                    float(self._preprocess_pad_x + self._preprocess_resized_width)
                    * scale_to_mask_x
                )
            )
            crop_bottom = int(
                round(
                    float(self._preprocess_pad_y + self._preprocess_resized_height)
                    * scale_to_mask_y
                )
            )

            crop_left = max(0, min(mask_w - 1, crop_left))
            crop_top = max(0, min(mask_h - 1, crop_top))
            crop_right = max(crop_left + 1, min(mask_w, crop_right))
            crop_bottom = max(crop_top + 1, min(mask_h, crop_bottom))

            if crop_left < crop_right and crop_top < crop_bottom:
                masks_array = masks_array[:, crop_top:crop_bottom, crop_left:crop_right]
                _logger.debug(
                    "resize_masks_linear crop "
                    f"in=({mask_w},{mask_h}) "
                    f"crop=({crop_left},{crop_top})-({crop_right},{crop_bottom}) "
                    f"cropped=({masks_array.shape[2]},{masks_array.shape[1]})"
                )

        try:
            from PIL import Image as _PILImage  # type: ignore[import-not-found]

            resized = np.empty((masks_array.shape[0], out_h, out_w), dtype=np.float32)
            for index, mask in enumerate(masks_array):
                pil_mask = _PILImage.fromarray(mask.astype(np.float32), mode="F")
                pil_mask = pil_mask.resize((out_w, out_h), Resampling.BILINEAR)
                resized[index] = np.asarray(pil_mask, dtype=np.float32)
            return resized
        except ImportError:
            return self._resize_nearest_masks(
                masks_array,
                out_height=out_h,
                out_width=out_w,
            ).astype(np.float32)

    def extract_masks_from_prediction(
        self,
        prediction: Any,
    ) -> tuple[np.ndarray | None, np.ndarray | None]:
        """Controller-owned SAM3 postprocessing and mask extraction."""
        # TODO Clean this function up...many of these checks are redundant or unnecessary.
        if not isinstance(prediction, dict):
            return (None, None)

        pred_masks_raw = prediction.get("pred_masks")
        pred_logits_raw = prediction.get("pred_logits")
        presence_logits_raw = prediction.get("presence_logits")

        if pred_masks_raw is None:
            return (None, None)

        pred_masks = self._ensure_batch_first(
            np.asarray(pred_masks_raw), expected_ndim=4
        )
        if pred_masks.ndim != 4 or pred_masks.shape[0] == 0:
            return (None, None)

        pred_masks = np.asarray(pred_masks[0], dtype=np.float32)
        query_count = int(pred_masks.shape[0])  # From DETR style model is always 200?
        if query_count <= 0:
            return (None, None)

        if pred_logits_raw is not None:
            pred_logits = self._ensure_batch_first(
                np.asarray(pred_logits_raw), expected_ndim=2
            )
            if pred_logits.ndim == 2 and pred_logits.shape[0] > 0:
                pred_logits = np.asarray(pred_logits[0], dtype=np.float32).reshape(-1)
            else:
                pred_logits = np.zeros((query_count,), dtype=np.float32)
        else:
            pred_logits = np.zeros((query_count,), dtype=np.float32)

        if pred_logits.size < query_count:
            padded = np.zeros((query_count,), dtype=np.float32)
            padded[: pred_logits.size] = pred_logits
            pred_logits = padded
        else:
            pred_logits = pred_logits[:query_count]

        presence_score = 1.0
        if presence_logits_raw is not None:
            presence_values = np.asarray(presence_logits_raw, dtype=np.float32).reshape(
                -1
            )
            if presence_values.size > 0:
                presence_score = float(self._sigmoid(presence_values[0]))

        scores = self._sigmoid(pred_logits) * presence_score
        keep = scores > float(self._POSTPROCESS_CONF_THRESHOLD)
        if not np.any(keep):
            keep = np.ones((query_count,), dtype=bool)

        kept_masks = pred_masks[keep]
        resized_masks = self._resize_masks_linear_to_original(kept_masks)
        masks_bool = resized_masks > 0.0

        scores_kept = np.asarray(scores[keep], dtype=np.float32)
        return (
            np.asarray(masks_bool, dtype=np.uint8, copy=True),
            scores_kept,
        )

    def predict(self) -> Any:
        if self.current_image is None:
            raise RuntimeError("No current image has been set")
        if (
            self.image_encoder_model is None
            or self.language_encoder_model is None
            or self.decoder_model is None
        ):
            raise RuntimeError("SAM3 ONNX sessions are not initialized")

        if not self.box_prompts and not (self.text_prompt or "").strip():
            empty_h = int(self.current_image.shape[0])
            empty_w = int(self.current_image.shape[1])
            _logger.debug("predict skipped: no box prompts and empty text prompt")
            return {
                "pred_masks": np.zeros((1, 0, empty_h, empty_w), dtype=np.float32),
                "pred_boxes": np.zeros((1, 0, 4), dtype=np.float32),
                "pred_logits": np.zeros((1, 0), dtype=np.float32),
                "presence_logits": np.zeros((1, 1), dtype=np.float32),
                "orig_size": (empty_h, empty_w),
                "outputs": {
                    "pred_masks": np.zeros((1, 0, empty_h, empty_w), dtype=np.float32),
                    "pred_boxes": np.zeros((1, 0, 4), dtype=np.float32),
                    "pred_logits": np.zeros((1, 0), dtype=np.float32),
                    "presence_logits": np.zeros((1, 1), dtype=np.float32),
                },
            }

        image_outputs = self._image_encoder_outputs
        if image_outputs is None:
            image_outputs = self._run_image_encoder()
            self._image_encoder_outputs = image_outputs

        language_outputs = self._run_language_encoder()
        decoder_outputs = self._run_decoder(image_outputs, language_outputs)
        if "pred_masks" not in decoder_outputs:
            raise RuntimeError("SAM3 decoder did not return 'pred_masks'")

        pred_masks = np.asarray(decoder_outputs.get("pred_masks"), dtype=np.float32)
        total_masks = int(pred_masks.shape[1]) if pred_masks.ndim >= 4 else 0
        _logger.debug(f"predict total_masks={total_masks}")

        return {
            "pred_masks": pred_masks,
            "pred_boxes": None
            if decoder_outputs.get("pred_boxes") is None
            else np.asarray(decoder_outputs.get("pred_boxes"), dtype=np.float32),
            "pred_logits": None
            if decoder_outputs.get("pred_logits") is None
            else np.asarray(decoder_outputs.get("pred_logits"), dtype=np.float32),
            "presence_logits": None
            if decoder_outputs.get("presence_logits") is None
            else np.asarray(decoder_outputs.get("presence_logits"), dtype=np.float32),
            "outputs": decoder_outputs,
            "orig_size": None
            if self.current_image is None
            else (int(self.current_image.shape[0]), int(self.current_image.shape[1])),
        }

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
