"""SAM2 model management, lifecycle, and inference coordination."""

from __future__ import annotations

import platform
import threading
from pathlib import Path
from typing import Any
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

from visverity.app_state import AppState
from visverity.app_support import paths as app_paths
from visverity.app_support.install_python_packages import (
    InstallCanceled,
    _install_log,
    _install_log_session_header,
    install_python_packages_to_target,
)
from visverity.app_support.gpu_runtime import detect_linux_cuda_major_version
from visverity.app_support.pyenv import ensure_path_visible_to_python
from visverity.debug_trace import is_enabled as is_debug_trace_enabled
from visverity.sam.sam2.sam2_controller import SAM2Controller
from visverity.sam.sam2.sam2_models import SAM2_MODELS
from visverity.ui.dialogs import LicenseAgreementDialog


# Constants
SAM_MODEL_NO_SELECTION = "No model selected"
SAM_MODEL_OPTIONS = (SAM_MODEL_NO_SELECTION, *(model["display_name"] for model in SAM2_MODELS.values()))
SAM2_MODELS_BY_DISPLAY_NAME = {
    model["display_name"]: model for model in SAM2_MODELS.values()
}
SETTINGS_ACCEPTED_SAM2_LICENSE = "licenses/accepted_sam2"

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

    _status("Installing onnxruntime-gpu…")
    _raise_if_canceled()
    install_python_packages_to_target(
        extra_packages_dir,
        ["onnxruntime-gpu"],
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


class _CheckpointDownloadWorker(QObject):
    """Worker thread for downloading SAM2 checkpoint files."""
    
    progress = Signal(int, int, str)  # (downloaded, total, message)
    failed = Signal(str)
    finished = Signal(str)  # (path)
    canceled = Signal()

    def __init__(self, url: str, target_path: Path) -> None:
        super().__init__()
        self._url = url
        self._target_path = target_path
        self._cancel_requested = False

    @Slot()
    def run(self) -> None:
        temp_path = self._target_path.with_suffix(f"{self._target_path.suffix}.part")
        downloaded = 0
        total = 0

        try:
            self._target_path.parent.mkdir(parents=True, exist_ok=True)
            resume_from = temp_path.stat().st_size if temp_path.exists() else 0
            request_headers = {"User-Agent": "Visverity/0.1"}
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
                request = Request(self._url, headers={"User-Agent": "Visverity/0.1"})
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
                        f"Resuming SAM2 checkpoint download... ({downloaded // (1024 * 1024)} MB)",
                    )
                else:
                    self.progress.emit(0, total, "Downloading SAM2 checkpoint...")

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
                        f"Downloading SAM2 checkpoint... ({downloaded // (1024 * 1024)} MB)",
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
    """Worker thread for initializing SAM2 model."""
    
    finished = Signal()
    failed = Signal(str)
    canceled = Signal()
    status = Signal(str)

    def __init__(self, controller: SAM2Controller) -> None:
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
    """Manages SAM2 model lifecycle: selection, licensing, downloads, async initialization."""

    model_ready = Signal(str)  # model_name
    model_loading = Signal(str)  # model_name
    model_failed = Signal(str)  # error message
    model_canceled = Signal()

    def __init__(self, app_state: AppState, parent: QObject | None = None) -> None:
        """Initialize SAM manager.

        Args:
            app_state: Application state object for storing model selection.
            parent: Optional parent QObject.
        """
        super().__init__(parent)
        self._app_state = app_state
        self._current_controller: SAM2Controller | None = None
        self._is_loading = False
        self._load_thread: QThread | None = None
        self._load_worker: _SAMModelInitWorker | None = None
        self._load_bridge: QObject | None = None
        self._load_status_bridge: QObject | None = None
        self._load_progress_dialog: QProgressDialog | None = None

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

    def get_model(self) -> SAM2Controller | None:
        """Get the current SAM2 controller, or None if not ready."""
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

        model_config = SAM2_MODELS_BY_DISPLAY_NAME.get(model_name)
        if model_config is None:
            QMessageBox.warning(window, "SAM", f"Unknown SAM 2 model selection: {model_name}")
            return False

        if not self._ensure_license_accepted(window):
            return False

        if self._is_model_already_loaded(model_name, model_config):
            return True

        onnx_paths = self._ensure_onnx_files_available(window, model_config)
        if onnx_paths is None:
            return False

        encoder_path, decoder_path = onnx_paths
        controller = SAM2Controller(
            config=str(model_config.get("config", model_name)),
            encoder_checkpoint_path=encoder_path,
            decoder_checkpoint_path=decoder_path,
        )

        self._current_controller = None
        self._is_loading = True
        self._app_state.sam.sam_model = model_name
        self.model_loading.emit(model_name)
        self._start_init_async(window, controller, model_name)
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
            isinstance(self._app_state.sam.sam_current_mask, np.ndarray)
            and self._app_state.sam.sam_current_mask.ndim == 2
        )
        has_pending_prompts = bool(self._app_state.sam.sam_point_prompts)
        has_pending_box = (
            isinstance(self._app_state.sam.sam_box_prompt, tuple)
            and len(self._app_state.sam.sam_box_prompt) == 4
        )
        if not has_pending_mask and not has_pending_prompts and not has_pending_box:
            return False

        self.clear_prompts()
        self._app_state.sam.sam_current_mask = None
        self._app_state.sam.sam_current_score = None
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
        if thread is None:
            return

        if thread.isRunning():
            thread.quit()
            if not thread.wait(5000):
                thread.terminate()
                thread.wait(2000)

        self._load_thread = None
        self._load_worker = None
        self._load_bridge = None
        self._load_status_bridge = None

    def clear_prompts(self) -> None:
        """Clear SAM prompts from the current model."""
        if self._current_controller is not None:
            self._current_controller.clear_prompts()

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
        image = QImage(str(self._app_state.selection.selected_image_path))
        image_array = self._qimage_to_rgb_array(image)
        if image_array is None:
            return
        
        try:
            _debug_trace(_describe_debug_value("sam_image_array", image_array))
            controller.set_current_image(image_array)
            prediction = controller.perform_inference()
        except Exception:
            _debug_trace(f"SAM inference exception in add_point_prompt")
            return
        
        # Extract best mask and update SAMState reactively
        best_mask, best_score = self._extract_best_mask_from_prediction(prediction)
        if best_mask is None or best_mask.ndim != 2 or not np.any(best_mask > 0):
            self._app_state.sam.sam_current_mask = None
            self._app_state.sam.sam_current_score = None
            return
        
        self._app_state.sam.sam_current_mask = np.array(best_mask, dtype=np.uint8, copy=True)
        self._app_state.sam.sam_current_score = self._coerce_sam_score(best_score)

    def add_box_prompt(self, x0: float, y0: float, x1: float, y1: float) -> None:
        """Add a box prompt and run SAM inference, updating SAMState reactively.
        
        Args:
            x0, y0, x1, y1: Coordinates of box.
        """
        if self._app_state.selection.selected_image_path is None:
            return
        
        if not self.is_model_ready():
            return
        
        controller = self._current_controller
        if controller is None or controller.model is None:
            return
        
        box_prompt = (float(x0), float(y0), float(x1), float(y1))
        
        try:
            controller.clear_box_prompts()
            controller.add_box_prompt(box_prompt)
        except Exception:
            return
        
        # Update SAMState to reflect new box prompt (triggers signal)
        self._app_state.sam.sam_box_prompt = box_prompt
        
        # Prepare image and run inference
        image = QImage(str(self._app_state.selection.selected_image_path))
        image_array = self._qimage_to_rgb_array(image)
        if image_array is None:
            return
        
        try:
            _debug_trace(_describe_debug_value("sam_image_array", image_array))
            controller.set_current_image(image_array)
            prediction = controller.perform_inference()
        except Exception:
            _debug_trace(f"SAM inference exception in add_box_prompt")
            return
        
        # Extract best mask and update SAMState reactively
        best_mask, best_score = self._extract_best_mask_from_prediction(prediction)
        if best_mask is None or best_mask.ndim != 2 or not np.any(best_mask > 0):
            self._app_state.sam.sam_current_mask = None
            self._app_state.sam.sam_current_score = None
            return
        
        self._app_state.sam.sam_current_mask = np.array(best_mask, dtype=np.uint8, copy=True)
        self._app_state.sam.sam_current_score = self._coerce_sam_score(best_score)

    # Private methods

    @staticmethod
    def _qimage_to_rgb_array(image: QImage) -> np.ndarray | None:
        """Convert QImage to RGB numpy array."""
        if image.isNull():
            return None
        
        rgb_image = image.convertToFormat(QImage.Format.Format_RGB888)
        width = rgb_image.width()
        height = rgb_image.height()
        if width <= 0 or height <= 0:
            return None
        
        row_stride = rgb_image.bytesPerLine()
        raw = rgb_image.bits().tobytes()
        array = np.frombuffer(raw, dtype=np.uint8)
        if array.size < row_stride * height:
            return None
        array = array.reshape((height, row_stride))
        return np.array(array[:, : width * 3].reshape((height, width, 3)), dtype=np.uint8, copy=True)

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
    def _extract_best_mask_from_prediction(prediction: Any) -> tuple[np.ndarray | None, float | None]:
        """Extract best mask and score from SAM inference output."""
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
            _debug_trace("_extract_best_mask_from_prediction masks=None")
            return (None, None)
        
        masks_array = np.asarray(masks)
        best_score: float | None = None
        _debug_trace(_describe_debug_value("masks_array", masks_array))
        if masks_array.ndim == 4 and masks_array.shape[0] == 1:
            masks_array = masks_array[0]
            _debug_trace(_describe_debug_value("masks_array_batch_squeezed", masks_array))
        if masks_array.ndim == 3 and masks_array.shape[0] == 1:
            masks_array = masks_array[0]
            _debug_trace(_describe_debug_value("masks_array_candidate_squeezed", masks_array))
        if masks_array.ndim == 2:
            best_mask = masks_array
            if scores is not None:
                score_array = np.asarray(scores).reshape(-1)
                _debug_trace(_describe_debug_value("score_array", score_array))
                if score_array.size > 0:
                    best_score = SAMManager._coerce_sam_score(score_array[0])
        elif masks_array.ndim == 3:
            best_index = 0
            score_array: np.ndarray | None = None
            if scores is not None:
                score_array = np.asarray(scores).reshape(-1)
                _debug_trace(_describe_debug_value("score_array", score_array))
                if score_array.size == masks_array.shape[0]:
                    best_index = int(np.argmax(score_array))
            if score_array is not None and score_array.size > best_index:
                best_score = SAMManager._coerce_sam_score(score_array[best_index])
            _debug_trace(f"_extract_best_mask_from_prediction best_index={best_index}")
            best_mask = masks_array[best_index]
        else:
            _debug_trace(f"_extract_best_mask_from_prediction unsupported_ndim={masks_array.ndim}")
            return (None, None)
        
        result = np.array(best_mask > 0, dtype=np.uint8, copy=True)
        _debug_trace(_describe_debug_value("best_mask_result", result))
        _debug_trace(f"_extract_best_mask_from_prediction best_score={best_score!r}")
        return (result, best_score)

    def _select_no_model(self) -> bool:
        """Deselect the current model."""
        self._current_controller = None
        self._is_loading = False
        self._app_state.sam.sam_model = SAM_MODEL_NO_SELECTION
        return True

    def _is_model_already_loaded(self, model_name: str, model_config: dict[str, Any]) -> bool:
        """Check if the requested model is already loaded and ready."""
        if self._current_controller is None or self._current_controller.model is None:
            return False

        expected_encoder_path = _sam2_onnx_path(model_config, "onnx_encoder_url")
        expected_decoder_path = _sam2_onnx_path(model_config, "onnx_decoder_url")
        model_runtime_config = str(model_config.get("config", model_name))

        return (
            self._current_controller.config == model_runtime_config
            and self._current_controller.encoder_checkpoint_path == expected_encoder_path
            and self._current_controller.decoder_checkpoint_path == expected_decoder_path
        )

    def _ensure_license_accepted(self, window: QMainWindow) -> bool:
        """Ensure SAM2 license has been accepted by user."""
        from PySide6.QtCore import QSettings

        settings = QSettings()
        if settings.value(SETTINGS_ACCEPTED_SAM2_LICENSE, False, type=bool):
            return True

        self._show_license_intro_dialog(window)

        accepted = self._show_license_agreement_dialog(
            window,
            "SAM2 License Agreement",
            _sam2_license_path(),
        )
        if accepted:
            settings.setValue(SETTINGS_ACCEPTED_SAM2_LICENSE, True)

        return accepted

    @staticmethod
    def _show_license_intro_dialog(window: QMainWindow) -> None:
        """Show introductory license dialog."""
        dialog = QMessageBox(window)
        dialog.setWindowTitle("SAM2 License")
        dialog.setIcon(QMessageBox.Icon.Information)
        dialog.setText(
            "To use the Segment Anything 2 Models you must first agree to the SAM2 license."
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

    def _ensure_onnx_files_available(
        self, window: QMainWindow, model_config: dict[str, Any]
    ) -> tuple[Path, Path] | None:
        """Ensure both encoder and decoder ONNX files are available."""
        encoder_path = self._ensure_onnx_file_available(
            window,
            model_config,
            url_key="onnx_encoder_url",
            display_label="SAM2 encoder ONNX",
        )
        if encoder_path is None:
            return None

        decoder_path = self._ensure_onnx_file_available(
            window,
            model_config,
            url_key="onnx_decoder_url",
            display_label="SAM2 decoder ONNX",
        )
        if decoder_path is None:
            return None

        return encoder_path, decoder_path

    @staticmethod
    def _ensure_onnx_file_available(
        window: QMainWindow,
        model_config: dict[str, Any],
        url_key: str,
        display_label: str,
    ) -> Path | None:
        """Ensure a single ONNX file is available, downloading if necessary."""
        onnx_path = _sam2_onnx_path(model_config, url_key)
        if onnx_path.exists():
            return onnx_path

        onnx_url = _sam2_model_url(model_config, url_key)
        if not onnx_url:
            QMessageBox.critical(window, "SAM", f"Model {display_label} URL is missing.")
            return None

        progress_dialog = QProgressDialog(
            f"Preparing {display_label} download...", "Cancel", 0, 0, window
        )
        progress_dialog.setWindowTitle("SAM2 Model Download")
        progress_dialog.setWindowModality(__import__('PySide6.QtCore', fromlist=['Qt']).Qt.WindowModality.WindowModal)
        progress_dialog.setAutoClose(False)
        progress_dialog.setAutoReset(False)
        progress_dialog.setMinimumDuration(0)
        progress_dialog.setValue(0)

        thread = QThread(window)
        worker = _CheckpointDownloadWorker(onnx_url, onnx_path)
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

    def _start_init_async(
        self, window: QMainWindow, controller: SAM2Controller, model_name: str
    ) -> None:
        """Start async model initialization in background thread."""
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
                from visverity.app_services import require_app_services  # local import to avoid circular dep
                self._current_controller = controller
                self._is_loading = False
                # Update runtime state instead of window fields
                require_app_services(window).runtime.sam2_controller = controller
                require_app_services(window).runtime.sam2_controller_loading = False
                progress_dialog.close()
                self._load_progress_dialog = None
                window.statusBar().showMessage(f"SAM model ready: {model_name}", 5000)
                thread.quit()
                self.model_ready.emit(model_name)
                inner_self.deleteLater()

            @Slot()
            def on_canceled(inner_self) -> None:
                from visverity.app_services import require_app_services  # local import to avoid circular dep
                self._current_controller = None
                self._is_loading = False
                # Update runtime state instead of window fields
                require_app_services(window).runtime.sam2_controller = None
                require_app_services(window).runtime.sam2_controller_loading = False
                progress_dialog.close()
                self._load_progress_dialog = None
                window.statusBar().showMessage("SAM model loading canceled.", 4000)
                thread.quit()
                self.model_canceled.emit()
                inner_self.deleteLater()

            @Slot(str)
            def on_failed(inner_self, error_msg: str) -> None:
                from visverity.app_services import require_app_services  # local import to avoid circular dep
                self._current_controller = None
                self._is_loading = False
                # Update runtime state instead of window fields
                require_app_services(window).runtime.sam2_controller = None
                require_app_services(window).runtime.sam2_controller_loading = False
                progress_dialog.close()
                self._load_progress_dialog = None
                window.statusBar().showMessage("SAM model loading failed.", 4000)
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
