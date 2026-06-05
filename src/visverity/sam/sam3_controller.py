from __future__ import annotations

import sys
import traceback
from pathlib import Path
from typing import Any

import numpy as np

from visverity.app_support.debug_trace import is_enabled as is_debug_trace_enabled
from visverity.app_support.paths import get_extra_packages_dir
from visverity.sam.text_tokenizer import SimpleTokenizer


_DEBUG_TRACE_COUNTER = 0


def _debug_trace(message: str) -> None:
    if not is_debug_trace_enabled():
        return
    global _DEBUG_TRACE_COUNTER
    _DEBUG_TRACE_COUNTER += 1
    print(f"[TRACE sam3 {_DEBUG_TRACE_COUNTER:05d}] {message}", flush=True)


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


def _preload_ort_gpu_libraries(ort: Any) -> None:
    """Preload ORT GPU runtime libraries when running on Linux."""
    if sys.platform.lower() != "linux":
        ort.preload_dlls()
        return

    try:
        extra_packages_dir = get_extra_packages_dir()
        cuda_path = str(extra_packages_dir / "nvidia" / "cuda_runtime" / "lib")
        ort.preload_dlls(cuda=True, cudnn=False, msvc=False, directory=cuda_path)
        cudnn_path = str(extra_packages_dir / "nvidia" / "cudnn" / "lib")
        ort.preload_dlls(cuda=False, cudnn=True, msvc=False, directory=cudnn_path)
    except TypeError:
        # Older ORT builds may not support directory=...
        ort.preload_dlls()
    except Exception:
        ort.preload_dlls()


def _format_ort_tensor_info(info: Any) -> str:
    name = getattr(info, "name", "<unknown>")
    shape = getattr(info, "shape", None)
    dtype = getattr(info, "type", None)
    return f"{name} shape={shape} type={dtype}"


class SAM3Controller:
    """SAM3 runtime controller focused on model loading and session startup.

    Inference and prompt behavior are intentionally stubbed for a later pass.
    """

    def __init__(
        self,
        *,
        config_path: Path,
        image_encoder_checkpoint_path: Path,
        image_encoder_data_path: Path,
        language_encoder_checkpoint_path: Path,
        language_encoder_data_path: Path,
        decoder_checkpoint_path: Path,
        decoder_data_path: Path,
    ) -> None:
        self.config_path = config_path
        self.image_encoder_checkpoint_path = image_encoder_checkpoint_path
        self.image_encoder_data_path = image_encoder_data_path
        self.language_encoder_checkpoint_path = language_encoder_checkpoint_path
        self.language_encoder_data_path = language_encoder_data_path
        self.decoder_checkpoint_path = decoder_checkpoint_path
        self.decoder_data_path = decoder_data_path

        self.image_encoder_model: Any | None = None
        self.language_encoder_model: Any | None = None
        self.decoder_model: Any | None = None
        # Backward-compatible alias expected by manager readiness checks.
        self.model: Any | None = None

        self.current_image: np.ndarray | None = None
        self._image_coder_outputs: dict[str, np.ndarray] | None = None
        self.point_prompts: list[tuple[float, float]] = []
        self.point_prompt_labels: list[str] = []
        self.box_prompts: list[tuple[float, float, float, float]] = []
        self.text_prompt: str = ""
        self._ENCODER_IMAGE_SIZE: int = 1008
        self._LANGUAGE_TOKEN_LENGTH: int = 32
        self._language_prompt_cache_key: str | None = None
        self._language_outputs_cache: dict[str, np.ndarray] | None = None
        self._language_tokenizer = SimpleTokenizer(
            Path(__file__).resolve().parent / "bpe_simple_vocab_16e6.txt.gz",
            context_length=self._LANGUAGE_TOKEN_LENGTH,
        )

    def _validate_required_files(self) -> None:
        required_paths = (
            self.config_path,
            self.image_encoder_checkpoint_path,
            self.image_encoder_data_path,
            self.language_encoder_checkpoint_path,
            self.language_encoder_data_path,
            self.decoder_checkpoint_path,
            self.decoder_data_path,
        )
        missing = [str(path) for path in required_paths if not path.exists()]
        if missing:
            raise RuntimeError("Missing SAM3 model artifacts:\n" + "\n".join(missing))

    def init_model(self) -> bool:
        self._validate_required_files()

        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
        except Exception as exc:
            raise RuntimeError("Unable to import ONNX Runtime") from exc

        available_providers = set(ort.get_available_providers())
        preferred = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        configured_providers = [provider for provider in preferred if provider in available_providers]
        if not configured_providers:
            configured_providers = ["CPUExecutionProvider"]

        def _create_session(checkpoint_path: Path, label: str) -> Any:
            try:
                _preload_ort_gpu_libraries(ort)
                return ort.InferenceSession(str(checkpoint_path), providers=configured_providers)
            except Exception as exc:
                if configured_providers != ["CPUExecutionProvider"]:
                    try:
                        return ort.InferenceSession(str(checkpoint_path), providers=["CPUExecutionProvider"])
                    except Exception as cpu_exc:
                        raise RuntimeError(
                            "Failed to initialize SAM3 ONNX model "
                            f"for {label} with checkpoint '{checkpoint_path}'. "
                            f"CUDA attempt failed: {exc}; CPU fallback failed: {cpu_exc}"
                        ) from cpu_exc
                raise RuntimeError(
                    "Failed to initialize SAM3 ONNX model "
                    f"for {label} with checkpoint '{checkpoint_path}': {exc}"
                ) from exc

        try:
            self.image_encoder_model = _create_session(self.image_encoder_checkpoint_path, "image encoder")
            self.language_encoder_model = _create_session(self.language_encoder_checkpoint_path, "language encoder")
            self.decoder_model = _create_session(self.decoder_checkpoint_path, "decoder")
            self.model = self.decoder_model
            self._image_coder_outputs = None
            self._log_model_signatures()
        except Exception:
            self.image_encoder_model = None
            self.language_encoder_model = None
            self.decoder_model = None
            self.model = None
            self._image_coder_outputs = None
            raise

        return (
            self.image_encoder_model is not None
            and self.language_encoder_model is not None
            and self.decoder_model is not None
        )

    def clear_prompts(self) -> None:
        self.point_prompts.clear()
        self.point_prompt_labels.clear()
        self.box_prompts.clear()
        self.text_prompt = ""
        self._language_prompt_cache_key = None
        self._language_outputs_cache = None

    def clear_box_prompts(self) -> None:
        self.box_prompts.clear()

    def add_point_prompt(self, point: tuple[float, float], label: str) -> None:
        self.point_prompts.append((float(point[0]), float(point[1])))
        self.point_prompt_labels.append(str(label).strip().lower())

    def add_box_prompt(self, box: tuple[float, float, float, float]) -> None:
        self.box_prompts.append((float(box[0]), float(box[1]), float(box[2]), float(box[3])))

    def set_current_image(self, image: np.ndarray) -> None:
        self.current_image = image
        self._image_coder_outputs = None
        self._original_image_height: int = 0
        self._original_image_width: int = 0
        self._preprocess_scale: float = 1.0
        self._preprocess_pad_x: int = 0
        self._preprocess_pad_y: int = 0
        self._preprocess_resized_height: int = 0
        self._preprocess_resized_width: int = 0

        if self.image_encoder_model is not None:
            self._image_coder_outputs = self._run_image_encoder()

    def set_text_prompt(self, prompt: str) -> None:
        self.text_prompt = str(prompt)
        self._language_prompt_cache_key = None
        self._language_outputs_cache = None

    def _log_model_signatures(self) -> None:
        if not is_debug_trace_enabled():
            return

        def _emit_signature(model: Any, label: str) -> None:
            if model is None:
                _debug_trace(f"{label} session=None")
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
                _debug_trace(f"{label} inputs: {'; '.join(inputs) if inputs else '<none>'}")
                _debug_trace(f"{label} outputs: {'; '.join(outputs) if outputs else '<none>'}")
            except Exception as exc:
                _debug_trace(f"Failed to read {label} signature: {type(exc).__name__}: {exc}")

        _emit_signature(self.image_encoder_model, "sam3_image_encoder")
        _emit_signature(self.language_encoder_model, "sam3_language_encoder")
        _emit_signature(self.decoder_model, "sam3_decoder")

    def _run_image_encoder(self) -> dict[str, np.ndarray]:
        if self.image_encoder_model is None:
            raise RuntimeError("Image encoder ONNX model has not been initialized")
        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        image_array = np.asarray(self.current_image)
        _debug_trace(_describe_debug_value("current_image", image_array))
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
        _debug_trace(
            "preprocess_transform "
            f"orig=({orig_w},{orig_h}) resized=({resized_w},{resized_h}) "
            f"pad=({pad_x},{pad_y}) scale={scale:.6f}"
        )

        try:
            from PIL import Image as _PILImage  # type: ignore[import-not-found]

            pil_img = _PILImage.fromarray(image_array.astype(np.uint8))
            pil_img = pil_img.resize((resized_w, resized_h), _PILImage.BILINEAR)
            resized = np.asarray(pil_img, dtype=np.uint8)
        except ImportError:
            h_idx = np.linspace(0, image_array.shape[0] - 1, resized_h).round().astype(np.int32)
            w_idx = np.linspace(0, image_array.shape[1] - 1, resized_w).round().astype(np.int32)
            resized = image_array[np.ix_(h_idx, w_idx)].astype(np.uint8)

        letterboxed = np.zeros((encoder_size, encoder_size, 3), dtype=np.uint8)
        letterboxed[pad_y : pad_y + resized_h, pad_x : pad_x + resized_w] = resized

        encoder_input = np.transpose(letterboxed, (2, 0, 1))
        _debug_trace(_describe_debug_value("image_encoder_input", encoder_input))

        try:
            image_encoder_outputs_raw = self.image_encoder_model.run(None, {"image": encoder_input})
        except Exception as exc:
            _debug_trace(f"_run_image_encoder ONNX Runtime exception {type(exc).__name__}: {exc}")
            _debug_trace(traceback.format_exc().rstrip())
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
        _debug_trace(
            "image_encoder_outputs "
            + ", ".join(
                _describe_debug_value(name, value)
                for name, value in image_encoder_outputs.items()
            )
        )
        return image_encoder_outputs

    def _build_language_tokens(self, prompt: str) -> np.ndarray:
        text = (prompt or "").strip()
        if not text:
            text = "visual"

        token_array = self._language_tokenizer(text, context_length=self._LANGUAGE_TOKEN_LENGTH)
        return np.asarray(token_array, dtype=np.int64)

    def _run_language_encoder(self) -> dict[str, np.ndarray]:
        if self.language_encoder_model is None:
            raise RuntimeError("Language encoder ONNX model has not been initialized")

        prompt_key = (self.text_prompt or "").strip()
        if (
            self._language_outputs_cache is not None
            and self._language_prompt_cache_key == prompt_key
        ):
            return self._language_outputs_cache

        tokens = self._build_language_tokens(prompt_key)
        _debug_trace(_describe_debug_value("language_tokens", tokens))
        try:
            language_outputs_raw = self.language_encoder_model.run(None, {"tokens": tokens})
        except Exception as exc:
            _debug_trace(f"_run_language_encoder ONNX Runtime exception {type(exc).__name__}: {exc}")
            _debug_trace(traceback.format_exc().rstrip())
            raise RuntimeError(
                "SAM3 language encoder inference failed while running ONNX Runtime.\n"
                f"checkpoint={self.language_encoder_checkpoint_path}\n"
                f"error={type(exc).__name__}: {exc}"
            ) from exc

        language_output_names = [
            output_meta.name for output_meta in self.language_encoder_model.get_outputs()
        ]
        language_outputs = {
            name: language_outputs_raw[index]
            for index, name in enumerate(language_output_names)
            if index < len(language_outputs_raw)
        }
        _debug_trace(
            "language_encoder_outputs "
            + ", ".join(
                _describe_debug_value(name, value)
                for name, value in language_outputs.items()
            )
        )

        self._language_prompt_cache_key = prompt_key
        self._language_outputs_cache = language_outputs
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

    def _build_decoder_box_inputs(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        image_height = int(self.current_image.shape[0])
        image_width = int(self.current_image.shape[1])

        # The current SAM3 decoder export expects exactly one box-shaped prompt
        # tensor slot ([1, 1, 4] coords + [1, 1] labels/masks). When no
        # geometric prompt is present, we send a masked placeholder so text-only
        # prompting can still flow through the decoder.
        if self.point_prompts:
            x, y = self.point_prompts[-1]
            selected_box = (
                float(np.clip(x / max(1e-6, float(image_width)), 0.0, 1.0)),
                float(np.clip(y / max(1e-6, float(image_height)), 0.0, 1.0)),
                0.01,
                0.01,
            )
            label_name = self.point_prompt_labels[-1] if self.point_prompt_labels else "pos"
            selected_label = 0 if str(label_name).startswith("neg") else 1
            selected_mask = False
            if len(self.point_prompts) > 1:
                _debug_trace(
                    "decoder_prompt_capped "
                    f"point_count={len(self.point_prompts)} using_last_point_only"
                )
        elif self.box_prompts:
            selected_box = self._normalize_xyxy_box(
                self.box_prompts[-1],
                image_width=image_width,
                image_height=image_height,
            )
            selected_label = 1
            selected_mask = False
            if len(self.box_prompts) > 1:
                _debug_trace(
                    "decoder_prompt_capped "
                    f"box_count={len(self.box_prompts)} using_last_box_only"
                )
        else:
            selected_box = (0.0, 0.0, 0.0, 0.0)
            selected_label = 0
            selected_mask = True
            _debug_trace("decoder_prompt_text_only using_masked_placeholder_box")

        box_coords = np.asarray([selected_box], dtype=np.float32).reshape(1, 1, 4)
        box_labels = np.asarray([selected_label], dtype=np.int64).reshape(1, 1)
        box_masks = np.asarray([selected_mask], dtype=bool).reshape(1, 1)

        _debug_trace(_describe_debug_value("decoder_box_coords", box_coords))
        _debug_trace(_describe_debug_value("decoder_box_labels", box_labels))
        _debug_trace(_describe_debug_value("decoder_box_masks", box_masks))
        return (box_coords, box_labels, box_masks)

    def _run_decoder(
        self,
        image_outputs: dict[str, np.ndarray],
        language_outputs: dict[str, np.ndarray],
    ) -> dict[str, np.ndarray]:
        if self.decoder_model is None:
            raise RuntimeError("Decoder ONNX model has not been initialized")
        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        try:
            vision_pos_enc_2 = image_outputs["vision_pos_enc_2"]
            backbone_fpn_0 = image_outputs["backbone_fpn_0"]
            backbone_fpn_1 = image_outputs["backbone_fpn_1"]
            backbone_fpn_2 = image_outputs["backbone_fpn_2"]
        except KeyError as exc:
            raise RuntimeError(f"Missing required SAM3 image encoder output: {exc}") from exc

        try:
            language_mask = language_outputs["text_attention_mask"]
            language_features = language_outputs["text_memory"]
        except KeyError as exc:
            raise RuntimeError(f"Missing required SAM3 language encoder output: {exc}") from exc

        box_coords, box_labels, box_masks = self._build_decoder_box_inputs()

        decoder_inputs: dict[str, np.ndarray] = {
            "original_height": np.asarray(self.current_image.shape[0], dtype=np.int64),
            "original_width": np.asarray(self.current_image.shape[1], dtype=np.int64),
            "vision_pos_enc_2": np.asarray(vision_pos_enc_2, dtype=np.float32),
            "backbone_fpn_0": np.asarray(backbone_fpn_0, dtype=np.float32),
            "backbone_fpn_1": np.asarray(backbone_fpn_1, dtype=np.float32),
            "backbone_fpn_2": np.asarray(backbone_fpn_2, dtype=np.float32),
            "language_mask": np.asarray(language_mask, dtype=bool),
            "language_features": np.asarray(language_features, dtype=np.float32),
            "box_coords": box_coords,
            "box_labels": box_labels,
            "box_masks": box_masks,
        }
        _debug_trace(
            "decoder_inputs "
            + ", ".join(
                _describe_debug_value(name, value)
                for name, value in decoder_inputs.items()
            )
        )

        try:
            decoder_outputs_raw = self.decoder_model.run(None, decoder_inputs)
        except Exception as exc:
            _debug_trace(f"_run_decoder ONNX Runtime exception {type(exc).__name__}: {exc}")
            _debug_trace(traceback.format_exc().rstrip())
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
        _debug_trace(
            "decoder_outputs "
            + ", ".join(
                _describe_debug_value(name, value)
                for name, value in decoder_outputs.items()
            )
        )
        return decoder_outputs

    def perform_inference(self) -> Any:
        if self.current_image is None:
            raise RuntimeError("No current image has been set")
        if self.image_encoder_model is None or self.language_encoder_model is None or self.decoder_model is None:
            raise RuntimeError("SAM3 ONNX sessions are not initialized")

        image_outputs = self._image_coder_outputs
        if image_outputs is None:
            image_outputs = self._run_image_encoder()
            self._image_coder_outputs = image_outputs

        language_outputs = self._run_language_encoder()
        decoder_outputs = self._run_decoder(image_outputs, language_outputs)

        masks = decoder_outputs.get("masks")
        scores = decoder_outputs.get("scores")
        boxes = decoder_outputs.get("boxes")
        if masks is None:
            raise RuntimeError("SAM3 decoder did not return 'masks'")

        masks_array = np.asarray(masks)
        if masks_array.ndim == 4 and masks_array.shape[1] == 1:
            masks_array = masks_array[:, 0]

        return {
            "masks": np.asarray(masks_array, dtype=bool),
            "scores": None if scores is None else np.asarray(scores, dtype=np.float32),
            "boxes": None if boxes is None else np.asarray(boxes, dtype=np.float32),
        }
