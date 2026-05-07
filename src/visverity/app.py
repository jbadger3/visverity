from __future__ import annotations

import faulthandler
import importlib.metadata
import os
import platform
import re
import site
import subprocess
import sys
import threading
import time
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import numpy as np
from pycocotools import mask as coco_mask
from PySide6.QtCore import (
    QObject,
    QEvent,
    QEventLoop,
    QStandardPaths,
    QThread,
    QTimer,
    Qt,
    Signal,
    Slot,
)
from PySide6.QtGui import QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QProgressDialog,
)

from visverity.app_context import AppContext
from visverity.annotation import (
    _annotation_visibility_key,
    _category_id_value,
    _category_label,
    _mask_array_to_coco_rle,
    _next_annotation_id,
)
from visverity.annotation_cache_service import (
    _shutdown_annotation_cache_executor,
)
from visverity.controllers import annotation_controller as annotation_controller_module
from visverity.controllers import category_controller as category_controller_module
from visverity.controllers import project_controller as project_controller_module
from visverity.sam.sam2.sam2_controller import SAM2Controller
from visverity.ui.annotation_view import AnnotationView
from visverity.ui.dialogs import LicenseAgreementDialog, NewProjectDialog
from visverity.ui.list_controllers import (
    AnnotationListController,
    CategoryListController,
    ImageListController,
    ModalityListController,
)
from visverity.ui import ui_initialization as ui_initialization_module
from visverity.ui import settings_binding as settings_binding_module
from visverity.ui import toolbars as ui_toolbars_module
from visverity.project import Project
from visverity.recent_projects import RecentProjectsManager
import visverity.resources_rc  # noqa: F401  registers bundled Qt resources
from visverity.sam.sam2.sam2_models import SAM2_MODELS
from visverity.state import AppState
from visverity.undo_commands import DeleteImageAnnotationsCommand, ReplaceImageAnnotationsCommand
from visverity.undo_manager import UndoManager
from visverity.debug_trace import configure_from_argv, is_enabled as is_debug_trace_enabled


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}

SETTINGS_SHOW_CATEGORY_NAMES = "display/show_category_names"
SETTINGS_SHOW_ANNOTATION_IDS = "display/show_annotation_ids"
SETTINGS_MARKER_OPACITY = "display/marker_opacity"
SETTINGS_WINDOW_WIDTH = "window/width"
SETTINGS_WINDOW_HEIGHT = "window/height"
SETTINGS_BRUSH_SIZE = "tools/brush_size"
SETTINGS_ERASER_SIZE = "tools/eraser_size"
SETTINGS_SAM_MODEL = "tools/sam_model"
SETTINGS_SAM_INPUT_MODE = "tools/sam_input_mode"
SETTINGS_SAM_POINT_LABEL = "tools/sam_point_label"
SETTINGS_SAM_PROMPT = "tools/sam_prompt"
SETTINGS_ACCEPTED_APP_LICENSE = "licenses/accepted_app"
SETTINGS_ACCEPTED_SAM2_LICENSE = "licenses/accepted_sam2"
SETTINGS_ACCEPTED_SAM3_LICENSE = "licenses/accepted_sam3"

SAM_MODEL_NO_SELECTION = "No model selected"
SAM_MODEL_OPTIONS = (SAM_MODEL_NO_SELECTION, *(model["display_name"] for model in SAM2_MODELS.values()))
SAM2_MODELS_BY_DISPLAY_NAME = {
    model["display_name"]: model for model in SAM2_MODELS.values()
}
CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS = 2000
_DEBUG_TRACE_COUNTER = 0


def _configure_packaged_gpu_runtime_paths() -> None:
    """Expose packaged NVIDIA runtime libs to the dynamic loader."""
    search_roots: list[Path] = []
    for root in site.getsitepackages() + [site.getusersitepackages()]:
        path = Path(root)
        if path.exists():
            search_roots.append(path)
    for root in sys.path:
        if not root:
            continue
        path = Path(root)
        if path.exists() and path not in search_roots:
            search_roots.append(path)

    nvidia_lib_dirs: list[Path] = []
    for root in search_roots:
        nvidia_root = root / "nvidia"
        if not nvidia_root.is_dir():
            continue
        for lib_dir in nvidia_root.glob("*/lib"):
            if lib_dir.is_dir():
                nvidia_lib_dirs.append(lib_dir)

    if not nvidia_lib_dirs:
        return

    existing = os.environ.get("LD_LIBRARY_PATH", "")
    existing_parts = [part for part in existing.split(":") if part]
    existing_set = set(existing_parts)

    new_parts = [str(path) for path in nvidia_lib_dirs if str(path) not in existing_set]
    if not new_parts:
        return

    updated = ":".join(new_parts + existing_parts)
    os.environ["LD_LIBRARY_PATH"] = updated

    # Also prepend PATH so child processes and tooling can discover packaged CUDA libs.
    existing_path = os.environ.get("PATH", "")
    existing_path_parts = [part for part in existing_path.split(":") if part]
    existing_path_set = set(existing_path_parts)
    new_path_parts = [part for part in new_parts if part not in existing_path_set]
    if new_path_parts:
        os.environ["PATH"] = ":".join(new_path_parts + existing_path_parts)


def _sam2_extra_packages_dir() -> Path:
    app_data_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    if not app_data_dir:
        raise RuntimeError("Unable to resolve writable application data location")
    extra_packages = Path(app_data_dir) / "sam2" / "extra_packages"
    extra_packages.mkdir(parents=True, exist_ok=True)
    return extra_packages


def _ensure_path_visible_to_python(path: Path) -> None:
    path_str = str(path)
    if path_str in sys.path:
        return
    site.addsitedir(path_str)
    if path_str not in sys.path:
        sys.path.insert(0, path_str)


def _detect_linux_cuda_major_version() -> int | None:
    def _run(command: list[str]) -> str | None:
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=False,
                timeout=8,
            )
        except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
            return None
        if completed.returncode != 0:
            return None
        text = (completed.stdout or "").strip()
        return text or None

    def _parse_major(text: str, pattern: str) -> int | None:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match is None:
            return None
        try:
            major = int(match.group(1))
        except (TypeError, ValueError):
            return None
        return major if major > 0 else None

    # nvidia-smi output contains "CUDA Version: X.Y" in its header.
    nvidia_smi_output = _run(["nvidia-smi"])
    if nvidia_smi_output:
        major = _parse_major(nvidia_smi_output, r"CUDA\s+Version\s*:\s*(\d+)\.\d+")
        if major is not None:
            return major

    # nvcc --version contains "release X.Y" in its output.
    nvcc_output = _run(["nvcc", "--version"])
    if nvcc_output:
        major = _parse_major(nvcc_output, r"release\s+(\d+)\.\d+")
        if major is not None:
            return major

    return None


def _visible_target_package_versions(target_dir: Path, packages: list[str]) -> dict[str, str | None]:
    normalized_to_requested = {
        requested.lower().replace("-", "_"): requested for requested in packages
    }
    versions: dict[str, str | None] = {requested: None for requested in packages}
    for dist in importlib.metadata.distributions(path=[str(target_dir)]):
        name = dist.metadata.get("Name")
        if not name:
            continue
        normalized = name.lower().replace("-", "_")
        requested_name = normalized_to_requested.get(normalized)
        if requested_name is not None:
            versions[requested_name] = dist.version
    return versions


_SAM2_INSTALL_LOG_LOCK = threading.Lock()


def _sam2_install_log_path() -> Path:
    return Path(__file__).resolve().parents[2] / "sam2_cuda_install.log"


def _sam2_install_log(message: str, *, echo: bool = True, already_newline: bool = False) -> None:
    line = message if already_newline else f"{message}\n"
    if echo:
        print(message, end="" if already_newline else "\n", flush=True)
    with _SAM2_INSTALL_LOG_LOCK:
        with _sam2_install_log_path().open("a", encoding="utf-8") as handle:
            handle.write(line)


def _sam2_install_log_session_header(title: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _sam2_install_log(f"\n===== {title} @ {stamp} =====", echo=False)


def _install_python_packages_to_target(
    target_dir: Path,
    packages: list[str],
    *,
    pre: bool = False,
    index_url: str | None = None,
    extra_index_urls: list[str] | None = None,
    verbose: bool = False,
    should_cancel: Any = None,
) -> None:
    if not packages:
        return
    _sam2_install_log(
        f"Installing Python packages to {target_dir}: {packages} "
        f"(pre={pre} index_url={index_url})"
    )
    command: list[str] = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--target",
        str(target_dir),
    ]
    if verbose:
        command.append("-vv")
    if pre:
        command.append("--pre")
    if index_url:
        command.extend(["--index-url", index_url])
    for extra_index_url in extra_index_urls or []:
        command.extend(["--extra-index-url", extra_index_url])
    command.extend(packages)
    _sam2_install_log(f"pip command: {' '.join(command)}")

    def _is_canceled() -> bool:
        if should_cancel is None:
            return False
        try:
            return bool(should_cancel())
        except Exception:
            return False

    if _is_canceled():
        raise _SAMModelInitCanceled("Canceled by user")

    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        f"{target_dir}{os.pathsep}{existing_pythonpath}"
        if existing_pythonpath
        else str(target_dir)
    )

    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )

    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    def _read_stream(stream: Any, sink: list[str], *, echo: bool = False) -> None:
        if stream is None:
            return
        try:
            for line in stream:
                sink.append(line)
                _sam2_install_log(line, echo=echo, already_newline=True)
        finally:
            try:
                stream.close()
            except Exception:
                pass

    stdout_thread = threading.Thread(
        target=_read_stream,
        args=(process.stdout, stdout_chunks),
        kwargs={"echo": True},
        daemon=True,
    )
    stderr_thread = threading.Thread(
        target=_read_stream,
        args=(process.stderr, stderr_chunks),
        daemon=True,
    )
    stdout_thread.start()
    stderr_thread.start()

    try:
        while True:
            if _is_canceled():
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                _sam2_install_log("pip install canceled by user")
                raise _SAMModelInitCanceled("Canceled by user")

            return_code = process.poll()
            if return_code is not None:
                stdout_thread.join(timeout=2)
                stderr_thread.join(timeout=2)
                stdout = "".join(stdout_chunks)
                stderr = "".join(stderr_chunks)
                if return_code != 0:
                    details = (stderr or "").strip() or (stdout or "").strip() or "Unknown pip failure"
                    _sam2_install_log(f"pip install failed with code {return_code}")
                    raise RuntimeError(
                        "Failed to install Python dependencies for SAM runtime: "
                        f"{' '.join(packages)}\n{details}"
                    )
                _sam2_install_log("pip install completed successfully")
                return

            time.sleep(0.1)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        stdout_thread.join(timeout=1)
        stderr_thread.join(timeout=1)


def _ensure_linux_sam_runtime_dependencies(
    progress_callback: Any = None,
    should_cancel: Any = None,
) -> None:
    """Install Linux CUDA runtime dependencies for SAM into the app extra_packages dir.

    Args:
        progress_callback: Optional callable(str) invoked with human-readable status
            messages from the background thread so the UI can relay them.
    """
    def _status(message: str) -> None:
        _sam2_install_log(f"[status] {message}", echo=False)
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

    if platform.system().lower() != "linux":
        return

    _sam2_install_log_session_header("SAM2 Linux CUDA dependency setup")
    extra_packages_dir = _sam2_extra_packages_dir()
    _ensure_path_visible_to_python(extra_packages_dir)
    # Share the app-scoped package root with ORT preload so it can discover CUDA libs.
    os.environ["VISVERITY_SAM2_EXTRA_PACKAGES"] = str(extra_packages_dir)

    _status("Detecting CUDA version…")
    _raise_if_canceled()
    cuda_major = _detect_linux_cuda_major_version()
    if cuda_major is None or cuda_major < 12:
        detected = "none" if cuda_major is None else str(cuda_major)
        raise RuntimeError(
            "Unable to prepare Linux SAM runtime dependencies because CUDA 12 or later "
            f"could not be detected (detected: {detected})."
        )

    marker_file = extra_packages_dir / ".sam2_linux_cuda_deps_installed"
    if marker_file.exists():
        _configure_packaged_gpu_runtime_paths()
        return

    _status("Installing onnxruntime-gpu…")
    _raise_if_canceled()
    _install_python_packages_to_target(
        extra_packages_dir,
        ["onnxruntime-gpu"],
        should_cancel=should_cancel,
    )
    _status("Installing NVIDIA CUDA runtime libraries…")
    _raise_if_canceled()
    _install_python_packages_to_target(
        extra_packages_dir,
        ["nvidia_cuda_runtime_cu12", "nvidia_cudnn_cu12"],
        should_cancel=should_cancel,
    )

    marker_file.write_text("ok\n", encoding="utf-8")
    _configure_packaged_gpu_runtime_paths()


def _debug_trace(message: str) -> None:
    if not is_debug_trace_enabled():
        return
    global _DEBUG_TRACE_COUNTER
    _DEBUG_TRACE_COUNTER += 1
    print(f"[TRACE app {_DEBUG_TRACE_COUNTER:05d}] {message}", flush=True)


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


class _CheckpointDownloadCanceled(Exception):
    pass


class _SAMModelInitCanceled(Exception):
    pass


def _sam2_model_url(model_config: dict[str, Any], key: str) -> str:
    value = str(model_config.get(key, "")).strip()
    if value:
        return value

    # Backward compatibility with older single-file model metadata.
    if key == "onnx_decoder_url":
        fallback = str(model_config.get("onnx_url", "")).strip()
        if fallback:
            return fallback

    return ""


class _CategoryNumpadHotkeyFilter(QObject):
    def __init__(self, window: QMainWindow, app_state: AppState) -> None:
        super().__init__(window)
        self._window = window
        self._app_state = app_state
        self._digit_buffer = ""
        self._available_ids_by_text: dict[str, int] = {}
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._clear_buffer)

    def refresh_available_categories(self) -> None:
        ids_by_text: dict[str, int] = {}
        for category in (self._app_state.categories or []):
            if not isinstance(category, dict):
                continue
            raw_id = category.get("id")
            if isinstance(raw_id, int) and raw_id >= 0:
                ids_by_text[str(raw_id)] = raw_id

        self._available_ids_by_text = ids_by_text
        if self._digit_buffer and not self._has_prefix(self._digit_buffer):
            self._clear_buffer()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        del watched
        if event.type() != QEvent.Type.KeyPress:
            return False
        if self._window is None or not self._window.isVisible():
            return False

        modifiers = event.modifiers()
        if modifiers & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            return False

        digit = self._digit_for_event(event)
        if digit is None:
            return False

        if event.isAutoRepeat():
            return True

        buffer_active = self._timer.isActive() and bool(self._digit_buffer)
        current_buffer = self._digit_buffer if buffer_active else ""
        combined = f"{current_buffer}{digit}"

        if self._select_if_exists(combined):
            if self._has_longer_prefix(combined):
                self._digit_buffer = combined
                self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            else:
                self._clear_buffer()
            return True

        if self._select_if_exists(digit):
            if self._has_longer_prefix(digit):
                self._digit_buffer = digit
                self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            else:
                self._clear_buffer()
            return True

        if self._has_prefix(combined):
            self._digit_buffer = combined
            self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            return True

        if self._has_prefix(digit):
            self._digit_buffer = digit
            self._timer.start(CATEGORY_HOTKEY_SEQUENCE_TIMEOUT_MS)
            return True

        return False

    def _clear_buffer(self) -> None:
        self._digit_buffer = ""
        self._timer.stop()

    def _has_prefix(self, prefix: str) -> bool:
        for category_id_text in self._available_ids_by_text:
            if category_id_text.startswith(prefix):
                return True
        return False

    def _has_longer_prefix(self, prefix: str) -> bool:
        for category_id_text in self._available_ids_by_text:
            if category_id_text.startswith(prefix) and len(category_id_text) > len(prefix):
                return True
        return False

    def _select_if_exists(self, category_id_text: str) -> bool:
        category_id = self._available_ids_by_text.get(category_id_text)
        if category_id is None:
            return False

        controller = _ensure_categories_list_controller(self._window, self._app_state)
        return controller.select_category_id(category_id)

    @staticmethod
    def _digit_for_event(event: QEvent) -> str | None:
        event_text = event.text()
        if len(event_text) == 1 and event_text.isdigit():
            return event_text

        key = int(event.key())
        key_map: dict[int, str] = {
            int(Qt.Key.Key_0): "0",
            int(Qt.Key.Key_1): "1",
            int(Qt.Key.Key_2): "2",
            int(Qt.Key.Key_3): "3",
            int(Qt.Key.Key_4): "4",
            int(Qt.Key.Key_5): "5",
            int(Qt.Key.Key_6): "6",
            int(Qt.Key.Key_7): "7",
            int(Qt.Key.Key_8): "8",
            int(Qt.Key.Key_9): "9",
        }
        digit = key_map.get(key)
        if digit is not None:
            return digit

        if not (event.modifiers() & Qt.KeyboardModifier.KeypadModifier):
            return None

        # NumLock-off keypad often emits navigation keys; map them back to digits.
        keypad_nav_map: dict[int, str] = {
            int(Qt.Key.Key_Insert): "0",
            int(Qt.Key.Key_End): "1",
            int(Qt.Key.Key_Down): "2",
            int(Qt.Key.Key_PageDown): "3",
            int(Qt.Key.Key_Left): "4",
            int(Qt.Key.Key_Clear): "5",
            int(Qt.Key.Key_Right): "6",
            int(Qt.Key.Key_Home): "7",
            int(Qt.Key.Key_Up): "8",
            int(Qt.Key.Key_PageUp): "9",
        }
        return keypad_nav_map.get(key)


class _CheckpointDownloadWorker(QObject):
    progress = Signal(int, int, str)
    failed = Signal(str)
    finished = Signal(str)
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




def _update_selected_image(window: QMainWindow, app_state: AppState, image_path: Path | None) -> None:
    _debug_trace(
        f"_update_selected_image requested image_path={image_path!s} prev_selected={app_state.selected_image_path!s}"
    )
    generation = int(getattr(window, "_image_update_generation", 0)) + 1
    window._image_update_generation = generation
    _debug_trace(f"_update_selected_image queued generation={generation}")

    def _apply_selected_image_update(
        expected_generation: int = generation,
        selected_path: Path | None = image_path,
    ) -> None:
        if int(getattr(window, "_image_update_generation", 0)) != expected_generation:
            _debug_trace(
                f"_apply_selected_image_update skipped stale expected={expected_generation} current={int(getattr(window, '_image_update_generation', 0))}"
            )
            return

        _debug_trace(
            f"_apply_selected_image_update start generation={expected_generation} selected_path={selected_path!s}"
        )

        image_view = window.findChild(AnnotationView, "imageView")
        if image_view is not None:
            _debug_trace("_apply_selected_image_update flushing brush session")
            image_view.flush_brush_session()

        _debug_trace("_apply_selected_image_update calling annotation_controller._update_selected_image")
        annotation_controller_module._update_selected_image(
            window,
            app_state,
            selected_path,
            refresh_annotation_visibility=_refresh_annotation_visibility,
        )
        _debug_trace("_apply_selected_image_update finished annotation_controller._update_selected_image")

        controller = getattr(window, "_sam2_controller", None)
        if isinstance(controller, SAM2Controller):
            _debug_trace("_apply_selected_image_update clearing SAM prompts")
            controller.clear_prompts()

        _debug_trace("_apply_selected_image_update done")

    QTimer.singleShot(0, _apply_selected_image_update)


def _render_selected_image(window: QMainWindow, image_path: Path | None) -> None:
    annotation_controller_module._render_selected_image(window, image_path)


def _ensure_image_list_controller(window: QMainWindow, app_state: AppState) -> ImageListController:
    return ui_initialization_module.ensure_image_list_controller(
        window,
        app_state,
        on_selection_changed=partial(_update_selected_image, window, app_state),
    )


def _ensure_categories_list_controller(window: QMainWindow, app_state: AppState) -> CategoryListController:
    return ui_initialization_module.ensure_categories_list_controller(
        window,
        app_state,
        on_visibility_changed=partial(_on_category_visibility_changed, window, app_state),
        on_name_changed=partial(_on_category_name_changed, window, app_state),
        on_color_changed=partial(_on_category_color_changed, window, app_state),
    )


def _ensure_modalities_list_controller(window: QMainWindow, app_state: AppState) -> ModalityListController:
    return ui_initialization_module.ensure_modalities_list_controller(
        window,
        app_state,
        on_visibility_changed=partial(_on_modality_visibility_changed, window, app_state),
    )


def _ensure_annotations_list_controller(window: QMainWindow) -> AnnotationListController:
    app_state = getattr(window, "app_state", None)
    return ui_initialization_module.ensure_annotations_list_controller(
        window,
        AppState,
        on_visibility_changed=partial(_on_annotation_visibility_changed, window, app_state),
        on_selection_changed=partial(_on_annotation_selected, window, app_state),
    )


def _apply_categories_and_refresh(
    window: QMainWindow,
    app_state: AppState,
    categories: list[dict[str, Any]],
) -> None:
    category_controller_module._apply_categories_and_refresh(
        window,
        app_state,
        categories,
        set_categories_in_state=_set_categories_in_state,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _set_categories_in_state(
    window: QMainWindow,
    app_state: AppState,
    categories: list[dict[str, Any]],
) -> None:
    category_controller_module._set_categories_in_state(
        window,
        app_state,
        categories,
        ensure_categories_list_controller=_ensure_categories_list_controller,
        update_remove_category_button_state=_update_remove_category_button_state,
    )
    _refresh_category_hotkeys(window)


def _refresh_category_hotkeys(window: QMainWindow) -> None:
    hotkey_filter = getattr(window, "_category_numpad_hotkey_filter", None)
    if isinstance(hotkey_filter, _CategoryNumpadHotkeyFilter):
        hotkey_filter.refresh_available_categories()


def _wire_category_hotkeys(app: QApplication, window: QMainWindow, app_state: AppState) -> None:
    hotkey_filter = _CategoryNumpadHotkeyFilter(window, app_state)
    hotkey_filter.refresh_available_categories()
    app.installEventFilter(hotkey_filter)
    window._category_numpad_hotkey_filter = hotkey_filter


def _next_category_id(categories: list[dict[str, Any]]) -> int:
    return category_controller_module._next_category_id(categories)


def _visible_annotations_for_selected_image(app_state: AppState) -> list[tuple[str, dict[str, Any]]]:
    return annotation_controller_module._visible_annotations_for_selected_image(app_state)


def _refresh_annotation_visibility(window: QMainWindow, app_state: AppState) -> None:
    if bool(getattr(window, "_refresh_annotation_visibility_in_progress", False)):
        _debug_trace("_refresh_annotation_visibility reentrant -> mark pending")
        window._refresh_annotation_visibility_pending = True
        return

    window._refresh_annotation_visibility_pending = False
    window._refresh_annotation_visibility_in_progress = True
    _debug_trace(
        f"_refresh_annotation_visibility start selected_image={app_state.selected_image_path!s} selected_annotation={app_state.selected_annotation_key!s}"
    )
    try:
        annotation_controller_module._refresh_annotation_visibility(
            window,
            app_state,
            ensure_annotations_list_controller=_ensure_annotations_list_controller,
        )
    finally:
        window._refresh_annotation_visibility_in_progress = False
        _debug_trace("_refresh_annotation_visibility end")

    if bool(getattr(window, "_refresh_annotation_visibility_pending", False)):
        _debug_trace("_refresh_annotation_visibility scheduling pending refresh")
        window._refresh_annotation_visibility_pending = False
        QTimer.singleShot(0, lambda: _refresh_annotation_visibility(window, app_state))


def _on_category_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    visible: bool,
) -> None:
    category_controller_module._on_category_visibility_changed(
        window,
        app_state,
        category_id,
        visible,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_category_color_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    color_hex: str,
) -> None:
    category_controller_module._on_category_color_changed(
        window,
        app_state,
        category_id,
        color_hex,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_category_name_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    name: str,
) -> None:
    category_controller_module._on_category_name_changed(
        window,
        app_state,
        category_id,
        name,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_annotation_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    visible: bool,
) -> None:
    annotation_controller_module._on_annotation_visibility_changed(
        window,
        app_state,
        annotation_key,
        visible,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _set_modalities_in_state(
    window: QMainWindow,
    app_state: AppState,
    modalities: list[str],
) -> None:
    annotation_controller_module._set_modalities_in_state(
        window,
        app_state,
        modalities,
        ensure_modalities_list_controller=_ensure_modalities_list_controller,
    )


def _on_modality_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    modality: str,
    visible: bool,
) -> None:
    annotation_controller_module._on_modality_visibility_changed(
        window,
        app_state,
        modality,
        visible,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_annotation_selected(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
) -> None:
    _debug_trace(
        f"_on_annotation_selected start previous={app_state.selected_annotation_key!s} incoming={annotation_key!s}"
    )
    previous_key = app_state.selected_annotation_key
    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None and previous_key != annotation_key:
        if app_state.current_tool_mode == "brush" and image_view.is_brush_drag_active():
            _debug_trace("_on_annotation_selected skipping brush flush during active brush drag")
        else:
            _debug_trace("_on_annotation_selected flushing brush session due to selection change")
            image_view.flush_brush_session()

    annotation_controller_module._on_annotation_selected(
        window,
        app_state,
        annotation_key,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )
    _debug_trace(
        f"_on_annotation_selected applied state selected_annotation={app_state.selected_annotation_key!s}"
    )

    if image_view is not None and app_state.current_tool_mode == "brush":
        _debug_trace("_on_annotation_selected preparing brush session")
        image_view.prepare_brush_session(annotation_key)
    _update_change_annotation_category_button_state(window, app_state)
    _debug_trace("_on_annotation_selected end")


def _update_change_annotation_category_button_state(window: QMainWindow, app_state: AppState) -> None:
    button = window.findChild(QPushButton, "changeAnnotationCategoryButton")
    if button is None:
        return
    button.setEnabled(isinstance(app_state.selected_annotation_key, str))


def _set_all_annotations_visibility(window: QMainWindow, app_state: AppState, visible: bool) -> None:
    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]
    annotation_visibility = app_state.annotation_visibility or {}
    for index, annotation in enumerate(annotations, start=1):
        annotation_key = _annotation_visibility_key(annotation, index)
        annotation_visibility[annotation_key] = visible
    app_state.annotation_visibility = annotation_visibility
    _refresh_annotation_visibility(window, app_state)


def _show_all_annotations(window: QMainWindow, app_state: AppState) -> None:
    _set_all_annotations_visibility(window, app_state, True)


def _hide_all_annotations(window: QMainWindow, app_state: AppState) -> None:
    _set_all_annotations_visibility(window, app_state, False)


def _change_selected_annotation_category(window: QMainWindow, app_state: AppState) -> None:
    selected_key = app_state.selected_annotation_key
    if not isinstance(selected_key, str):
        _update_change_annotation_category_button_state(window, app_state)
        return

    categories = [category for category in (app_state.categories or []) if isinstance(category, dict)]
    category_options: list[tuple[str, int]] = []
    for category in categories:
        category_id = _category_id_value(category)
        if category_id is None:
            continue
        category_label = _category_label(category, category_id)
        category_options.append((f"{category_id}: {category_label}", int(category_id)))

    if not category_options:
        QMessageBox.information(window, "Change Category", "No categories are available.")
        return

    annotation_index = _find_selected_annotation_index(app_state, selected_key)
    if annotation_index is None:
        _update_change_annotation_category_button_state(window, app_state)
        return

    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]
    if annotation_index < 0 or annotation_index >= len(annotations):
        return

    selected_annotation = annotations[annotation_index]
    current_category_id = _category_id_value(selected_annotation)

    labels = [option[0] for option in category_options]
    selected_index = 0
    for index, (_, category_id) in enumerate(category_options):
        if current_category_id == category_id:
            selected_index = index
            break

    selected_label, accepted = QInputDialog.getItem(
        window,
        "Change Category",
        "Select a new category:",
        labels,
        selected_index,
        False,
    )
    if not accepted:
        return

    selected_category_id: int | None = None
    for label, category_id in category_options:
        if label == selected_label:
            selected_category_id = category_id
            break
    if selected_category_id is None or selected_category_id == current_category_id:
        return

    old_annotations = [dict(annotation) for annotation in annotations]
    new_annotations = [dict(annotation) for annotation in annotations]
    updated_annotation = dict(new_annotations[annotation_index])
    updated_annotation["category_id"] = int(selected_category_id)
    new_annotations[annotation_index] = updated_annotation
    selected_annotation_key = app_state.selected_annotation_key

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = ReplaceImageAnnotationsCommand(
            window,
            app_state,
            old_annotations,
            new_annotations,
            selected_annotation_key,
            selected_annotation_key,
            _apply_annotations_snapshot,
            description="Change Annotation Category",
        )
        undo_manager.push_command(command)
        return

    _apply_annotations_snapshot(window, app_state, new_annotations, selected_annotation_key)


def _wire_annotation_buttons(window: QMainWindow, app_state: AppState) -> None:
    show_all_button = window.findChild(QPushButton, "showAllAnnotationsButton")
    if show_all_button is not None:
        show_all_button.clicked.connect(lambda: _show_all_annotations(window, app_state))

    hide_all_button = window.findChild(QPushButton, "hideAllAnnotationsButton")
    if hide_all_button is not None:
        hide_all_button.clicked.connect(lambda: _hide_all_annotations(window, app_state))

    change_category_button = window.findChild(QPushButton, "changeAnnotationCategoryButton")
    if change_category_button is not None:
        change_category_button.clicked.connect(
            lambda: _change_selected_annotation_category(window, app_state)
        )

    _update_change_annotation_category_button_state(window, app_state)



def _on_overlay_annotation_clicked(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
    modifiers: Qt.KeyboardModifier,
) -> None:
    del app_state
    _debug_trace(
        f"_on_overlay_annotation_clicked key={annotation_key!s} modifiers={modifiers!s}"
    )
    controller = _ensure_annotations_list_controller(window)
    controller.apply_click_selection(annotation_key, modifiers)
    _debug_trace("_on_overlay_annotation_clicked apply_click_selection done")


def _allow_mask_tool_action(window: QMainWindow, show_popup: bool = True) -> bool:
    return annotation_controller_module._allow_mask_tool_action(
        window,
        ensure_annotations_list_controller=_ensure_annotations_list_controller,
        show_popup=show_popup,
    )


def _find_selected_annotation_index(
    app_state: AppState,
    annotation_key: str,
) -> int | None:
    return annotation_controller_module._find_selected_annotation_index(app_state, annotation_key)


def _save_selected_image_annotations(app_state: AppState) -> bool:
    return annotation_controller_module._save_selected_image_annotations(app_state)


def _apply_annotation_bbox_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    bbox: tuple[float, float, float, float],
) -> bool:
    return annotation_controller_module._apply_annotation_bbox_change(
        window,
        app_state,
        annotation_key,
        bbox,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _apply_annotation_mask_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    segmentation_rle: dict[str, Any],
) -> bool:
    return annotation_controller_module._apply_annotation_mask_change(
        window,
        app_state,
        annotation_key,
        segmentation_rle,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _apply_annotation_polygon_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    polygons: list[list[tuple[float, float]]],
) -> bool:
    return annotation_controller_module._apply_annotation_polygon_change(
        window,
        app_state,
        annotation_key,
        polygons,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _apply_annotations_snapshot(
    window: QMainWindow,
    app_state: AppState,
    annotations: list[dict[str, Any]],
    selected_annotation_key: str | None,
) -> bool:
    return annotation_controller_module._apply_annotations_snapshot(
        window,
        app_state,
        annotations,
        selected_annotation_key,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _apply_deleted_annotations(
    window: QMainWindow,
    app_state: AppState,
    removed_entries: list[tuple[int, dict[str, Any]]],
    selected_annotation_key: str | None,
    restore: bool,
) -> bool:
    return annotation_controller_module._apply_deleted_annotations(
        window,
        app_state,
        removed_entries,
        selected_annotation_key,
        restore,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _commit_mask_edit(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    after_mask: np.ndarray,
) -> None:
    annotation_controller_module._commit_mask_edit(
        window,
        app_state,
        annotation_key,
        after_mask,
        apply_annotation_mask_change=_apply_annotation_mask_change,
    )


def _on_bbox_geometry_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    old_bbox: tuple[float, float, float, float],
    new_bbox: tuple[float, float, float, float],
) -> None:
    annotation_controller_module._on_bbox_geometry_changed(
        window,
        app_state,
        annotation_key,
        old_bbox,
        new_bbox,
        apply_annotation_bbox_change=_apply_annotation_bbox_change,
    )


def _on_polygon_geometry_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    old_polygons: list[list[tuple[float, float]]],
    new_polygons: list[list[tuple[float, float]]],
) -> None:
    annotation_controller_module._on_polygon_geometry_changed(
        window,
        app_state,
        annotation_key,
        old_polygons,
        new_polygons,
        apply_annotation_polygon_change=_apply_annotation_polygon_change,
    )


def _on_mask_erased(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    before_mask: np.ndarray,
    after_mask: np.ndarray,
) -> None:
    annotation_controller_module._on_mask_erased(
        window,
        app_state,
        annotation_key,
        before_mask,
        after_mask,
        allow_mask_tool_action=_allow_mask_tool_action,
        commit_mask_edit=_commit_mask_edit,
    )


def _on_mask_brushed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
    before_mask: np.ndarray | None,
    after_mask: np.ndarray,
) -> str | None:
    return annotation_controller_module._on_mask_brushed(
        window,
        app_state,
        annotation_key,
        before_mask,
        after_mask,
        allow_mask_tool_action=_allow_mask_tool_action,
        commit_mask_edit=_commit_mask_edit,
        ensure_categories_list_controller=_ensure_categories_list_controller,
        apply_annotations_snapshot=_apply_annotations_snapshot,
    )


def _qimage_to_rgb_array(image: QImage) -> np.ndarray | None:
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


def _coerce_sam_score(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(score):
        return None
    return score


def _extract_sam_best_mask(prediction: Any) -> tuple[np.ndarray | None, float | None]:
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
        _debug_trace("_extract_sam_best_mask masks=None")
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
                best_score = _coerce_sam_score(score_array[0])
    elif masks_array.ndim == 3:
        best_index = 0
        score_array: np.ndarray | None = None
        if scores is not None:
            score_array = np.asarray(scores).reshape(-1)
            _debug_trace(_describe_debug_value("score_array", score_array))
            if score_array.size == masks_array.shape[0]:
                best_index = int(np.argmax(score_array))
        if score_array is not None and score_array.size > best_index:
            best_score = _coerce_sam_score(score_array[best_index])
        _debug_trace(f"_extract_sam_best_mask best_index={best_index}")
        best_mask = masks_array[best_index]
    else:
        _debug_trace(f"_extract_sam_best_mask unsupported_ndim={masks_array.ndim}")
        return (None, None)

    result = np.array(best_mask > 0, dtype=np.uint8, copy=True)
    _debug_trace(_describe_debug_value("best_mask_result", result))
    _debug_trace(f"_extract_sam_best_mask best_score={best_score!r}")
    return (result, best_score)



class _SAMModelInitWorker(QObject):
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


def _set_image_view_loading_cursor(window: QMainWindow, active: bool) -> None:
    image_view = getattr(window, "imageView", None)
    if image_view is None:
        return

    try:
        if active:
            image_view.viewport().setCursor(Qt.CursorShape.BusyCursor)
        else:
            image_view.viewport().unsetCursor()
            refresh_cursor = getattr(image_view, "_refresh_cursor_for_mode", None)
            if callable(refresh_cursor):
                refresh_cursor()
    except Exception:
        return


def _show_sam_loading_dialog(window: QMainWindow, message: str) -> QProgressDialog:
    dialog = getattr(window, "_sam2_load_dialog", None)
    if not isinstance(dialog, QProgressDialog):
        dialog = QProgressDialog(message, "Cancel", 0, 0, window)
        dialog.setObjectName("_sam2LoadProgressDialog")
        dialog.setWindowTitle("Loading SAM Model")
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setMinimumDuration(0)
        dialog.setValue(0)
        dialog.setMinimumWidth(480)
        window._sam2_load_dialog = dialog  # type: ignore[attr-defined]
    else:
        dialog.setLabelText(message)

    dialog.show()
    _set_image_view_loading_cursor(window, True)
    return dialog


def _hide_sam_loading_dialog(window: QMainWindow) -> None:
    dialog = getattr(window, "_sam2_load_dialog", None)
    if isinstance(dialog, QProgressDialog):
        dialog.close()
        window._sam2_load_dialog = None  # type: ignore[attr-defined]
    _set_image_view_loading_cursor(window, False)


def _start_sam_model_init_async(
    window: QMainWindow,
    app_state: AppState,
    controller: SAM2Controller,
    model_name: str,
) -> None:
    progress_dialog = _show_sam_loading_dialog(window, f"Loading SAM model: {model_name}…")

    thread = QThread()
    worker = _SAMModelInitWorker(controller)
    worker.moveToThread(thread)

    class _LoadBridge(QObject):
        @Slot()
        def on_finished(self) -> None:
            window._sam2_controller = controller  # type: ignore[attr-defined]
            window._sam2_controller_loading = False  # type: ignore[attr-defined]
            window._sam2_load_bridge = None  # type: ignore[attr-defined]
            window._sam2_load_status_bridge = None  # type: ignore[attr-defined]
            window._sam2_load_thread = None  # type: ignore[attr-defined]
            window._sam2_load_worker = None  # type: ignore[attr-defined]
            _hide_sam_loading_dialog(window)
            window.statusBar().showMessage(f"SAM model ready: {model_name}", 5000)
            thread.quit()
            self.deleteLater()

        @Slot()
        def on_canceled(self) -> None:
            window._sam2_controller = None  # type: ignore[attr-defined]
            window._sam2_controller_loading = False  # type: ignore[attr-defined]
            window._sam2_load_bridge = None  # type: ignore[attr-defined]
            window._sam2_load_status_bridge = None  # type: ignore[attr-defined]
            window._sam2_load_thread = None  # type: ignore[attr-defined]
            window._sam2_load_worker = None  # type: ignore[attr-defined]
            _hide_sam_loading_dialog(window)
            window.statusBar().showMessage("SAM model loading canceled.", 4000)
            thread.quit()
            self.deleteLater()

        @Slot(str)
        def on_failed(self, error_msg: str) -> None:
            window._sam2_controller = None  # type: ignore[attr-defined]
            window._sam2_controller_loading = False  # type: ignore[attr-defined]
            window._sam2_load_bridge = None  # type: ignore[attr-defined]
            window._sam2_load_status_bridge = None  # type: ignore[attr-defined]
            window._sam2_load_thread = None  # type: ignore[attr-defined]
            window._sam2_load_worker = None  # type: ignore[attr-defined]
            _hide_sam_loading_dialog(window)
            window.statusBar().clearMessage()
            QMessageBox.critical(window, "SAM", f"Unable to load SAM 2 model:\n{error_msg}")
            thread.quit()
            self.deleteLater()

    class _StatusBridge(QObject):
        @Slot(str)
        def on_status(self, message: str) -> None:
            progress_dialog.setLabelText(message)

        @Slot()
        def on_cancel_requested(self) -> None:
            progress_dialog.setLabelText("Canceling SAM model load…")
            worker.cancel()

    status_bridge = _StatusBridge()

    bridge = _LoadBridge()  # no parent — lives in the main thread
    # Keep references on window to prevent Python GC from destroying them
    # before the background thread finishes and signals are delivered.
    window._sam2_load_bridge = bridge  # type: ignore[attr-defined]
    window._sam2_load_status_bridge = status_bridge  # type: ignore[attr-defined]
    window._sam2_load_thread = thread  # type: ignore[attr-defined]
    window._sam2_load_worker = worker  # type: ignore[attr-defined]

    progress_dialog.canceled.connect(status_bridge.on_cancel_requested)
    thread.started.connect(worker.run)
    worker.status.connect(status_bridge.on_status)
    worker.canceled.connect(bridge.on_canceled)
    worker.finished.connect(bridge.on_finished)
    worker.failed.connect(bridge.on_failed)
    thread.finished.connect(worker.deleteLater)
    thread.finished.connect(thread.deleteLater)
    thread.start()


def _on_sam_point_prompt(
    window: QMainWindow,
    app_state: AppState,
    x: float,
    y: float,
    label: str,
) -> None:
    if app_state.selected_image_path is None:
        return

    if not _ensure_selected_sam_model_ready(window, app_state):
        return

    controller = getattr(window, "_sam2_controller", None)
    if not isinstance(controller, SAM2Controller) or controller.model is None:
        return

    normalized_label = "neg" if label == "neg" else "pos"
    prompts = app_state.sam_point_prompts or []
    prompts.append((float(x), float(y), normalized_label))
    app_state.sam_point_prompts = prompts
    _refresh_annotation_visibility(window, app_state)

    try:
        controller.add_point_prompt((float(x), float(y)), normalized_label)
    except Exception as exc:
        window.statusBar().showMessage(f"Unable to add SAM point prompt: {exc}", 5000)
        return

    image = QImage(str(app_state.selected_image_path))
    image_array = _qimage_to_rgb_array(image)
    if image_array is None:
        window.statusBar().showMessage("Unable to prepare image data for SAM inference.", 5000)
        return

    try:
        _debug_trace(_describe_debug_value("sam_image_array", image_array))
        controller.set_current_image(image_array)
        prediction = controller.perform_inference()
    except Exception as exc:
        _debug_trace(f"SAM inference exception {type(exc).__name__}: {exc}")
        window.statusBar().showMessage(f"SAM inference failed: {exc}", 5000)
        return

    best_mask, best_score = _extract_sam_best_mask(prediction)
    _debug_trace(_describe_debug_value("best_mask", best_mask))
    if best_mask is None or best_mask.ndim != 2 or not np.any(best_mask > 0):
        app_state.sam_current_mask = None
        app_state.sam_current_score = None
        _refresh_annotation_visibility(window, app_state)
        window.statusBar().showMessage("SAM returned no mask for the current prompt set.", 5000)
        return
    app_state.sam_current_mask = np.array(best_mask, dtype=np.uint8, copy=True)
    app_state.sam_current_score = _coerce_sam_score(best_score)
    _refresh_annotation_visibility(window, app_state)


def _on_sam_box_prompt(
    window: QMainWindow,
    app_state: AppState,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> None:
    if app_state.selected_image_path is None:
        return

    if not _ensure_selected_sam_model_ready(window, app_state):
        return

    controller = getattr(window, "_sam2_controller", None)
    if not isinstance(controller, SAM2Controller) or controller.model is None:
        return

    box_prompt = (float(x0), float(y0), float(x1), float(y1))
    app_state.sam_box_prompt = box_prompt
    _refresh_annotation_visibility(window, app_state)

    try:
        controller.clear_box_prompts()
        controller.add_box_prompt(box_prompt)
    except Exception as exc:
        window.statusBar().showMessage(f"Unable to add SAM box prompt: {exc}", 5000)
        return

    image = QImage(str(app_state.selected_image_path))
    image_array = _qimage_to_rgb_array(image)
    if image_array is None:
        window.statusBar().showMessage("Unable to prepare image data for SAM inference.", 5000)
        return

    try:
        _debug_trace(_describe_debug_value("sam_image_array", image_array))
        controller.set_current_image(image_array)
        prediction = controller.perform_inference()
    except Exception as exc:
        _debug_trace(f"SAM inference exception {type(exc).__name__}: {exc}")
        window.statusBar().showMessage(f"SAM inference failed: {exc}", 5000)
        return

    best_mask, best_score = _extract_sam_best_mask(prediction)
    _debug_trace(_describe_debug_value("best_mask", best_mask))
    if best_mask is None or best_mask.ndim != 2 or not np.any(best_mask > 0):
        app_state.sam_current_mask = None
        app_state.sam_current_score = None
        _refresh_annotation_visibility(window, app_state)
        window.statusBar().showMessage("SAM returned no mask for the current prompt set.", 5000)
        return

    app_state.sam_current_mask = np.array(best_mask, dtype=np.uint8, copy=True)
    app_state.sam_current_score = _coerce_sam_score(best_score)
    _refresh_annotation_visibility(window, app_state)


def _on_bbox_prompt(
    window: QMainWindow,
    app_state: AppState,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> None:
    if app_state.selected_image_path is None:
        return

    selected_category_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
        QMessageBox.information(window, "Bounding Box", "Please select a category for this annotation.")
        return

    width = max(0.0, float(x1) - float(x0))
    height = max(0.0, float(y1) - float(y0))
    if width < 1.0 or height < 1.0:
        return

    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]
    new_id = _next_annotation_id(annotations)

    bbox_annotation: dict[str, Any] = {
        "id": new_id,
        "category_id": int(selected_category_id),
        "bbox": [float(x0), float(y0), float(width), float(height)],
        "area": float(width * height),
        "iscrowd": 0,
    }

    selected_image_info = app_state.selected_image_info or {}
    image_id = selected_image_info.get("asset_id")
    if isinstance(image_id, int):
        bbox_annotation["image_id"] = image_id

    old_annotations = [dict(annotation) for annotation in annotations]
    old_selected_key = app_state.selected_annotation_key
    new_annotations = old_annotations + [bbox_annotation]
    new_selected_key = _annotation_visibility_key(bbox_annotation, len(new_annotations))

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = ReplaceImageAnnotationsCommand(
            window,
            app_state,
            old_annotations,
            new_annotations,
            old_selected_key,
            new_selected_key,
            _apply_annotations_snapshot,
            description="Add Bounding Box",
        )
        undo_manager.push_command(command)
        return

    _apply_annotations_snapshot(window, app_state, new_annotations, new_selected_key)


def _polygon_bbox(points: list[tuple[float, float]]) -> tuple[float, float, float, float] | None:
    if len(points) < 3:
        return None
    xs = [float(x) for x, _ in points]
    ys = [float(y) for _, y in points]
    min_x = min(xs)
    min_y = min(ys)
    max_x = max(xs)
    max_y = max(ys)
    return (min_x, min_y, max(0.0, max_x - min_x), max(0.0, max_y - min_y))


def _polygon_area(points: list[tuple[float, float]]) -> float:
    if len(points) < 3:
        return 0.0
    area2 = 0.0
    for index, (x0, y0) in enumerate(points):
        x1, y1 = points[(index + 1) % len(points)]
        area2 += (float(x0) * float(y1)) - (float(x1) * float(y0))
    return abs(area2) * 0.5


def _on_polygon_draw_start(window: QMainWindow, app_state: AppState) -> bool:
    if app_state.selected_image_path is None:
        return False

    selected_category_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
        QMessageBox.information(window, "Polygon", "Please select a category for this annotation.")
        return False

    return True


def _on_polygon_prompt(
    window: QMainWindow,
    app_state: AppState,
    points: list[tuple[float, float]],
) -> None:
    if app_state.selected_image_path is None:
        return

    if len(points) < 3:
        return

    selected_category_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
        return

    bbox = _polygon_bbox(points)
    if bbox is None:
        return

    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]
    new_id = _next_annotation_id(annotations)

    segmentation = [
        [
            coord
            for point in points
            for coord in (float(point[0]), float(point[1]))
        ]
    ]

    polygon_annotation: dict[str, Any] = {
        "id": new_id,
        "category_id": int(selected_category_id),
        "segmentation": segmentation,
        "bbox": [bbox[0], bbox[1], bbox[2], bbox[3]],
        "area": float(_polygon_area(points)),
        "iscrowd": 0,
    }

    selected_image_info = app_state.selected_image_info or {}
    image_id = selected_image_info.get("asset_id")
    if isinstance(image_id, int):
        polygon_annotation["image_id"] = image_id

    old_annotations = [dict(annotation) for annotation in annotations]
    old_selected_key = app_state.selected_annotation_key
    new_annotations = old_annotations + [polygon_annotation]
    new_selected_key = _annotation_visibility_key(polygon_annotation, len(new_annotations))

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = ReplaceImageAnnotationsCommand(
            window,
            app_state,
            old_annotations,
            new_annotations,
            old_selected_key,
            new_selected_key,
            _apply_annotations_snapshot,
            description="Add Polygon",
        )
        undo_manager.push_command(command)
        return

    _apply_annotations_snapshot(window, app_state, new_annotations, new_selected_key)


def _commit_sam_preview_annotation(window: QMainWindow, app_state: AppState) -> None:
    preview_mask = app_state.sam_current_mask
    preview_score = _coerce_sam_score(app_state.sam_current_score)
    if not isinstance(preview_mask, np.ndarray) or preview_mask.ndim != 2 or not np.any(preview_mask > 0):
        return

    selected_category_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
        QMessageBox.information(window, "SAM", "Please select a category for this annotation.")
        return

    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]
    segmentation = _mask_array_to_coco_rle(preview_mask)
    try:
        bbox = coco_mask.toBbox(segmentation)
    except Exception:
        bbox = None
    try:
        area = coco_mask.area(segmentation)
    except Exception:
        area = 0.0
    if isinstance(area, np.ndarray):
        area = float(area.item()) if area.size else 0.0

    new_id = _next_annotation_id(annotations)
    sam_annotation: dict[str, Any] = {
        "id": new_id,
        "category_id": int(selected_category_id),
        "segmentation": segmentation,
        "iscrowd": 1,
        "area": float(area),
        "score": preview_score,
        "source_type": "sam_annotation",
    }
    if bbox is not None and len(bbox) == 4:
        sam_annotation["bbox"] = [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])]

    selected_image_info = app_state.selected_image_info or {}
    image_id = selected_image_info.get("asset_id")
    if isinstance(image_id, int):
        sam_annotation["image_id"] = image_id

    old_annotations = [dict(annotation) for annotation in annotations]
    old_selected_key = app_state.selected_annotation_key
    new_annotations = old_annotations + [sam_annotation]
    new_selected_key = _annotation_visibility_key(sam_annotation, len(new_annotations))

    controller = getattr(window, "_sam2_controller", None)
    if isinstance(controller, SAM2Controller):
        controller.clear_prompts()
    app_state.sam_point_prompts = []
    app_state.sam_box_prompt = None
    app_state.sam_current_mask = None
    app_state.sam_current_score = None

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = ReplaceImageAnnotationsCommand(
            window,
            app_state,
            old_annotations,
            new_annotations,
            old_selected_key,
            new_selected_key,
            _apply_annotations_snapshot,
            description="Add SAM Annotation",
        )
        undo_manager.push_command(command)
        return

    _apply_annotations_snapshot(window, app_state, new_annotations, new_selected_key)


def _wire_sam_commit_shortcuts(window: QMainWindow, app_state: AppState) -> None:
    space_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), window)
    space_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
    space_shortcut.activated.connect(lambda: _commit_sam_preview_annotation(window, app_state))

    window._sam_commit_shortcut_space = space_shortcut


def _delete_selected_annotations(window: QMainWindow, app_state: AppState) -> None:
    controller = _ensure_annotations_list_controller(window)
    selected_keys = [key for key in controller.selected_annotation_keys() if isinstance(key, str)]
    if not selected_keys:
        return

    selected_key_set = set(selected_keys)
    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]
    if not annotations:
        return

    old_selected_key = app_state.selected_annotation_key

    removed_entries: list[tuple[int, dict[str, Any]]] = []
    removed_count = 0
    for index, annotation in enumerate(annotations, start=1):
        annotation_key = _annotation_visibility_key(annotation, index)
        if annotation_key in selected_key_set:
            removed_count += 1
            removed_entries.append((index - 1, dict(annotation)))

    if removed_count <= 0:
        return

    new_selected_key = old_selected_key
    if isinstance(old_selected_key, str) and old_selected_key in selected_key_set:
        new_selected_key = None

    undo_manager = getattr(window, "undo_manager", None)
    description = "Delete Annotation" if removed_count == 1 else f"Delete {removed_count} Annotations"
    if undo_manager is not None:
        command = DeleteImageAnnotationsCommand(
            window,
            app_state,
            removed_entries,
            old_selected_key,
            new_selected_key,
            _apply_deleted_annotations,
            description=description,
        )
        undo_manager.push_command(command)
        return

    _apply_deleted_annotations(window, app_state, removed_entries, new_selected_key, False)


def _wire_annotation_delete_shortcuts(window: QMainWindow, app_state: AppState) -> None:
    delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), window)
    delete_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
    delete_shortcut.activated.connect(lambda: _delete_selected_annotations(window, app_state))

    backspace_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Backspace), window)
    backspace_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
    backspace_shortcut.activated.connect(lambda: _delete_selected_annotations(window, app_state))

    window._annotation_delete_shortcut_delete = delete_shortcut
    window._annotation_delete_shortcut_backspace = backspace_shortcut


def _reset_pending_sam_preview(window: QMainWindow, app_state: AppState) -> None:
    has_pending_mask = isinstance(app_state.sam_current_mask, np.ndarray) and app_state.sam_current_mask.ndim == 2
    has_pending_prompts = bool(app_state.sam_point_prompts)
    has_pending_box = isinstance(app_state.sam_box_prompt, tuple) and len(app_state.sam_box_prompt) == 4
    if not has_pending_mask and not has_pending_prompts and not has_pending_box:
        return

    controller = getattr(window, "_sam2_controller", None)
    if isinstance(controller, SAM2Controller):
        controller.clear_prompts()

    app_state.sam_current_mask = None
    app_state.sam_current_score = None
    app_state.sam_point_prompts = []
    app_state.sam_box_prompt = None
    _refresh_annotation_visibility(window, app_state)


def _on_tool_mode_changed(window: QMainWindow, app_state: AppState, mode_name: str) -> None:
    previous_mode = str(getattr(window, "_last_tool_mode", "pan_zoom"))
    window._last_tool_mode = mode_name

    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None:
        if previous_mode == "brush" and mode_name not in {"brush", "pan_zoom"}:
            image_view.flush_brush_session()
        elif mode_name == "brush":
            image_view.prepare_brush_session(app_state.selected_annotation_key)

    if mode_name in {"sam", "pan_zoom"}:
        return
    _reset_pending_sam_preview(window, app_state)


def _add_category(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._add_category(
        window,
        app_state,
        apply_categories_and_refresh=_apply_categories_and_refresh,
    )


def _remove_selected_category(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._remove_selected_category(
        window,
        app_state,
        ensure_categories_list_controller=_ensure_categories_list_controller,
        apply_categories_and_refresh=_apply_categories_and_refresh,
    )


def _update_remove_category_button_state(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._update_remove_category_button_state(
        window,
        app_state,
        ensure_categories_list_controller=_ensure_categories_list_controller,
    )


def _wire_category_buttons(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._wire_category_buttons(
        window,
        app_state,
        add_category=_add_category,
        remove_selected_category=_remove_selected_category,
        update_remove_category_button_state=_update_remove_category_button_state,
    )


def _apply_default_splitter_sizes(window: QMainWindow) -> None:
    ui_initialization_module.apply_default_splitter_sizes(window)


def _set_active_project(context: AppContext, project: Project) -> None:
    project_controller_module._set_active_project(
        context,
        project,
        render_selected_image=_render_selected_image,
        set_categories_in_state=_set_categories_in_state,
        set_modalities_in_state=_set_modalities_in_state,
        ensure_annotations_list_controller=_ensure_annotations_list_controller,
        ensure_image_list_controller=_ensure_image_list_controller,
    )
    _refresh_category_hotkeys(context.window)


def _populate_open_recent_menu(
    menu: QMenu,
    context: AppContext,
) -> None:
    project_controller_module._populate_open_recent_menu(
        menu,
        context,
        open_project_path=_open_project_path,
    )


def _clear_recent_and_repopulate(
    menu: QMenu,
    recent_projects: RecentProjectsManager,
) -> None:
    project_controller_module._clear_recent_and_repopulate(menu, recent_projects)


def _open_project_path(
    context: AppContext,
    project_path: Path,
) -> None:
    project_controller_module._open_project_path(
        context,
        project_path,
        set_active_project=_set_active_project,
    )


def _open_project(context: AppContext) -> None:
    project_controller_module._open_project(
        context,
        open_project_path=_open_project_path,
    )


def _create_new_project(context: AppContext) -> None:
    project_controller_module._create_new_project(
        context,
        new_project_dialog_factory=NewProjectDialog,
        set_active_project=_set_active_project,
    )


def _close_active_project(context: AppContext) -> None:
    project_controller_module._close_active_project(
        context,
        update_selected_image=_update_selected_image,
        set_categories_in_state=_set_categories_in_state,
        set_modalities_in_state=_set_modalities_in_state,
        ensure_annotations_list_controller=_ensure_annotations_list_controller,
        ensure_image_list_controller=_ensure_image_list_controller,
    )


def _wire_actions(app: QApplication, context: AppContext) -> None:
    project_controller_module._wire_actions(
        context,
        app,
        open_project=_open_project,
        populate_open_recent_menu=_populate_open_recent_menu,
        create_new_project=_create_new_project,
        close_active_project=_close_active_project,
        set_categories_in_state=_set_categories_in_state,
        set_modalities_in_state=_set_modalities_in_state,
        ensure_image_list_controller=_ensure_image_list_controller,
        update_selected_image=_update_selected_image,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _wire_tool_mode_actions(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_tool_mode_actions(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        refresh_annotation_visibility=_refresh_annotation_visibility,
        on_sam_mode_selected=partial(_ensure_selected_sam_model_ready, window, app_state),
        on_tool_mode_changed=partial(_on_tool_mode_changed, window, app_state),
    )


def _wire_eraser_size_selector(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_eraser_size_selector(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        save_setting=_save_setting,
        settings_eraser_size=SETTINGS_ERASER_SIZE,
    )


def _wire_brush_size_selector(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_brush_size_selector(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        save_setting=_save_setting,
        settings_brush_size=SETTINGS_BRUSH_SIZE,
    )


def _wire_sam_controls(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_sam_controls(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        save_setting=_save_setting,
        apply_sam_model=partial(_apply_sam_model_selection, window, app_state),
        sam_model_options=SAM_MODEL_OPTIONS,
        settings_sam_model=SETTINGS_SAM_MODEL,
        settings_sam_input_mode=SETTINGS_SAM_INPUT_MODE,
        settings_sam_point_label=SETTINGS_SAM_POINT_LABEL,
        settings_sam_prompt=SETTINGS_SAM_PROMPT,
    )


def _apply_toolbar_icons(window: QMainWindow) -> None:
    ui_toolbars_module._apply_toolbar_icons(window)


def _restore_application_settings(window: QMainWindow, app_state: AppState) -> None:
    settings_binding_module._restore_application_settings(
        window,
        app_state,
        settings_window_width=SETTINGS_WINDOW_WIDTH,
        settings_window_height=SETTINGS_WINDOW_HEIGHT,
        settings_show_category_names=SETTINGS_SHOW_CATEGORY_NAMES,
        settings_show_annotation_ids=SETTINGS_SHOW_ANNOTATION_IDS,
        settings_marker_opacity=SETTINGS_MARKER_OPACITY,
        settings_eraser_size=SETTINGS_ERASER_SIZE,
        settings_brush_size=SETTINGS_BRUSH_SIZE,
        settings_sam_model=SETTINGS_SAM_MODEL,
        settings_sam_input_mode=SETTINGS_SAM_INPUT_MODE,
        settings_sam_point_label=SETTINGS_SAM_POINT_LABEL,
        settings_sam_prompt=SETTINGS_SAM_PROMPT,
    )


def _save_setting(key: str, value: Any) -> None:
    settings_binding_module._save_setting(key, value)


def _sam2_license_path() -> Path:
    return Path(__file__).resolve().parent / "licensing" / "sam_2_license.txt"


def _sam2_onnx_path(model_config: dict[str, Any], url_key: str) -> Path:
    onnx_url = _sam2_model_url(model_config, url_key)
    onnx_name = Path(urlparse(onnx_url).path).name
    if not onnx_name:
        raise ValueError("Unable to determine ONNX file name from model URL")

    app_data_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    if not app_data_dir:
        raise RuntimeError("Unable to resolve writable application data location")

    checkpoints_dir = Path(app_data_dir) / "sam2" / "checkpoints"
    checkpoints_dir.mkdir(parents=True, exist_ok=True)
    return checkpoints_dir / onnx_name


def _ensure_sam2_onnx_file_available(
    window: QMainWindow,
    model_config: dict[str, Any],
    url_key: str,
    display_label: str,
) -> Path | None:
    onnx_path = _sam2_onnx_path(model_config, url_key)
    if onnx_path.exists():
        return onnx_path

    onnx_url = _sam2_model_url(model_config, url_key)
    if not onnx_url:
        QMessageBox.critical(window, "SAM", f"Model {display_label} URL is missing.")
        return None

    progress_dialog = QProgressDialog(f"Preparing {display_label} download...", "Cancel", 0, 0, window)
    progress_dialog.setWindowTitle("SAM2 Model Download")
    progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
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

    thread.started.connect(worker.run)
    worker.progress.connect(bridge.on_progress)
    worker.failed.connect(bridge.on_failed)
    worker.finished.connect(bridge.on_finished)
    worker.canceled.connect(bridge.on_canceled)
    # DirectConnection is required: worker.run() is a blocking loop that never
    # yields to the worker thread's event loop, so a queued connection would
    # never deliver the cancel signal and the flag would never be set.
    progress_dialog.canceled.connect(worker.request_cancel, Qt.ConnectionType.DirectConnection)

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


def _ensure_sam2_onnx_files_available(window: QMainWindow, model_config: dict[str, Any]) -> tuple[Path, Path] | None:
    encoder_path = _ensure_sam2_onnx_file_available(
        window,
        model_config,
        url_key="onnx_encoder_url",
        display_label="SAM2 encoder ONNX",
    )
    if encoder_path is None:
        return None

    decoder_path = _ensure_sam2_onnx_file_available(
        window,
        model_config,
        url_key="onnx_decoder_url",
        display_label="SAM2 decoder ONNX",
    )
    if decoder_path is None:
        return None

    return encoder_path, decoder_path


def _show_license_agreement_dialog(window: QMainWindow, title: str, license_path: Path) -> bool:
    try:
        license_text = license_path.read_text(encoding="utf-8")
    except OSError as exc:
        QMessageBox.critical(window, title, f"Unable to read license text:\n{exc}")
        return False

    dialog = LicenseAgreementDialog(title, license_text, parent=window)
    return dialog.exec() == dialog.DialogCode.Accepted


def _show_sam2_license_intro_dialog(window: QMainWindow) -> None:
    dialog = QMessageBox(window)
    dialog.setWindowTitle("SAM2 License")
    dialog.setIcon(QMessageBox.Icon.Information)
    dialog.setText("To use the Segment Anything 2 Models you must first agree to the SAM2 license.")
    dialog.setStandardButtons(QMessageBox.StandardButton.NoButton)
    continue_button = dialog.addButton("Continue", QMessageBox.ButtonRole.AcceptRole)
    dialog.setDefaultButton(continue_button)
    dialog.exec()


def _ensure_sam2_license_accepted(window: QMainWindow) -> bool:
    from PySide6.QtCore import QSettings

    settings = QSettings()
    if settings.value(SETTINGS_ACCEPTED_SAM2_LICENSE, False, type=bool):
        return True

    _show_sam2_license_intro_dialog(window)

    accepted = _show_license_agreement_dialog(
        window,
        "SAM2 License Agreement",
        _sam2_license_path(),
    )
    if accepted:
        _save_setting(SETTINGS_ACCEPTED_SAM2_LICENSE, True)
    return accepted


def _ensure_selected_sam_model_ready(window: QMainWindow, app_state: AppState) -> bool:
    if app_state.sam_model == SAM_MODEL_NO_SELECTION:
        QMessageBox.information(window, "SAM", "Select a SAM 2 model before using the SAM tool.")
        return False
    if getattr(window, "_sam2_controller_loading", False):
        window.statusBar().showMessage("SAM model is still loading, please wait…", 3000)
        return False
    return _apply_sam_model_selection(window, app_state, app_state.sam_model)


def _apply_sam_model_selection(window: QMainWindow, app_state: AppState, model_name: str) -> bool:
    previous_model_name = app_state.sam_model
    if model_name == SAM_MODEL_NO_SELECTION:
        window._sam2_controller = None  # type: ignore[attr-defined]
        window._sam2_controller_loading = False  # type: ignore[attr-defined]
        _hide_sam_loading_dialog(window)
        if previous_model_name != SAM_MODEL_NO_SELECTION:
            _reset_pending_sam_preview(window, app_state)
        return True

    model_config = SAM2_MODELS_BY_DISPLAY_NAME.get(model_name)
    if model_config is None:
        QMessageBox.warning(window, "SAM", f"Unknown SAM 2 model selection: {model_name}")
        return False

    if not _ensure_sam2_license_accepted(window):
        return False

    model_runtime_config = str(model_config.get("config", model_name))

    expected_encoder_path = _sam2_onnx_path(model_config, "onnx_encoder_url")
    expected_decoder_path = _sam2_onnx_path(model_config, "onnx_decoder_url")
    current_controller = getattr(window, "_sam2_controller", None)
    if (
        isinstance(current_controller, SAM2Controller)
        and current_controller.config == model_runtime_config
        and current_controller.encoder_checkpoint_path == expected_encoder_path
        and current_controller.decoder_checkpoint_path == expected_decoder_path
        and current_controller.model is not None
    ):
        if previous_model_name != model_name:
            _reset_pending_sam_preview(window, app_state)
        return True

    onnx_paths = _ensure_sam2_onnx_files_available(window, model_config)
    if onnx_paths is None:
        return False
    encoder_path, decoder_path = onnx_paths

    controller = SAM2Controller(
        config=model_runtime_config,
        encoder_checkpoint_path=encoder_path,
        decoder_checkpoint_path=decoder_path,
    )

    window._sam2_controller = None  # type: ignore[attr-defined]
    window._sam2_controller_loading = True  # type: ignore[attr-defined]
    if previous_model_name != model_name:
        _reset_pending_sam_preview(window, app_state)
    _start_sam_model_init_async(window, app_state, controller, model_name)
    return True


def _save_window_settings(window: QMainWindow) -> None:
    settings_binding_module._save_window_settings(
        window,
        settings_window_width=SETTINGS_WINDOW_WIDTH,
        settings_window_height=SETTINGS_WINDOW_HEIGHT,
        save_setting=_save_setting,
    )


def _build_app_context(
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
) -> AppContext:
    return AppContext(
        window=window,
        app_state=app_state,
        recent_projects=recent_projects,
        update_selected_image=partial(_update_selected_image, window, app_state),
        refresh_annotation_visibility=partial(_refresh_annotation_visibility, window, app_state),
        on_annotation_selected=partial(_on_annotation_selected, window, app_state),
        on_bbox_geometry_changed=partial(_on_bbox_geometry_changed, window, app_state),
        can_edit_mask=partial(_allow_mask_tool_action, window, show_popup=True),
        on_mask_brushed=partial(_on_mask_brushed, window, app_state),
        on_mask_erased=partial(_on_mask_erased, window, app_state),
        save_window_settings=partial(_save_window_settings, window),
        shutdown_annotation_cache_executor=partial(_shutdown_annotation_cache_executor, window),
        apply_default_splitter_sizes=partial(_apply_default_splitter_sizes, window),
    )


def _wire_display_settings_bindings(window: QMainWindow, app_state: AppState) -> None:
    settings_binding_module._wire_display_settings_bindings(
        window,
        app_state,
        refresh_annotation_visibility=_refresh_annotation_visibility,
        save_setting=_save_setting,
        settings_show_category_names=SETTINGS_SHOW_CATEGORY_NAMES,
        settings_show_annotation_ids=SETTINGS_SHOW_ANNOTATION_IDS,
        settings_marker_opacity=SETTINGS_MARKER_OPACITY,
    )


def create_main_window() -> QMainWindow:
    return ui_initialization_module.create_main_window(AnnotationView)


def main() -> int:
    sys.argv = configure_from_argv(sys.argv)
    _configure_packaged_gpu_runtime_paths()

    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    app.setStyle("Fusion") #enable automatic support for dark mode

    if is_debug_trace_enabled():
        faulthandler.enable(all_threads=True)
        _debug_trace("faulthandler enabled")

    app.setOrganizationName("DabblingBadgerLLC")
    app.setApplicationName("Visverity")

    app_state = AppState()
    app_state.categories = []
    app_state.category_visibility = {}
    app_state.category_colors = {}
    app_state.selected_image_annotations = []
    app_state.annotation_visibility = {}
    app_state.sam_point_prompts = []
    app_state.sam_box_prompt = None
    app_state.sam_current_mask = None
    app_state.sam_current_score = None
    app.setProperty("app_state", app_state)
    recent_projects = RecentProjectsManager()

    window = create_main_window()
    window.app_state = app_state
    context = _build_app_context(window, app_state, recent_projects)
    _restore_application_settings(window, app_state)
    
    # Initialize undo/redo management
    undo_manager = UndoManager(main_window=window, undo_limit=100)
    window.undo_manager = undo_manager
    
    _ensure_image_list_controller(window, app_state).clear()
    _ensure_categories_list_controller(window, app_state).clear()
    _ensure_modalities_list_controller(window, app_state).clear()
    _ensure_annotations_list_controller(window).clear()
    _wire_actions(app, context)
    _wire_tool_mode_actions(window, app_state)
    _wire_brush_size_selector(window, app_state)
    _wire_eraser_size_selector(window, app_state)
    _wire_sam_controls(window, app_state)
    _wire_sam_commit_shortcuts(window, app_state)
    _wire_annotation_delete_shortcuts(window, app_state)
    _wire_annotation_buttons(window, app_state)
    _wire_category_buttons(window, app_state)
    _wire_category_hotkeys(app, window, app_state)

    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None:
        image_view.set_brush_size(app_state.brush_size_px)
        image_view.set_eraser_size(app_state.eraser_size_px)
        image_view.set_sam_input_mode(app_state.sam_input_mode)
        image_view.set_sam_point_label(app_state.sam_point_label)
        image_view.set_annotation_callbacks(
            on_bbox_selected=partial(_on_overlay_annotation_clicked, window, app_state),
            on_bbox_changed=context.on_bbox_geometry_changed,
            on_polygon_changed=partial(_on_polygon_geometry_changed, window, app_state),
            can_edit_mask=context.can_edit_mask,
            on_mask_brushed=context.on_mask_brushed,
            on_mask_erased=context.on_mask_erased,
            on_bbox_prompt=partial(_on_bbox_prompt, window, app_state),
            on_polygon_draw_start=partial(_on_polygon_draw_start, window, app_state),
            on_polygon_prompt=partial(_on_polygon_prompt, window, app_state),
            on_sam_point_prompt=partial(_on_sam_point_prompt, window, app_state),
            on_sam_box_prompt=partial(_on_sam_box_prompt, window, app_state),
            on_sam_commit_requested=partial(_commit_sam_preview_annotation, window, app_state),
            on_sam_reset_requested=partial(_reset_pending_sam_preview, window, app_state),
        )

    _wire_display_settings_bindings(window, app_state)

    app.aboutToQuit.connect(context.save_window_settings)
    app.aboutToQuit.connect(context.shutdown_annotation_cache_executor)

    _apply_toolbar_icons(window)
    window.show()
    QTimer.singleShot(0, context.apply_default_splitter_sizes)
    return app.exec()
