from __future__ import annotations

import gc
import os
import sys
import threading
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np

from visverity.app_support.debug_trace import is_enabled as is_debug_trace_enabled
from visverity.app_support.paths import get_extra_packages_dir
from visverity.sam.text_tokenizer import SimpleTokenizer


_DEBUG_TRACE_COUNTER = 0
_ORT_SESSION_CWD_LOCK = threading.Lock()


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


@contextmanager
def _temporary_cwd(path: Path):
    original_cwd = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(original_cwd)


class SAM3Controller:
    """SAM3 runtime controller focused on model loading and session startup.

    Inference and prompt behavior are intentionally stubbed for a later pass.
    """

    def __init__(
        self,
        *,
        config_path: Path,
        image_encoder_checkpoint_path: Path,
        image_encoder_data_path: Path | None,
        language_encoder_checkpoint_path: Path,
        language_encoder_data_path: Path | None,
        decoder_checkpoint_path: Path,
        decoder_data_path: Path | None,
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
        self._DECODER_BOX_SLOTS: int = 10
        self._DECODER_POINT_SLOTS: int = 20
        self._language_prompt_cache_key: str | None = None
        self._language_outputs_cache: dict[str, np.ndarray] | None = None
        self._language_tokenizer = SimpleTokenizer(
            Path(__file__).resolve().parent / "bpe_simple_vocab_16e6.txt.gz",
            context_length=self._LANGUAGE_TOKEN_LENGTH,
        )

    def _validate_required_files(self) -> None:
        required_paths = [
            self.config_path,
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
            raise RuntimeError("Unable to import ONNX Runtime") from exc

        available_providers = set(ort.get_available_providers())
        preferred = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        configured_providers = [provider for provider in preferred if provider in available_providers]
        if not configured_providers:
            configured_providers = ["CPUExecutionProvider"]

        def _create_session(checkpoint_path: Path, label: str) -> Any:
            checkpoint_dir = checkpoint_path.parent

            def _create_with_providers(providers: list[str]) -> Any:
                # Some ONNX exports with external data resolve "location" entries
                # relative to process CWD instead of model path.
                with _ORT_SESSION_CWD_LOCK:
                    with _temporary_cwd(checkpoint_dir):
                        return ort.InferenceSession(str(checkpoint_path), providers=providers)

            try:
                _preload_ort_gpu_libraries(ort)
                return _create_with_providers(configured_providers)
            except Exception as exc:
                if configured_providers != ["CPUExecutionProvider"]:
                    try:
                        return _create_with_providers(["CPUExecutionProvider"])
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

    @staticmethod
    def _release_ort_session(session: Any, *, label: str) -> None:
        if session is None:
            return
        close_fn = getattr(session, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception as exc:
                _debug_trace(f"teardown {label} close() failed: {type(exc).__name__}: {exc}")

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
        self._image_coder_outputs = None
        self._language_prompt_cache_key = None
        self._language_outputs_cache = None
        self.clear_prompts()

        # Ensure C++-backed session objects are promptly collected.
        gc.collect()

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
        tokens = np.asarray(token_array, dtype=np.int64)
        if tokens.shape == (self._LANGUAGE_TOKEN_LENGTH,):
            tokens = tokens.reshape(1, self._LANGUAGE_TOKEN_LENGTH)
        if tokens.shape != (1, self._LANGUAGE_TOKEN_LENGTH):
            raise RuntimeError(
                "SAM3 language tokens must have shape "
                f"[1, {self._LANGUAGE_TOKEN_LENGTH}], got {tokens.shape}"
            )
        return tokens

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

    @staticmethod
    def _normalize_xy_point(
        point: tuple[float, float],
        image_width: int,
        image_height: int,
    ) -> tuple[float, float]:
        x, y = point
        w = max(1e-6, float(image_width))
        h = max(1e-6, float(image_height))
        nx = np.clip(float(x) / w, 0.0, 1.0)
        ny = np.clip(float(y) / h, 0.0, 1.0)
        return (float(nx), float(ny))

    def _build_decoder_box_inputs(
        self,
        *,
        max_boxes: int | None = None,
        fixed_boxes: int | None = None,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        image_height = int(self.current_image.shape[0])
        image_width = int(self.current_image.shape[1])

        box_prompts = self.box_prompts
        if max_boxes is not None and max_boxes > 0 and len(box_prompts) > max_boxes:
            box_prompts = box_prompts[-max_boxes:]

        if box_prompts:
            box_coords_list = [
                self._normalize_xyxy_box(
                    prompt,
                    image_width=image_width,
                    image_height=image_height,
                )
                for prompt in box_prompts
            ]
            box_labels_list = [1] * len(box_coords_list)
            box_masks_list = [False] * len(box_coords_list)
            if max_boxes is not None and len(self.box_prompts) > len(box_prompts):
                _debug_trace(
                    "decoder_prompt_capped "
                    f"box_count={len(self.box_prompts)} used={len(box_prompts)}"
                )
        else:
            # SAM3 expects at least one token for each prompt stream.
            box_coords_list = [(0.0, 0.0, 0.0, 0.0)]
            box_labels_list = [1]
            box_masks_list = [True]
            _debug_trace("decoder_prompt_no_boxes using_masked_placeholder_box")

        box_coords = np.asarray(box_coords_list, dtype=np.float32).reshape(-1, 1, 4)
        box_labels = np.asarray(box_labels_list, dtype=np.int64).reshape(-1, 1)
        box_masks = np.asarray(box_masks_list, dtype=bool).reshape(1, -1)

        if fixed_boxes is None:
            fixed_boxes = int(self._DECODER_BOX_SLOTS)
        if fixed_boxes is not None and fixed_boxes > 0:
            current_boxes = int(box_coords.shape[0])
            if current_boxes > fixed_boxes:
                box_coords = box_coords[-fixed_boxes:]
                box_labels = box_labels[-fixed_boxes:]
                box_masks = box_masks[:, -fixed_boxes:]
                _debug_trace(
                    "decoder_prompt_truncated "
                    f"box_count={current_boxes} used={fixed_boxes}"
                )
            elif current_boxes < fixed_boxes:
                pad = fixed_boxes - current_boxes
                pad_coords = np.zeros((pad, 1, 4), dtype=np.float32)
                pad_labels = np.ones((pad, 1), dtype=np.int64)
                pad_masks = np.ones((1, pad), dtype=bool)
                box_coords = np.concatenate((box_coords, pad_coords), axis=0)
                box_labels = np.concatenate((box_labels, pad_labels), axis=0)
                box_masks = np.concatenate((box_masks, pad_masks), axis=1)

        _debug_trace(_describe_debug_value("decoder_box_coords", box_coords))
        _debug_trace(_describe_debug_value("decoder_box_labels", box_labels))
        _debug_trace(_describe_debug_value("decoder_box_masks", box_masks))
        return (box_coords, box_labels, box_masks)

    def _build_decoder_point_inputs(
        self,
        *,
        max_points: int | None = None,
        fixed_points: int | None = None,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        image_height = int(self.current_image.shape[0])
        image_width = int(self.current_image.shape[1])

        point_prompts = self.point_prompts
        point_labels_raw = self.point_prompt_labels
        if max_points is not None and max_points > 0 and len(point_prompts) > max_points:
            point_prompts = point_prompts[-max_points:]
            point_labels_raw = point_labels_raw[-max_points:]

        if point_prompts:
            point_coords_list = [
                self._normalize_xy_point(
                    point,
                    image_width=image_width,
                    image_height=image_height,
                )
                for point in point_prompts
            ]
            point_labels_list = [
                0 if str(label).strip().lower().startswith("neg") else 1
                for label in point_labels_raw
            ]
            if len(point_labels_list) < len(point_coords_list):
                point_labels_list.extend([0] * (len(point_coords_list) - len(point_labels_list)))
            elif len(point_labels_list) > len(point_coords_list):
                point_labels_list = point_labels_list[: len(point_coords_list)]
            point_masks_list = [False] * len(point_coords_list)
            if max_points is not None and len(self.point_prompts) > len(point_prompts):
                _debug_trace(
                    "decoder_prompt_capped "
                    f"point_count={len(self.point_prompts)} used={len(point_prompts)}"
                )
        else:
            point_coords_list = [(0.0, 0.0)]
            point_labels_list = [0]
            point_masks_list = [True]
            _debug_trace("decoder_prompt_no_points using_masked_placeholder_point")

        point_coords = np.asarray(point_coords_list, dtype=np.float32).reshape(-1, 1, 2)
        point_labels = np.asarray(point_labels_list, dtype=np.int64).reshape(-1, 1)
        point_masks = np.asarray(point_masks_list, dtype=bool).reshape(1, -1)

        if fixed_points is None:
            fixed_points = int(self._DECODER_POINT_SLOTS)
        if fixed_points is not None and fixed_points > 0:
            current_points = int(point_coords.shape[0])
            if current_points > fixed_points:
                point_coords = point_coords[-fixed_points:]
                point_labels = point_labels[-fixed_points:]
                point_masks = point_masks[:, -fixed_points:]
                _debug_trace(
                    "decoder_prompt_truncated "
                    f"point_count={current_points} used={fixed_points}"
                )
            elif current_points < fixed_points:
                pad = fixed_points - current_points
                pad_coords = np.zeros((pad, 1, 2), dtype=np.float32)
                pad_labels = np.zeros((pad, 1), dtype=np.int64)
                pad_masks = np.ones((1, pad), dtype=bool)
                point_coords = np.concatenate((point_coords, pad_coords), axis=0)
                point_labels = np.concatenate((point_labels, pad_labels), axis=0)
                point_masks = np.concatenate((point_masks, pad_masks), axis=1)
        print(point_coords)
        print(point_labels)
        _debug_trace(_describe_debug_value("decoder_point_coords", point_coords))
        _debug_trace(_describe_debug_value("decoder_point_labels", point_labels))
        _debug_trace(_describe_debug_value("decoder_point_masks", point_masks))
        return (point_coords, point_labels, point_masks)

    def _run_decoder(
        self,
        image_outputs: dict[str, np.ndarray],
        language_outputs: dict[str, np.ndarray],
    ) -> dict[str, np.ndarray]:
        if self.decoder_model is None:
            raise RuntimeError("Decoder ONNX model has not been initialized")
        if self.current_image is None:
            raise RuntimeError("No current image has been set")

        decoder_input_names = {
            input_meta.name for input_meta in self.decoder_model.get_inputs()
        }
        def _assemble_decoder_inputs() -> dict[str, np.ndarray]:
            box_coords, box_labels, box_masks = self._build_decoder_box_inputs(
                fixed_boxes=self._DECODER_BOX_SLOTS,
            )
            point_coords, point_labels, point_masks = self._build_decoder_point_inputs(
                fixed_points=self._DECODER_POINT_SLOTS,
            )

            decoder_inputs: dict[str, np.ndarray] = {
                "original_height": np.asarray(self.current_image.shape[0], dtype=np.int64),
                "original_width": np.asarray(self.current_image.shape[1], dtype=np.int64),
                "box_coords": box_coords,
                "box_labels": box_labels,
                "box_masks": box_masks,
                "point_coords": point_coords,
                "point_labels": point_labels,
                "point_masks": point_masks,
            }

            image_input_keys = (
                "vision_pos_enc_0",
                "vision_pos_enc_1",
                "vision_pos_enc_2",
                "backbone_fpn_0",
                "backbone_fpn_1",
                "backbone_fpn_2",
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
                "language_mask": ("text_attention_mask", bool),
                "language_features": ("text_memory", np.float32),
                "language_embeds": ("text_embeds", np.float32),
            }
            for decoder_name, (language_name, cast_dtype) in language_input_mapping.items():
                if decoder_name not in decoder_input_names:
                    continue
                if language_name not in language_outputs:
                    raise RuntimeError(
                        "Missing required SAM3 language encoder output "
                        f"'{language_name}' for decoder input '{decoder_name}'"
                    )
                decoder_inputs[decoder_name] = np.asarray(language_outputs[language_name], dtype=cast_dtype)

            decoder_inputs = {
                key: value
                for key, value in decoder_inputs.items()
                if key in decoder_input_names
            }

            missing_decoder_inputs = sorted(decoder_input_names - set(decoder_inputs.keys()))
            if missing_decoder_inputs:
                raise RuntimeError(
                    "Missing SAM3 decoder inputs: "
                    f"{missing_decoder_inputs}; "
                    f"available image outputs={sorted(image_outputs.keys())}; "
                    f"available language outputs={sorted(language_outputs.keys())}"
                )

            return decoder_inputs

        decoder_inputs = _assemble_decoder_inputs()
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
                _debug_trace(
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
            _debug_trace(
                "normalize_decoder_masks resized "
                f"in=({in_width},{in_height}) out=({target_width},{target_height})"
            )

        return np.asarray(masks, dtype=bool)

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
        if masks_array.ndim == 2:
            masks_array = masks_array.reshape(1, masks_array.shape[0], masks_array.shape[1])
        masks_array = self._normalize_decoder_masks_to_original(masks_array)

        total_masks = int(masks_array.shape[0]) if masks_array.ndim >= 3 else 0
        _debug_trace(f"perform_inference total_masks={total_masks}")

        return {
            "masks": np.asarray(masks_array, dtype=bool),
            "scores": None if scores is None else np.asarray(scores, dtype=np.float32),
            "boxes": None if boxes is None else np.asarray(boxes, dtype=np.float32),
        }
