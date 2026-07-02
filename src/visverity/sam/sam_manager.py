"""SAM model management, lifecycle, and inference coordination."""

from __future__ import annotations

import platform
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import numpy as np
from PySide6.QtCore import (
    QEventLoop,
    QObject,
    QThread,
    Signal,
    Slot,
)
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QMainWindow,
    QMessageBox,
    QProgressDialog,
)

from visverity.state.app_state import AppState
from visverity.app_support import paths as app_paths
from visverity.app_support.install_python_packages import (
    InstallCanceled,
    _install_log,
    _install_log_session_header,
    install_python_packages_to_target,
)
from visverity.app_support.gpu_runtime import detect_linux_cuda_major_version
from visverity.app_support.pyenv import ensure_path_visible_to_python
from visverity.app_support.debug_trace import is_enabled as is_debug_trace_enabled
from visverity.sam.model_registry import MODEL_REGISTRY
from visverity.sam.model_spec import ArtifactSpec, ModelSpec
from visverity.sam.sam_controller import SamController
from visverity.sam.sam2_controller import SAM2Controller
from visverity.sam.sam3_controller import SAM3Controller
from visverity.ui.dialogs import LicenseAgreementDialog


# Constants
LINUX_SAM_ONNXRUNTIME_GPU_SPEC = "onnxruntime-gpu==1.21.0"
SAM_MODEL_NO_SELECTION = "No model selected"
SAM_MODEL_OPTIONS = (SAM_MODEL_NO_SELECTION, *(model.display_name for model in MODEL_REGISTRY))
SAM_MODELS_BY_DISPLAY_NAME = {model.display_name: model for model in MODEL_REGISTRY}
SAM_MODELS_BY_ID = {model.model_id: model for model in MODEL_REGISTRY}

# Settings keys for saving state
SETTINGS_SAM_MODEL = "tools/sam_model"


# Exceptions
class _CheckpointDownloadCanceled(Exception):
    """Raised when checkpoint download is canceled by user."""
    pass


class _SAMModelInitCanceled(InstallCanceled):
    """Raised when SAM model initialization is canceled by user."""
    pass


def _debug_trace(message: str) -> None:
    """Print debug trace message if debug tracing is enabled."""
    if not is_debug_trace_enabled():
        return
    print(f"[TRACE sam_manager] {message}", flush=True)


def _describe_debug_value(name: str, value: Any) -> str:
    """Describe a value for debug trace output."""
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


def _ensure_linux_sam_runtime_dependencies(
    progress_callback: Any = None,
    should_cancel: Any = None,
) -> None:
    """Install Linux CUDA runtime dependencies for SAM into the app extra_packages dir.

    Args:
        progress_callback: Optional callable(str) invoked with human-readable status
            messages from the background thread so the UI can relay them.
        should_cancel: Optional callable() that returns True if cancellation is requested.
    """
    def _status(message: str) -> None:
        _install_log(f"[status] {message}", echo=False)
        if progress_callback is not None:
            try:
                progress_callback(message)
            except Exception:
                pass

    def _is_canceled() -> bool:
        if should_cancel is None:
            return False
        try:
            return bool(should_cancel())
        except Exception:
            return False

    def _raise_if_canceled() -> None:
        if _is_canceled():
            raise _SAMModelInitCanceled("Canceled by user")

    _install_log_session_header("SAM2 Linux CUDA dependency setup")
    extra_packages_dir = app_paths.get_extra_packages_dir()
    ensure_path_visible_to_python(extra_packages_dir)

    _status("Detecting CUDA version…")
    _raise_if_canceled()
    cuda_major = detect_linux_cuda_major_version()
    if cuda_major is None or cuda_major < 12:
        detected = "none" if cuda_major is None else str(cuda_major)
        raise RuntimeError(
            "Unable to prepare Linux SAM runtime dependencies because CUDA 12 or later "
            f"could not be detected (detected: {detected})."
        )

    marker_file = extra_packages_dir / ".sam2_linux_cuda_deps_installed"
    if marker_file.exists():
        return

    _status(f"Installing {LINUX_SAM_ONNXRUNTIME_GPU_SPEC}…")
    _raise_if_canceled()
    install_python_packages_to_target(
        extra_packages_dir,
        [LINUX_SAM_ONNXRUNTIME_GPU_SPEC],
        should_cancel=should_cancel,
    )
    _status("Installing NVIDIA CUDA runtime libraries…")
    _raise_if_canceled()
    install_python_packages_to_target(
        extra_packages_dir,
        ["nvidia_cuda_runtime_cu12", "nvidia_cudnn_cu12"],
        should_cancel=should_cancel,
    )

    marker_file.write_text("ok\n", encoding="utf-8")


def _sam2_model_url(model_config: dict[str, Any], key: str) -> str:
    """Get model URL from config, with backward compatibility."""
    value = str(model_config.get(key, "")).strip()
    if value:
        return value

    # Backward compatibility with older single-file model metadata.
    if key == "onnx_decoder_url":
        fallback = str(model_config.get("onnx_url", "")).strip()
        if fallback:
            return fallback

    return ""


def _sam2_onnx_path(model_config: dict[str, Any], url_key: str) -> Path:
    """Compute ONNX checkpoint path from model config."""
    onnx_url = _sam2_model_url(model_config, url_key)
    onnx_name = Path(urlparse(onnx_url).path).name
    if not onnx_name:
        raise ValueError("Unable to determine ONNX file name from model URL")

    checkpoints_dir = app_paths.model_checkpoints_dir("sam2")
    return checkpoints_dir / onnx_name


def _sam2_license_path() -> Path:
    """Get path to SAM2 license file."""
    return Path(__file__).resolve().parent.parent / "licensing" / "sam_2_license.txt"


def _artifact_url(artifact: ArtifactSpec) -> str:
    return str(artifact.url or "").strip()


def _artifact_path(model_spec: ModelSpec, artifact: ArtifactSpec) -> Path:
    artifact_url = _artifact_url(artifact)
    artifact_name = Path(urlparse(artifact_url).path).name
    if not artifact_name:
        raise ValueError("Unable to determine artifact file name from model URL")
    checkpoints_dir = app_paths.model_checkpoints_dir(model_spec.family)
    return checkpoints_dir / artifact_name


def _artifact_download_label(model_spec: ModelSpec, artifact: ArtifactSpec) -> str:
    """Build a human-readable label for download progress messages."""
    model_label = str(model_spec.display_name).strip()
    if model_spec.family == "sam2":
        model_label = model_label.replace(" Hiera", "")
        if "(" in model_label:
            model_label = model_label.split("(", 1)[0].strip()

    artifact_label = artifact.artifact_id.replace("_", " ").strip()
    if artifact.role == "encoder" and artifact.artifact_id == "encoder":
        artifact_label = "Encoder"
    elif artifact.role == "decoder" and artifact.artifact_id == "decoder":
        artifact_label = "Decoder"
    elif artifact.role == "config":
        artifact_label = "Config"
    elif artifact.role == "data":
        artifact_label = artifact_label.title()
    else:
        artifact_label = artifact_label.title()

    return f"{model_label} {artifact_label}".strip()


def _model_loading_label(model_spec: ModelSpec) -> str:
    """Build a compact label for the model loading dialog."""
    label = str(model_spec.display_name).strip()
    if "(" in label and label.endswith(")"):
        label = label.rsplit("(", 1)[0].strip()
    return label


class _CheckpointDownloadWorker(QObject):
    """Worker thread for downloading SAM model checkpoints."""
    
    progress = Signal(int, int, str)  # (downloaded, total, message)
    failed = Signal(str)
    finished = Signal(str)  # (path)
    canceled = Signal()

    def __init__(self, url: str, target_path: Path, display_label: str) -> None:
        super().__init__()
        self._url = url
        self._target_path = target_path
        self._display_label = display_label
        self._cancel_requested = False

    @Slot()
    def run(self) -> None:
        temp_path = self._target_path.with_suffix(f"{self._target_path.suffix}.part")
        downloaded = 0
        total = 0

        def _format_progress_message(prefix: str) -> str:
            downloaded_mb = downloaded / (1024 * 1024)
            if total > 0:
                total_mb = total / (1024 * 1024)
                return (
                    f"{prefix} {self._display_label}... "
                    f"({downloaded_mb:.1f} MB / {total_mb:.1f} MB)"
                )
            return f"{prefix} {self._display_label}... ({downloaded_mb:.1f} MB downloaded)"

        try:
            self._target_path.parent.mkdir(parents=True, exist_ok=True)
            resume_from = temp_path.stat().st_size if temp_path.exists() else 0
            request_headers = {"User-Agent": "VisVerity/0.1"}
            if resume_from > 0:
                request_headers["Range"] = f"bytes={resume_from}-"

            request = Request(self._url, headers=request_headers)
            response = urlopen(request, timeout=120)
            response_status = int(getattr(response, "status", 200) or 200)

            # If the server ignores Range, restart from scratch to avoid corrupt output.
            if resume_from > 0 and response_status != 206:
                response.close()
                temp_path.unlink(missing_ok=True)
                resume_from = 0
                request = Request(self._url, headers={"User-Agent": "VisVerity/0.1"})
                response = urlopen(request, timeout=120)
                response_status = int(getattr(response, "status", 200) or 200)

            file_mode = "ab" if resume_from > 0 and response_status == 206 else "wb"

            with response, temp_path.open(file_mode) as output:
                content_length = response.headers.get("Content-Length", "0")
                reported_length = int(content_length) if content_length.isdigit() else 0
                total = (resume_from + reported_length) if reported_length > 0 else 0
                downloaded = resume_from
                if resume_from > 0:
                    self.progress.emit(
                        downloaded,
                        total,
                        _format_progress_message("Resuming"),
                    )
                else:
                    self.progress.emit(0, total, _format_progress_message("Downloading"))

                while True:
                    if self._cancel_requested:
                        raise _CheckpointDownloadCanceled()

                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break

                    output.write(chunk)
                    downloaded += len(chunk)
                    self.progress.emit(
                        downloaded,
                        total,
                        _format_progress_message("Downloading"),
                    )

            temp_path.replace(self._target_path)
            self.finished.emit(str(self._target_path))
        except HTTPError as exc:
            self.failed.emit(f"Failed to download checkpoint:\n{exc}")
        except _CheckpointDownloadCanceled:
            # Keep the partial file so a later attempt can resume.
            self.canceled.emit()
        except Exception as exc:
            self.failed.emit(f"Failed to download checkpoint:\n{exc}")

    @Slot()
    def request_cancel(self) -> None:
        self._cancel_requested = True


class _SAMModelInitWorker(QObject):
    """Worker thread for initializing a SAM model controller."""
    
    finished = Signal()
    failed = Signal(str)
    canceled = Signal()
    status = Signal(str)

    def __init__(self, controller: SamController) -> None:
        super().__init__()
        self._controller = controller
        self._cancel_event = threading.Event()

    @Slot()
    def cancel(self) -> None:
        self._cancel_event.set()

    def is_canceled(self) -> bool:
        return self._cancel_event.is_set()

    @Slot()
    def run(self) -> None:
        try:
            platform_name = platform.system().lower()
            if platform_name == "linux":
                _ensure_linux_sam_runtime_dependencies(
                    progress_callback=self.status.emit,
                    should_cancel=self.is_canceled,
                )
            if self.is_canceled():
                self.canceled.emit()
                return
            self.status.emit("Loading SAM model…")
            self._controller.init_model()
            if self.is_canceled():
                self.canceled.emit()
                return
            self.finished.emit()
        except _SAMModelInitCanceled:
            self.canceled.emit()
        except Exception as exc:
            self.failed.emit(str(exc))


class SAMManager(QObject):
    """Manages SAM model lifecycle: selection, licensing, downloads, async initialization."""

    model_ready = Signal(str)  # model_name
    model_loading = Signal(str)  # model_name
    model_failed = Signal(str)  # error message
    model_canceled = Signal()

    def __init__(
        self,
        app_state: AppState,
        parent: QObject | None = None,
        *,
        set_runtime_sam_state: Callable[[QMainWindow, SamController | None, bool], None] | None = None,
    ) -> None:
        """Initialize SAM manager.

        Args:
            app_state: Application state object for storing model selection.
            parent: Optional parent QObject.
        """
        super().__init__(parent)
        self._app_state = app_state
        self._current_controller: SamController | None = None
        self._loaded_model_id: str | None = None
        self._is_loading = False
        self._load_thread: QThread | None = None
        self._load_worker: _SAMModelInitWorker | None = None
        self._load_bridge: QObject | None = None
        self._load_status_bridge: QObject | None = None
        self._load_progress_dialog: QProgressDialog | None = None
        self._set_runtime_sam_state = set_runtime_sam_state
        self._syncing_model_state = False
        self._last_selected_model = str(self._app_state.sam.sam_model)
        self._model_change_loading_enabled = True
        self._wire()

    def _wire(self) -> None:
        # Listen for SAM prompt changes
        self._app_state.sam.promptChanged.connect(self.on_prompt_changed)
        # Listen for selected model changes from UI state.
        self._app_state.sam.modelChanged.connect(self._on_selected_model_changed)

    @Slot(str)
    def _on_selected_model_changed(self, model_name: str) -> None:
        if self._syncing_model_state:
            return

        if not self._model_change_loading_enabled:
            self._last_selected_model = str(model_name)
            return

        window = self.parent()
        if not isinstance(window, QMainWindow):
            self._last_selected_model = str(model_name)
            return

        previous_model = self._last_selected_model
        accepted = self.select_model(window, model_name)
        if accepted:
            self._last_selected_model = str(self._app_state.sam.sam_model)
            return

        if previous_model != model_name:
            self._syncing_model_state = True
            try:
                self._app_state.sam.sam_model = previous_model
            finally:
                self._syncing_model_state = False

    def set_model_change_loading_enabled(self, enabled: bool) -> None:
        """Enable or disable auto-loading in response to modelChanged signals."""
        self._model_change_loading_enabled = bool(enabled)
        
    def _set_runtime_state(
        self,
        window: QMainWindow,
        controller: SamController | None,
        loading: bool,
    ) -> None:
        callback = self._set_runtime_sam_state
        if callback is not None:
            callback(window, controller, loading)

    def _teardown_controller(self, controller: SamController | None, *, reason: str) -> None:
        if controller is None:
            return
        teardown_fn = getattr(controller, "teardown", None)
        if not callable(teardown_fn):
            return
        try:
            teardown_fn()
            _debug_trace(f"controller teardown completed reason={reason}")
        except Exception as exc:
            _debug_trace(
                "controller teardown failed "
                f"reason={reason} error={type(exc).__name__}: {exc}"
            )

    def is_model_ready(self) -> bool:
        """Check if a SAM model is ready for use."""
        return (
            self._current_controller is not None
            and self._current_controller.model is not None
            and not self._is_loading
        )

    def is_loading(self) -> bool:
        """Check if a model is currently loading."""
        return self._is_loading

    def get_model(self) -> SamController | None:
        """Get the current SAM controller, or None if not ready."""
        return self._current_controller if self.is_model_ready() else None

    def select_model(self, window: QMainWindow, model_name: str) -> bool:
        """Select and load a SAM model.

        Handles license acceptance, ONNX file download, and async initialization.

        Args:
            window: Main window for dialogs.
            model_name: Display name of model to load.

        Returns:
            True if model is now ready or will be ready asynchronously, False if error.
        """
        if model_name == SAM_MODEL_NO_SELECTION:
            return self._select_no_model()

        model_spec = SAM_MODELS_BY_DISPLAY_NAME.get(model_name)
        if model_spec is None:
            QMessageBox.warning(window, "SAM", f"Unknown SAM model selection: {model_name}")
            return False

        if not self._ensure_license_accepted(window, model_spec):
            return False

        if self._is_model_already_loaded(model_spec):
            return True

        artifact_paths = self._ensure_model_artifacts_available(window, model_spec)
        if artifact_paths is None:
            return False

        controller = self._build_controller(model_spec, artifact_paths)
        if controller is None:
            QMessageBox.warning(
                window,
                "SAM",
                f"Model family '{model_spec.family}' is not wired to a runtime controller yet.",
            )
            return False

        previous_controller = self._current_controller
        self._teardown_controller(previous_controller, reason="select_model_switch")
        self._current_controller = None
        self._loaded_model_id = None
        self._is_loading = True
        self._syncing_model_state = True
        try:
            self._app_state.sam.sam_model = model_name
        finally:
            self._syncing_model_state = False
        self._last_selected_model = str(model_name)
        self.model_loading.emit(model_name)
        self._start_init_async(window, controller, model_spec)
        return True

    def ensure_selected_model_ready(self, window: QMainWindow) -> bool:
        """Ensure the selected SAM model is ready before prompt/inference actions."""
        model_name = (self._app_state.sam.sam_model or "").strip()
        if model_name == SAM_MODEL_NO_SELECTION:
            QMessageBox.information(window, "SAM", "Select a SAM model before using the SAM tool.")
            return False

        if self.is_loading():
            window.statusBar().showMessage("SAM model is still loading, please wait...", 3000)
            return False

        if self.is_model_ready():
            return True

        return self.select_model(window, model_name)

    def reset_pending_preview(self) -> bool:
        """Clear pending SAM preview mask/prompts and controller prompts.

        Returns True when preview state was changed.
        """
        has_pending_mask = (
            isinstance(self._app_state.sam.sam_current_masks, np.ndarray)
            and self._app_state.sam.sam_current_masks.ndim == 3
            and self._app_state.sam.sam_current_masks.shape[0] > 0
        )
        has_pending_prompts = bool(self._app_state.sam.sam_point_prompts)
        has_pending_box = (
            isinstance(self._app_state.sam.sam_box_prompt, tuple)
            and len(self._app_state.sam.sam_box_prompt) == 4
        )
        if not has_pending_mask and not has_pending_prompts and not has_pending_box:
            return False

        self.clear_prompts()
        self._app_state.sam.sam_current_masks = None
        self._app_state.sam.sam_current_scores = []
        self._app_state.sam.sam_review_selection = []
        self._app_state.sam.sam_review_active_mask_index = None
        self._app_state.sam.sam_point_prompts = []
        self._app_state.sam.sam_box_prompt = None
        return True

    def cancel_loading(self) -> None:
        """Cancel an in-progress model load."""
        if self._load_worker is not None:
            self._load_worker.cancel()

    @Slot()
    def shutdown(self) -> None:
        """Stop background SAM loading work before application teardown."""
        self.cancel_loading()
        if isinstance(self._load_progress_dialog, QProgressDialog):
            self._load_progress_dialog.close()
            self._load_progress_dialog = None
        thread = self._load_thread
        if thread is not None:
            if thread.isRunning():
                thread.quit()
                if not thread.wait(5000):
                    thread.terminate()
                    thread.wait(2000)

        self._teardown_controller(self._current_controller, reason="shutdown")
        self._current_controller = None
        self._loaded_model_id = None

        self._load_thread = None
        self._load_worker = None
        self._load_bridge = None
        self._load_status_bridge = None

    def clear_prompts(self) -> None:
        """Clear SAM prompts from the current model."""
        if self._current_controller is not None:
            self._current_controller.clear_prompts()

    def on_prompt_changed(self, prompt_text: str) -> None:
        """Store a SAM text prompt and rerun inference when current prompts allow it."""
        if not self.is_model_ready():
            return

        controller = self._current_controller
        if controller is None or controller.model is None:
            return

        try:
            controller.set_text_prompt(prompt_text)
        except Exception:
            return

        self._run_inference_with_current_state(controller, error_context="submit_text_prompt")

    def add_point_prompt(self, x: float, y: float, label: str) -> None:
        """Add a point prompt and run SAM inference, updating SAMState reactively.
        
        Args:
            x: X coordinate of point.
            y: Y coordinate of point.
            label: Label for point ("pos" or "neg").
        """
        if self._app_state.selection.selected_image_path is None:
            return
        
        if not self.is_model_ready():
            return
        
        controller = self._current_controller
        if controller is None or controller.model is None:
            return
        
        normalized_label = "neg" if label == "neg" else "pos"
        prompts = list(self._app_state.sam.sam_point_prompts or [])
        prompts.append((float(x), float(y), normalized_label))
        
        try:
            controller.add_point_prompt((float(x), float(y)), normalized_label)
        except Exception:
            return
        
        # Update SAMState to reflect new prompts (triggers signal)
        self._app_state.sam.sam_point_prompts = prompts
        
        # Prepare image and run inference
        self._run_inference_with_current_state(controller, error_context="add_point_prompt")

    def add_box_prompt(self, x0: float, y0: float, x1: float, y1: float, label: str) -> None:
        """Add a box prompt and run SAM inference, updating SAMState reactively.
        
        Args:
            x0, y0, x1, y1: Coordinates of box.
            label: Box label ("pos" or "neg").
        """
        if self._app_state.selection.selected_image_path is None:
            return
        
        if not self.is_model_ready():
            return
        
        controller = self._current_controller
        if controller is None or controller.model is None:
            return
        
        box_prompt = (float(x0), float(y0), float(x1), float(y1))
        normalized_label = "neg" if label == "neg" else "pos"
        
        try:
            controller.add_box_prompt(box_prompt, normalized_label)
        except Exception:
            return
        
        # Update SAMState to reflect new box prompt (triggers signal)
        self._app_state.sam.sam_box_prompt = box_prompt
        
        # Prepare image and run inference
        self._run_inference_with_current_state(controller, error_context="add_box_prompt")

    # Private methods



    
    def _run_inference_with_current_state(self, controller: SamController, *, error_context: str) -> None:
        selected_image_path = self._app_state.selection.selected_image_path
        if selected_image_path is None:
            return
        pipeline_start = time.perf_counter()
        
        try:
            text_prompt_start = time.perf_counter()
            controller.set_text_prompt(self._app_state.sam.sam_prompt)
            _debug_trace(
                f"timing manager_set_text_prompt_ms={(time.perf_counter() - text_prompt_start) * 1000.0:.3f}"
            )
            set_image_start = time.perf_counter()
            controller.set_current_image(selected_image_path)
            _debug_trace(
                f"timing manager_set_current_image_ms={(time.perf_counter() - set_image_start) * 1000.0:.3f}"
            )
            perform_inference_start = time.perf_counter()
            prediction = controller.perform_inference()
            _debug_trace(
                "timing manager_controller_perform_inference_ms="
                f"{(time.perf_counter() - perform_inference_start) * 1000.0:.3f}"
            )
        except Exception as e:
            _debug_trace(f"SAM inference exception in {error_context} {e!r}")
            QMessageBox.critical(None, "SAM Inference Error", str(e))
            return

        extraction_start = time.perf_counter()
        extract_masks_fn = getattr(controller, "extract_masks_from_prediction", None)
        if callable(extract_masks_fn):
            masks_array, scores_array = extract_masks_fn(prediction)
        else:
            masks_array, scores_array = self._extract_masks_from_prediction(prediction)
        _debug_trace(
            f"timing manager_extract_masks_ms={(time.perf_counter() - extraction_start) * 1000.0:.3f}"
        )
        if masks_array is None or masks_array.ndim != 3 or masks_array.shape[0] == 0:
            self._app_state.sam.sam_current_masks = None
            self._app_state.sam.sam_current_scores = []
            self._app_state.sam.sam_review_selection = []
            self._app_state.sam.sam_review_active_mask_index = None
            _debug_trace(
                f"timing manager_pipeline_total_ms={(time.perf_counter() - pipeline_start) * 1000.0:.3f}"
            )
            return

        state_publish_start = time.perf_counter()
        # Reset selection first so UI sync repopulates it from the latest rows.
        self._app_state.sam.sam_review_selection = []
        self._app_state.sam.sam_review_active_mask_index = None
        self._app_state.sam.sam_current_masks = np.array(masks_array, dtype=np.uint8, copy=True)
        all_scores: list[float] = []
        if isinstance(scores_array, np.ndarray) and scores_array.size > 0:
            all_scores = [
                coerced
                for coerced in (self._coerce_sam_score(score) for score in scores_array)
                if coerced is not None
            ]
        self._app_state.sam.sam_current_scores = all_scores
        _debug_trace(
            f"timing manager_publish_sam_state_ms={(time.perf_counter() - state_publish_start) * 1000.0:.3f}"
        )
        _debug_trace(
            f"timing manager_pipeline_total_ms={(time.perf_counter() - pipeline_start) * 1000.0:.3f}"
        )

    @staticmethod
    def _coerce_sam_score(value: Any) -> float | None:
        """Coerce a value to a valid SAM score (float or None)."""
        if isinstance(value, bool):
            return None
        try:
            score = float(value)
        except (TypeError, ValueError):
            return None
        if not np.isfinite(score):
            return None
        return score

    @staticmethod
    def _extract_masks_from_prediction(prediction: Any) -> tuple[np.ndarray | None, np.ndarray | None]:
        """Extract controller-selected preview masks and optional scores."""
        masks: Any = None
        scores: Any = None
        
        _debug_trace(_describe_debug_value("prediction", prediction))
        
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
            _debug_trace("_extract_masks_from_prediction masks=None")
            return (None, None)
        
        masks_array = np.asarray(masks)
        _debug_trace(_describe_debug_value("masks_array", masks_array))
        if masks_array.ndim == 4 and masks_array.shape[1] == 1:
            masks_array = masks_array[:, 0]
            _debug_trace(_describe_debug_value("masks_array_channel_squeezed", masks_array))
        if masks_array.ndim == 2:
            masks_array = masks_array.reshape(1, masks_array.shape[0], masks_array.shape[1])
            _debug_trace(_describe_debug_value("masks_array_single_expanded", masks_array))
        if masks_array.ndim != 3:
            _debug_trace(f"_extract_masks_from_prediction unsupported_ndim={masks_array.ndim}")
            return (None, None)

        masks_result = np.array(masks_array > 0, dtype=np.uint8, copy=True)
        score_array: np.ndarray | None = None
        if scores is not None:
            score_array = np.asarray(scores).reshape(-1)
            _debug_trace(_describe_debug_value("score_array", score_array))
            if score_array.size >= masks_result.shape[0]:
                score_array = score_array[: masks_result.shape[0]]
            elif score_array.size == 0:
                score_array = None
            else:
                # Keep score alignment strict; partial score vectors are ignored.
                score_array = None

        _debug_trace(_describe_debug_value("masks_result", masks_result))
        return (masks_result, score_array)

    def _select_no_model(self) -> bool:
        """Deselect the current model."""
        self._teardown_controller(self._current_controller, reason="select_no_model")
        self._current_controller = None
        self._loaded_model_id = None
        self._is_loading = False
        self._syncing_model_state = True
        try:
            self._app_state.sam.sam_model = SAM_MODEL_NO_SELECTION
        finally:
            self._syncing_model_state = False
        self._last_selected_model = SAM_MODEL_NO_SELECTION
        return True

    def _is_model_already_loaded(self, model_spec: ModelSpec) -> bool:
        """Check if the requested model is already loaded and ready."""
        if self._current_controller is None or self._current_controller.model is None:
            return False

        return self._loaded_model_id == model_spec.model_id

    def _ensure_license_accepted(self, window: QMainWindow, model_spec: ModelSpec) -> bool:
        """Ensure required SAM model license has been accepted by user."""
        from PySide6.QtCore import QSettings

        settings = QSettings()
        if settings.value(model_spec.license.settings_key, False, type=bool):
            return True

        self._show_license_intro_dialog(window, model_spec)

        accepted = self._show_license_agreement_dialog(
            window,
            f"{model_spec.display_name} License Agreement",
            model_spec.license.license_path,
        )
        if accepted:
            settings.setValue(model_spec.license.settings_key, True)

        return accepted

    @staticmethod
    def _show_license_intro_dialog(window: QMainWindow, model_spec: ModelSpec) -> None:
        """Show introductory license dialog."""
        dialog = QMessageBox(window)
        dialog.setWindowTitle(f"{model_spec.display_name} License")
        dialog.setIcon(QMessageBox.Icon.Information)
        dialog.setText(
            f"To use {model_spec.display_name} you must first agree to its license."
        )
        dialog.setStandardButtons(QMessageBox.StandardButton.NoButton)
        continue_button = dialog.addButton("Continue", QMessageBox.ButtonRole.AcceptRole)
        dialog.setDefaultButton(continue_button)
        dialog.exec()

    @staticmethod
    def _show_license_agreement_dialog(
        window: QMainWindow, title: str, license_path: Path
    ) -> bool:
        """Show license agreement dialog and return whether accepted."""
        try:
            license_text = license_path.read_text(encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(window, title, f"Unable to read license text:\n{exc}")
            return False

        dialog = LicenseAgreementDialog(title, license_text, parent=window)
        return dialog.exec() == dialog.DialogCode.Accepted

    def _ensure_model_artifacts_available(
        self, window: QMainWindow, model_spec: ModelSpec
    ) -> dict[str, Path] | None:
        """Ensure all model artifacts are available locally."""
        artifact_paths: dict[str, Path] = {}
        for artifact in model_spec.artifacts:
            artifact_path = self._ensure_artifact_available(window, model_spec, artifact)
            if artifact_path is None:
                return None
            artifact_paths[artifact.artifact_id] = artifact_path
        return artifact_paths

    @staticmethod
    def _ensure_artifact_available(
        window: QMainWindow,
        model_spec: ModelSpec,
        artifact: ArtifactSpec,
    ) -> Path | None:
        """Ensure a single model artifact is available, downloading if necessary."""
        artifact_path = _artifact_path(model_spec, artifact)
        if artifact_path.exists():
            return artifact_path

        artifact_url = _artifact_url(artifact)
        if not artifact_url:
            QMessageBox.critical(
                window,
                "SAM",
                f"Model artifact URL is missing: {model_spec.display_name} / {artifact.artifact_id}",
            )
            return None

        display_label = f"{model_spec.display_name} {artifact.artifact_id}"

        progress_dialog = QProgressDialog(
            f"Preparing {display_label} download...", "Cancel", 0, 0, window
        )
        progress_dialog.setWindowTitle("SAM Model Download")
        progress_dialog.setWindowModality(__import__('PySide6.QtCore', fromlist=['Qt']).Qt.WindowModality.WindowModal)
        progress_dialog.setAutoClose(False)
        progress_dialog.setAutoReset(False)
        progress_dialog.setMinimumDuration(0)
        progress_dialog.setValue(0)

        thread = QThread(window)
        worker = _CheckpointDownloadWorker(artifact_url, artifact_path, _artifact_download_label(model_spec, artifact))
        worker.moveToThread(thread)
        loop = QEventLoop(window)

        result: dict[str, Any] = {"path": None, "error": None, "canceled": False}

        class _DownloadUiBridge(QObject):
            @Slot(int, int, str)
            def on_progress(self, value: int, total: int, message: str) -> None:
                if total > 0:
                    if progress_dialog.maximum() != total:
                        progress_dialog.setRange(0, total)
                    progress_dialog.setValue(max(0, min(value, total)))
                else:
                    progress_dialog.setRange(0, 0)
                progress_dialog.setLabelText(message)

            @Slot(str)
            def on_failed(self, message: str) -> None:
                result["error"] = message
                progress_dialog.close()
                loop.quit()

            @Slot(str)
            def on_finished(self, downloaded_path: str) -> None:
                result["path"] = downloaded_path
                progress_dialog.close()
                loop.quit()

            @Slot()
            def on_canceled(self) -> None:
                result["canceled"] = True
                progress_dialog.close()
                loop.quit()

        bridge = _DownloadUiBridge(window)

        from PySide6.QtCore import Qt
        thread.started.connect(worker.run)
        worker.progress.connect(bridge.on_progress)
        worker.failed.connect(bridge.on_failed)
        worker.finished.connect(bridge.on_finished)
        worker.canceled.connect(bridge.on_canceled)
        # DirectConnection is required: worker.run() is a blocking loop that never
        # yields to the worker thread's event loop, so a queued connection would
        # never deliver the cancel signal and the flag would never be set.
        progress_dialog.canceled.connect(
            worker.request_cancel, Qt.ConnectionType.DirectConnection
        )

        thread.start()
        progress_dialog.show()
        loop.exec()

        thread.quit()
        thread.wait()
        worker.deleteLater()
        thread.deleteLater()
        progress_dialog.deleteLater()

        if result["error"] is not None:
            QMessageBox.critical(window, "SAM", str(result["error"]))
            return None

        if result["canceled"]:
            return None

        downloaded = result["path"]
        return Path(downloaded) if isinstance(downloaded, str) and downloaded else None

    def _build_controller(
        self,
        model_spec: ModelSpec,
        artifact_paths: dict[str, Path],
    ) -> SamController | None:
        """Create a runtime controller for a model spec when supported."""
        if model_spec.family == "sam2":
            encoder_path = artifact_paths.get("encoder")
            decoder_path = artifact_paths.get("decoder")
            if encoder_path is None or decoder_path is None:
                return None

            return SAM2Controller(
                config=model_spec.model_id,
                encoder_checkpoint_path=encoder_path,
                decoder_checkpoint_path=decoder_path,
            )

        if model_spec.family == "sam3":
            config_path = artifact_paths.get("config")
            image_encoder_path = artifact_paths.get("image_encoder")
            image_encoder_data_path = artifact_paths.get("image_encoder_data")
            text_encoder_path = artifact_paths.get("text_encoder") or artifact_paths.get("language_encoder")
            text_encoder_data_path = artifact_paths.get("text_encoder_data") or artifact_paths.get("language_encoder_data")
            decoder_path = artifact_paths.get("decoder")
            decoder_data_path = artifact_paths.get("decoder_data")

            if (
                config_path is None
                or image_encoder_path is None
                or text_encoder_path is None
                or decoder_path is None
            ):
                return None

            return SAM3Controller(
                config_path=config_path,
                image_encoder_checkpoint_path=image_encoder_path,
                image_encoder_data_path=image_encoder_data_path,
                language_encoder_checkpoint_path=text_encoder_path,
                language_encoder_data_path=text_encoder_data_path,
                decoder_checkpoint_path=decoder_path,
                decoder_data_path=decoder_data_path,
            )

        return None

    def _start_init_async(
        self, window: QMainWindow, controller: SamController, model_spec: ModelSpec
    ) -> None:
        """Start async model initialization in background thread."""
        model_name = _model_loading_label(model_spec)
        progress_dialog = QProgressDialog(
            f"Loading SAM model: {model_name}…", "Cancel", 0, 0, window
        )
        progress_dialog.setObjectName("_sam2LoadProgressDialog")
        progress_dialog.setWindowTitle("Loading SAM Model")
        from PySide6.QtCore import Qt
        progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        progress_dialog.setAutoClose(False)
        progress_dialog.setAutoReset(False)
        progress_dialog.setMinimumDuration(0)
        progress_dialog.setValue(0)
        progress_dialog.setMinimumWidth(480)
        self._load_progress_dialog = progress_dialog

        thread = QThread()
        worker = _SAMModelInitWorker(controller)
        worker.moveToThread(thread)

        class _LoadBridge(QObject):
            @Slot()
            def on_finished(inner_self) -> None:
                self._current_controller = controller
                self._loaded_model_id = model_spec.model_id
                self._is_loading = False
                self._set_runtime_state(window, controller, False)
                progress_dialog.close()
                self._load_progress_dialog = None
                window.statusBar().showMessage(f"SAM model ready: {model_name}", 5000)
                thread.quit()
                self.model_ready.emit(model_name)
                inner_self.deleteLater()

            @Slot()
            def on_canceled(inner_self) -> None:
                self._teardown_controller(controller, reason="init_canceled")
                self._current_controller = None
                self._loaded_model_id = None
                self._is_loading = False
                self._set_runtime_state(window, None, False)
                progress_dialog.close()
                self._load_progress_dialog = None
                window.statusBar().showMessage("SAM model loading canceled.", 4000)
                thread.quit()
                self.model_canceled.emit()
                inner_self.deleteLater()

            @Slot(str)
            def on_failed(inner_self, error_msg: str) -> None:
                _debug_trace(f"model init failed error={error_msg}")
                self._teardown_controller(controller, reason="init_failed")
                self._current_controller = None
                self._loaded_model_id = None
                self._is_loading = False
                self._set_runtime_state(window, None, False)
                progress_dialog.close()
                self._load_progress_dialog = None
                window.statusBar().showMessage("SAM model loading failed.", 4000)
                QMessageBox.critical(window, "SAM Model Load Error", error_msg)
                thread.quit()
                self.model_failed.emit(error_msg)
                inner_self.deleteLater()

        class _StatusBridge(QObject):
            @Slot(str)
            def on_status(inner_self, message: str) -> None:
                progress_dialog.setLabelText(message)

            @Slot()
            def on_cancel_requested(inner_self) -> None:
                progress_dialog.setLabelText("Canceling SAM model load…")
                worker.cancel()

        status_bridge = _StatusBridge()
        bridge = _LoadBridge()

        self._load_thread = thread
        self._load_worker = worker
        self._load_bridge = bridge
        self._load_status_bridge = status_bridge

        progress_dialog.canceled.connect(status_bridge.on_cancel_requested)
        thread.started.connect(worker.run)
        worker.status.connect(status_bridge.on_status)
        worker.canceled.connect(bridge.on_canceled)
        worker.finished.connect(bridge.on_finished)
        worker.failed.connect(bridge.on_failed)

        def _on_thread_finished() -> None:
            self._load_thread = None
            self._load_worker = None
            self._load_bridge = None
            self._load_status_bridge = None
            if isinstance(self._load_progress_dialog, QProgressDialog):
                self._load_progress_dialog.close()
            self._load_progress_dialog = None

        thread.finished.connect(_on_thread_finished)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.start()
