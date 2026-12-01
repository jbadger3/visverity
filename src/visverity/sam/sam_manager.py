"""SAM model management, lifecycle, and inference coordination."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any, Callable

import numpy as np
from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSizePolicy,
    QWidget,
)

from visverity.state.app_state import AppState
import logging
from visverity.sam.model_registry import MODEL_REGISTRY
from visverity.inference.inference_model_spec import (
    ModelCatalogEntry,
    ModelVariantSpec,
    ResolvedArtifactBundle,
    ResolvedModelSpec,
)
from visverity.inference.backend_ids import (
    BackendId,
    ONNX_BACKEND_ID,
    SUPPORTED_BACKEND_IDS,
    TORCH_BACKEND_ID,
)
from visverity.sam.backend_provider import SamBackendProvider
from visverity.sam.model_registry import SAM_LICENSE_POLICIES
from visverity.sam.sam_controller import SamController
from visverity.sam.inference_process_sam_controller import InferenceProcessSamController
from visverity.sam.onnx_backend import create_onnx_backend
from visverity.inference.inference_service import InferenceService
from visverity.inference.protocol import FileInput, WorkerRuntimeSpec
from visverity.services.runtime_jobs import RuntimeJobsService
from visverity.services.settings import settings_defaults as defaults
from visverity.ui.dialogs import LicenseAgreementDialog
from visverity.ui.busy_indicator import BusyIndicator


# Constants
SAM_MODEL_NO_SELECTION = defaults.SAM_MODEL
SAM_MODELS_BY_SELECTION = {
    (model.model_id, variant.variant_id): (model, variant)
    for model in MODEL_REGISTRY
    for variant in model.variants
}

_logger = logging.getLogger(__name__)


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


def _model_loading_label(
    model_spec: ModelCatalogEntry, variant_spec: ModelVariantSpec
) -> str:
    """Build a compact label for the model loading dialog."""
    label = str(
        variant_spec.display_name
        or f"{model_spec.display_name} {variant_spec.variant_id}"
    ).strip()
    if "(" in label and label.endswith(")"):
        label = label.rsplit("(", 1)[0].strip()
    return label


class SAMManager(QObject):
    """Manages SAM model selection, licensing, preparation, and inference lifecycle."""

    model_ready = Signal(str, str)  # model_id, variant_id
    model_loading = Signal(str, str)  # model_id, variant_id
    model_failed = Signal(str)  # error message
    model_canceled = Signal()
    modelsChanged = Signal()

    def __init__(
        self,
        app_state: AppState,
        parent: QObject | None = None,
        *,
        inference_service: InferenceService | None = None,
        set_runtime_sam_state: Callable[[QMainWindow, SamController | None, bool], None]
        | None = None,
        runtime_jobs: RuntimeJobsService | None = None,
    ) -> None:
        """Initialize SAM manager.

        Args:
            app_state: Application state object for storing model selection.
            parent: Optional parent QObject.
        """
        super().__init__(parent)
        self._app_state = app_state
        onnx_provider = create_onnx_backend()
        self._backend_providers: dict[BackendId, SamBackendProvider] = {
            ONNX_BACKEND_ID: onnx_provider
        }
        self._backend: BackendId = ONNX_BACKEND_ID
        self._model_specs = tuple(MODEL_REGISTRY)
        self._current_controller: SamController | None = None
        self._loaded_model_id: str | None = None
        self._loaded_variant_id: str | None = None
        self._is_loading = False
        self._load_job_id: str | None = None
        self._set_runtime_sam_state = set_runtime_sam_state
        self._runtime_jobs = runtime_jobs or RuntimeJobsService()
        self._shutting_down = False
        self._resetting_prompts = False
        self._loading_status: QWidget | None = None
        self._loading_spinner: BusyIndicator | None = None
        self._loading_label: QLabel | None = None
        self.model_ready.connect(self._hide_loading_status)
        self.model_failed.connect(self._hide_loading_status)
        self.model_canceled.connect(self._hide_loading_status)
        self._inference_service = (
            inference_service
            if inference_service is not None
            else InferenceService(self)
        )
        self._owns_inference_service = inference_service is None
        self._inference_client = self._inference_service.create_client()
        self._process_loading: (
            tuple[
                QMainWindow,
                InferenceProcessSamController,
                ModelCatalogEntry,
                ModelVariantSpec,
            ]
            | None
        ) = None
        self._process_epoch = 0
        self._process_target_model_id: str | None = None
        self._process_target_variant_id: str | None = None
        self._process_request_id: int | None = None
        self._inference_client.sessionReady.connect(self._on_process_model_ready)
        self._inference_client.sessionFailed.connect(self._on_process_failed)
        self._inference_client.sessionLost.connect(self._on_process_lost)
        self._inference_client.resultReady.connect(self._on_process_result)
        self._inference_client.requestFailed.connect(self._on_process_request_failed)
        self._app_state.selection.selectedImagePathChanged.connect(
            self._invalidate_process_request
        )
        self._wire()

    def _wire(self) -> None:
        # Listen for SAM prompt changes
        self._app_state.sam.promptChanged.connect(self.on_prompt_changed)

    def _set_runtime_state(
        self,
        window: QMainWindow,
        controller: SamController | None,
        loading: bool,
    ) -> None:
        callback = self._set_runtime_sam_state
        if callback is not None:
            callback(window, controller, loading)

    def _teardown_controller(
        self, controller: SamController | None, *, reason: str
    ) -> None:
        if controller is None:
            return
        teardown_fn = getattr(controller, "teardown", None)
        if not callable(teardown_fn):
            return
        try:
            teardown_fn()
            _logger.debug(f"controller teardown completed reason={reason}")
        except Exception as exc:
            _logger.debug(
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

    @property
    def model_specs(self) -> tuple[ModelCatalogEntry, ...]:
        return self._model_specs

    def register_backend_provider(
        self, backend: BackendId, provider: SamBackendProvider
    ) -> None:
        if (
            self._inference_client.owns_session
            or self._is_loading
            or self._current_controller is not None
        ):
            raise RuntimeError("Register backend providers before loading a model")
        if backend not in SUPPORTED_BACKEND_IDS:
            raise ValueError(f"Unsupported backend: {backend}")
        self._backend_providers[backend] = provider
        if backend == self._backend:
            self._set_active_backend(backend)

    def _set_active_backend(self, backend: BackendId) -> None:
        provider = self._backend_providers[backend]
        self._backend = backend
        self._model_specs = provider.models
        self.modelsChanged.emit()

    @property
    def model_options(self) -> tuple[tuple[str, str], ...]:
        return (
            (SAM_MODEL_NO_SELECTION, ""),
            *(
                (spec.model_id, variant.variant_id)
                for spec in self._model_specs
                for variant in spec.variants
            ),
        )

    def set_backend(
        self, backend: BackendId, *, preserve_selection: bool = False
    ) -> None:
        if backend == self._backend:
            return
        if backend not in self._backend_providers:
            if backend == TORCH_BACKEND_ID:
                raise ValueError(
                    "The PyTorch backend is available only in VisVerity Pro"
                )
            raise ValueError(
                f"The {backend} backend is not available in this application"
            )
        if preserve_selection:
            self._set_active_backend(backend)
            return
        self.reset_pending_preview()
        self._select_no_model()
        self._set_active_backend(backend)

    def get_model_spec(
        self, model_id: str, variant_id: str | None = None
    ) -> ModelCatalogEntry | None:
        matches = [spec for spec in self._model_specs if spec.model_id == model_id]
        if variant_id is None:
            return matches[0] if len(matches) == 1 else None
        return next(
            (
                spec
                for spec in matches
                if any(variant.variant_id == variant_id for variant in spec.variants)
            ),
            None,
        )

    def get_model_selection(
        self, model_id: str, variant_id: str
    ) -> tuple[ModelCatalogEntry, ModelVariantSpec] | None:
        model_spec = self.get_model_spec(model_id, variant_id)
        if model_spec is None:
            return None
        variant_spec = next(
            variant
            for variant in model_spec.variants
            if variant.variant_id == variant_id
        )
        return model_spec, variant_spec

    def get_model(self) -> SamController | None:
        """Get the current SAM controller, or None if not ready."""
        return self._current_controller if self.is_model_ready() else None

    def select_model(
        self, window: QMainWindow, model_id: str, variant_id: str | None = None
    ) -> bool:
        """Select and load a SAM model.

        Handles license acceptance and provider-owned asynchronous preparation.

        Args:
            window: Main window for dialogs.
            model_id: Stable family ID of the model to load in the active backend.
                variant_id: Stable size/configuration ID within the family.

        Returns:
            True if model is now ready or will be ready asynchronously, False if error.
        """
        if self._shutting_down:
            return False
        if model_id == SAM_MODEL_NO_SELECTION:
            if self._is_loading:
                QMessageBox.information(
                    window,
                    "SAM Model Busy",
                    "Wait for the current model transition to finish before changing the selection.",
                )
                return False
            if not self._confirm_process_model_change(window):
                return False
            return self._select_no_model()

        selection = self.get_model_selection(model_id, variant_id or "")
        if selection is None:
            if isinstance(window, QMainWindow):
                QMessageBox.warning(
                    window,
                    "SAM",
                    f"Unknown SAM model selection: {model_id} / {variant_id or ''}",
                )
            return False
        model_spec, variant_spec = selection

        selection_ids = (model_spec.model_id, variant_spec.variant_id)
        if self._is_loading and selection_ids == (
            self._process_target_model_id,
            self._process_target_variant_id,
        ):
            return True

        if self._is_loading:
            QMessageBox.information(
                window,
                "SAM Model Busy",
                "Wait for the current model transition to finish before selecting another model.",
            )
            return False

        if self._is_model_already_loaded(model_spec, variant_spec):
            return True

        if not self._confirm_process_model_change(window):
            return False

        if not self._ensure_license_accepted(window, model_spec):
            return False

        return self._prepare_model(window, model_spec, variant_spec)

    def ensure_selected_model_ready(self, window: QMainWindow) -> bool:
        """Ensure the selected SAM model is ready before prompt/inference actions."""
        model_id = self._app_state.sam.sam_model_id
        variant_id = self._app_state.sam.sam_variant_id
        selection = self.get_model_selection(model_id, variant_id)
        if model_id == SAM_MODEL_NO_SELECTION or selection is None:
            QMessageBox.information(
                window, "SAM", "Select a SAM model before using the SAM tool."
            )
            return False

        if self.is_loading():
            window.statusBar().showMessage(
                "SAM model is still loading, please wait...", 3000
            )
            return False

        if self.is_model_ready() and (
            self._loaded_model_id,
            self._loaded_variant_id,
        ) == (model_id, variant_id):
            return True

        return self.select_model(window, model_id, variant_id)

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
        has_pending_text = bool(self._app_state.sam.sam_prompt.strip())
        if not (
            has_pending_mask
            or has_pending_prompts
            or has_pending_box
            or has_pending_text
            or self._process_request_id is not None
        ):
            return False

        self._resetting_prompts = True
        try:
            self._app_state.sam.sam_prompt = ""
        finally:
            self._resetting_prompts = False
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
        load_job_id = self._load_job_id
        if load_job_id is not None:
            self._runtime_jobs.cancel_job(load_job_id)
        if self._is_loading:
            self._process_epoch += 1
            self._process_loading = None
            self._process_target_model_id = None
            self._process_target_variant_id = None
            self._inference_client.release()
            self._is_loading = False
            self.model_canceled.emit()

    def begin_shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self._process_epoch += 1
        self._hide_loading_status()
        self.cancel_loading()
        self._inference_client.close()
        self._teardown_controller(self._current_controller, reason="shutdown")
        self._current_controller = None
        self._loaded_model_id = None
        self._process_loading = None
        self._process_request_id = None
        self._is_loading = False

    @Slot()
    def shutdown(self) -> None:
        """Tear down SAM and finish worker shutdown for standalone instances."""
        self.begin_shutdown()
        if self._owns_inference_service:
            self._inference_service.shutdown()
        self._load_job_id = None

    def clear_prompts(self) -> None:
        """Clear SAM prompts from the current model."""
        self._invalidate_process_request()
        if self._current_controller is not None:
            self._current_controller.clear_prompts()

    def on_prompt_changed(self, prompt_text: str) -> None:
        """Store a SAM text prompt and rerun inference when current prompts allow it."""
        if self._resetting_prompts or not self.is_model_ready():
            return

        controller = self._current_controller
        if controller is None or controller.model is None:
            return

        try:
            controller.set_text_prompt(prompt_text)
        except Exception:
            return

        self._run_prediction_with_current_state(
            controller, error_context="submit_text_prompt"
        )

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
        self._run_prediction_with_current_state(
            controller, error_context="add_point_prompt"
        )

    def add_box_prompt(
        self, x0: float, y0: float, x1: float, y1: float, label: str
    ) -> None:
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

        prompts = self._app_state.sam.sam_box_prompts
        prompts.append((*box_prompt, normalized_label))
        self._app_state.sam.sam_box_prompts = prompts[-controller.max_box_prompts :]

        # Prepare image and run inference
        self._run_prediction_with_current_state(
            controller, error_context="add_box_prompt"
        )

    # Private methods

    def _run_prediction_with_current_state(
        self, controller: SamController, *, error_context: str
    ) -> None:
        selected_image_path = self._app_state.selection.selected_image_path
        if selected_image_path is None:
            return

        try:
            controller.set_text_prompt(self._app_state.sam.sam_prompt)
            controller.set_current_image(str(selected_image_path))
            if isinstance(controller, InferenceProcessSamController):
                self._process_request_id = self._inference_client.predict(
                    FileInput.from_path(selected_image_path),
                    controller.prompt_snapshot(),
                )
                return
            prediction = controller.predict()
        except Exception as e:
            _logger.exception(
                "SAM inference failed", extra={"fields": {"operation": error_context}}
            )
            QMessageBox.critical(None, "SAM Inference Error", str(e))
            return

        extract_masks_fn = getattr(controller, "extract_masks_from_prediction", None)
        if callable(extract_masks_fn):
            masks_array, scores_array = extract_masks_fn(prediction)  # type: ignore
        else:
            masks_array, scores_array = self._extract_masks_from_prediction(prediction)
        if masks_array is None or masks_array.ndim != 3 or masks_array.shape[0] == 0:
            self._app_state.sam.sam_current_masks = None
            self._app_state.sam.sam_current_scores = []
            self._app_state.sam.sam_review_selection = []
            self._app_state.sam.sam_review_active_mask_index = None
            return

        # Reset selection first so UI sync repopulates it from the latest rows.
        self._app_state.sam.sam_review_selection = []
        self._app_state.sam.sam_review_active_mask_index = None
        self._app_state.sam.sam_current_masks = np.array(
            masks_array, dtype=np.uint8, copy=True
        )
        all_scores: list[float] = []
        if isinstance(scores_array, np.ndarray) and scores_array.size > 0:
            all_scores = [
                coerced
                for coerced in (self._coerce_sam_score(score) for score in scores_array)
                if coerced is not None
            ]
        self._app_state.sam.sam_current_scores = all_scores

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
    def _extract_masks_from_prediction(
        prediction: Any,
    ) -> tuple[np.ndarray | None, np.ndarray | None]:
        """Extract controller-selected preview masks and optional scores."""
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
            _logger.debug("_extract_masks_from_prediction masks=None")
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
                f"_extract_masks_from_prediction unsupported_ndim={masks_array.ndim}"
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

    def _select_no_model(self, *, stop_process: bool = True) -> bool:
        """Deselect the current model."""
        self._hide_loading_status()
        self._process_epoch += 1
        self._process_loading = None
        self._process_target_model_id = None
        self._invalidate_process_request()
        if stop_process:
            self._inference_client.release()
        if self._load_job_id is not None:
            self._runtime_jobs.cancel_job(self._load_job_id)
        self._teardown_controller(self._current_controller, reason="select_no_model")
        self._current_controller = None
        self._loaded_model_id = None
        self._loaded_variant_id = None
        self._is_loading = False
        self._app_state.sam.sam_model_id = SAM_MODEL_NO_SELECTION
        self._app_state.sam.sam_variant_id = ""
        self._process_target_variant_id = None
        return True

    def _is_model_already_loaded(
        self, model_spec: ModelCatalogEntry, variant_spec: ModelVariantSpec
    ) -> bool:
        """Check if the requested model is already loaded and ready."""
        if self._current_controller is None or self._current_controller.model is None:
            return False

        return (
            self._loaded_model_id == model_spec.model_id
            and self._loaded_variant_id == variant_spec.variant_id
            and variant_spec.backend_id == self._backend
        )

    def _confirm_process_model_change(self, window: QMainWindow) -> bool:
        if not self._inference_client.can_select_model():
            QMessageBox.information(
                window,
                "SAM Model Busy",
                "Wait for the current model transition to finish before changing the selection.",
            )
            return False
        if not self._inference_client.has_inference_work:
            return True
        answer = QMessageBox.question(
            window,
            "Change SAM Model",
            "Inference is still running. Switch models and discard its result? "
            "The worker will be given time to finish and may be restarted if it times out.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _ensure_license_accepted(
        self, window: QMainWindow, model_spec: ModelCatalogEntry
    ) -> bool:
        """Ensure required SAM model license has been accepted by user."""
        from PySide6.QtCore import QSettings

        license_id = (
            model_spec.license_info.license_id if model_spec.license_info else None
        )
        policy = SAM_LICENSE_POLICIES.get(license_id or "")
        if policy is None:
            return True
        settings = QSettings()
        if settings.value(policy.settings_key, defaults.LICENSE_ACCEPTED, type=bool):
            return True

        display_name = model_spec.display_name
        self._show_license_intro_dialog(window, display_name)

        accepted = self._show_license_agreement_dialog(
            window,
            f"{display_name} License Agreement",
            policy.license_path,
        )
        if accepted:
            settings.setValue(policy.settings_key, True)

        return accepted

    @staticmethod
    def _show_license_intro_dialog(window: QMainWindow, display_name: str) -> None:
        """Show introductory license dialog."""
        dialog = QMessageBox(window)
        dialog.setWindowTitle(f"{display_name} License")
        dialog.setIcon(QMessageBox.Icon.Information)
        dialog.setText(f"To use {display_name} you must first agree to its license.")
        dialog.setStandardButtons(QMessageBox.StandardButton.NoButton)
        continue_button = dialog.addButton(
            "Continue", QMessageBox.ButtonRole.AcceptRole
        )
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

    def _show_loading_status(
        self, window: QMainWindow, model_name: str, *, coreml_first_load: bool = False
    ) -> None:
        if not isinstance(window, QMainWindow):
            return
        if self._loading_status is None:
            self._loading_status = QWidget(window.statusBar())
            self._loading_status.setObjectName("samModelLoadingStatus")
            layout = QHBoxLayout(self._loading_status)
            layout.setContentsMargins(2, 0, 2, 0)
            layout.setSpacing(6)
            self._loading_spinner = BusyIndicator(self._loading_status)
            self._loading_spinner.setAccessibleName("Loading SAM model")
            self._loading_label = QLabel(self._loading_status)
            self._loading_label.setMinimumWidth(0)
            self._loading_label.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
            layout.addWidget(self._loading_spinner)
            layout.addWidget(self._loading_label, 1)
            window.statusBar().insertPermanentWidget(0, self._loading_status, 1)
        if self._loading_label is not None:
            self._loading_label.setText(f"Loading SAM model: {model_name}")
            self._loading_label.setWordWrap(coreml_first_load)
            if coreml_first_load:
                self._loading_label.setText(
                    f"Loading SAM model: {model_name}\n"
                    "The first load may take several minutes while the model is "
                    "compiled for CoreML execution."
                )
            self._loading_label.setToolTip(self._loading_label.text())
        self._loading_status.show()
        if self._loading_spinner is not None:
            self._loading_spinner.set_busy(True)

    def _prepare_model(
        self,
        window: QMainWindow,
        model_spec: ModelCatalogEntry,
        variant_spec: ModelVariantSpec,
    ) -> bool:
        provider = self._backend_providers[self._backend]
        self._select_no_model(stop_process=False)
        self._process_epoch += 1
        epoch = self._process_epoch
        self._process_target_model_id = model_spec.model_id
        self._process_target_variant_id = variant_spec.variant_id
        self._is_loading = True
        self._app_state.sam.sam_model_id = model_spec.model_id
        self._app_state.sam.sam_variant_id = variant_spec.variant_id
        display_name = variant_spec.display_name or model_spec.display_name
        self._show_loading_status(
            window,
            _model_loading_label(model_spec, variant_spec),
            coreml_first_load=(
                sys.platform == "darwin"
                and model_spec.architecture_id == "sam3"
                and self._backend == ONNX_BACKEND_ID
            ),
        )
        self.model_loading.emit(model_spec.model_id, variant_spec.variant_id)

        def finished(payload: dict[str, Any]) -> None:
            if self._shutting_down or epoch != self._process_epoch:
                return
            self._load_job_id = None
            if payload.get("canceled"):
                self._is_loading = False
                self._process_target_model_id = None
                self._process_target_variant_id = None
                self._inference_client.release()
                self._set_runtime_state(window, None, False)
                self.model_canceled.emit()
                return
            try:
                resolved_artifacts = payload.get("resolved_artifacts")
                runtime_spec = payload.get("runtime_spec")
                if not isinstance(resolved_artifacts, ResolvedArtifactBundle):
                    raise TypeError(
                        "Preparation worker returned invalid resolved artifacts"
                    )
                if not isinstance(runtime_spec, WorkerRuntimeSpec):
                    raise TypeError(
                        "Preparation worker returned an invalid runtime spec"
                    )
                controller = provider.create_proxy(model_spec)
                self._process_loading = (window, controller, model_spec, variant_spec)
                resolved_model = ResolvedModelSpec(
                    model_id=model_spec.model_id,
                    variant_id=variant_spec.variant_id,
                    adapter_id=variant_spec.adapter_id,
                    architecture_id=model_spec.architecture_id,
                    resolved_artifacts=resolved_artifacts,
                    runtime=runtime_spec,
                )
                self._set_runtime_state(window, None, True)
                selection = self._inference_client.select_model(
                    resolved_model, display_name=display_name
                )
                if selection.status == "owned":
                    answer = QMessageBox.question(
                        window,
                        "Change Inference Model",
                        f"Take over the inference worker from {selection.model_name or 'the current model'}?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    if self._shutting_down or epoch != self._process_epoch:
                        return
                    if answer == QMessageBox.StandardButton.Yes:
                        selection = self._inference_client.select_model(
                            resolved_model,
                            display_name=display_name,
                            takeover=True,
                        )
                if selection.status not in ("ready", "loading"):
                    if selection.status != "owned":
                        message = (
                            f"Inference is running with {selection.model_name or 'the current model'}."
                            if selection.status == "busy"
                            else "Wait for the current model transition to finish."
                        )
                        QMessageBox.information(
                            window, "Inference Worker Busy", message
                        )
                    if not self._shutting_down and epoch == self._process_epoch:
                        self._select_no_model(stop_process=False)
                        self._set_runtime_state(window, None, False)
                        self.model_canceled.emit()
            except Exception as exc:
                failed(str(exc))

        def failed(message: str) -> None:
            if self._shutting_down or epoch != self._process_epoch:
                return
            _logger.error(
                "SAM model preparation failed: %s",
                message,
                extra={
                    "fields": {
                        "model_id": model_spec.model_id,
                        "variant_id": variant_spec.variant_id,
                    }
                },
            )
            self._load_job_id = None
            self._is_loading = False
            self._process_loading = None
            self._process_target_model_id = None
            self._process_target_variant_id = None
            self._hide_loading_status()
            self._inference_client.release()
            self._set_runtime_state(window, None, False)
            self.model_failed.emit(message)
            QMessageBox.critical(window, "SAM Model Preparation Failed", message)

        self._load_job_id = self._runtime_jobs.submit_worker_with_progress(
            window=window,
            worker=provider.prepare_worker(model_spec, variant_spec),
            category="sam_init",
            on_finished=finished,
            on_failed=failed,
            title="Preparing SAM Model",
            preparing_message=f"Preparing {display_name}",
            canceling_message="Canceling model preparation...",
            show_output_panel=True,
        )
        return True

    def _hide_loading_status(self, *_args: Any) -> None:
        if self._loading_spinner is not None:
            self._loading_spinner.set_busy(False)
        if self._loading_status is not None:
            self._loading_status.hide()

    def _invalidate_process_request(self, *_args: Any) -> None:
        request_id, self._process_request_id = self._process_request_id, None
        if request_id is not None:
            self._inference_client.cancel(request_id)

    def _on_process_model_ready(self, model_id: str, variant_id: str) -> None:
        if self._shutting_down:
            return
        loading = self._process_loading
        if loading is None or (loading[2].model_id, loading[3].variant_id) != (
            model_id,
            variant_id,
        ):
            return
        window, controller, model_spec, variant_spec = loading
        self._process_loading = None
        controller.model = True
        self._current_controller = controller
        self._loaded_model_id = model_spec.model_id
        self._loaded_variant_id = variant_spec.variant_id
        self._is_loading = False
        self._set_runtime_state(window, controller, False)
        display_name = variant_spec.display_name or model_spec.display_name
        window.statusBar().showMessage(
            f"SAM ready in inference process: {display_name}", 5000
        )
        self._process_target_model_id = None
        self._process_target_variant_id = None
        self.model_ready.emit(model_spec.model_id, variant_spec.variant_id)

    def _on_process_failed(self, message: str) -> None:
        if self._shutting_down:
            return
        if self._process_loading is None and self._current_controller is None:
            return
        _logger.error("SAM inference process failed: %s", message)
        self._process_loading = None
        self._process_target_model_id = None
        self._process_target_variant_id = None
        self._process_request_id = None
        self._teardown_controller(self._current_controller, reason="process_failed")
        self._current_controller = None
        self._loaded_model_id = None
        self._loaded_variant_id = None
        self._is_loading = False
        self._hide_loading_status()
        window = self.parent()
        if isinstance(window, QMainWindow):
            self._set_runtime_state(window, None, False)
            QMessageBox.critical(
                window,
                "SAM Inference Process Error",
                f"{message}\n\nUse the SAM tool to reload the selected model, or select another model. "
                "Pending inference will not be replayed.",
            )
        self.model_failed.emit(message)

    def _on_process_request_failed(self, request_id: int, message: str) -> None:
        if self._shutting_down or request_id != self._process_request_id:
            return
        self._process_request_id = None
        _logger.warning("SAM process inference failed: %s", message)
        window = self.parent()
        if isinstance(window, QMainWindow):
            window.statusBar().showMessage(f"SAM inference: {message}", 5000)
            if not message.startswith("Cancelled"):
                QMessageBox.critical(window, "SAM Inference Error", message)

    def _on_process_lost(self) -> None:
        if self._shutting_down:
            return
        window = self._process_loading[0] if self._process_loading else self.parent()
        self._select_no_model(stop_process=False)
        sam = self._app_state.sam
        sam.sam_current_masks = None
        sam.sam_current_scores = []
        sam.sam_review_selection = []
        sam.sam_review_active_mask_index = None
        sam.sam_point_prompts = []
        sam.sam_box_prompt = None
        if isinstance(window, QMainWindow):
            self._set_runtime_state(window, None, False)
        self.model_canceled.emit()

    def _on_process_result(self, request_id: int, result: dict[str, Any]) -> None:
        if request_id != self._process_request_id:
            return
        self._process_request_id = None
        masks = result.get("masks")
        if not isinstance(masks, np.ndarray) or masks.ndim != 3:
            _logger.warning("SAM inference returned invalid masks")
            return
        raw_scores = result.get("scores")
        scores = []
        if isinstance(raw_scores, np.ndarray) and raw_scores.size == len(masks):
            scores = [
                coerced
                for score in raw_scores.reshape(-1).tolist()
                if (coerced := self._coerce_sam_score(score)) is not None
            ]
        self._app_state.sam.sam_review_selection = []
        self._app_state.sam.sam_review_active_mask_index = None
        self._app_state.sam.sam_current_masks = masks if len(masks) else None
        self._app_state.sam.sam_current_scores = (
            scores if len(scores) == len(masks) else []
        )
