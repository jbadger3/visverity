from __future__ import annotations

from dataclasses import dataclass, replace
import logging
from typing import TYPE_CHECKING, Any, Callable, Literal

from PySide6.QtCore import QObject, QThread, Qt, Signal

from visverity.inference.backend_ids import BackendId, SUPPORTED_BACKEND_IDS
from visverity.inference.inference_model_spec import (
    ModelCatalogEntry,
    ModelVariantSpec,
    ResolvedModelSpec,
)
from visverity.inference.inference_process_manager import InferenceProcessManager
from visverity.inference.protocol import FileInput

if TYPE_CHECKING:
    from visverity.services.runtime_jobs import BaseWorker

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RegisteredBackend:
    worker_module: str
    prepare_worker: Callable[[ModelCatalogEntry, ModelVariantSpec], BaseWorker]

    def __post_init__(self) -> None:
        if not self.worker_module.strip():
            raise ValueError("Worker module must not be empty")
        if not callable(self.prepare_worker):
            raise TypeError("Preparation worker factory must be callable")


@dataclass(frozen=True, slots=True)
class ModelSelection:
    status: Literal["ready", "loading", "busy", "owned", "transitioning"]
    model_name: str | None = None


class InferenceClient(QObject):
    """Feature-facing handle for one service's inference sessions.

    Create one client per feature with ``service.create_client()`` and keep it
    as a member rather than subclassing it. On the service's Qt thread, connect
    its session and request signals before calling ``select_model()``: an
    already-loaded model can emit ``sessionReady`` immediately.

    Handle a refused selection in the feature UI. Once the model is ready,
    call ``predict()`` and use the returned request ID to match results or cancel
    the request. Interpret the named outputs in the feature, and clear any
    session-specific state on ``sessionLost``. Call ``release()`` to give up the
    session while keeping the client, or ``close()`` when disposing of it.
    """

    sessionReady = Signal(str, str)
    sessionFailed = Signal(str)
    sessionLost = Signal()
    resultReady = Signal(int, object)
    inspectionReady = Signal(int, object)
    requestFailed = Signal(int, str)

    def __init__(self, service: InferenceService) -> None:
        super().__init__(service)
        self._service = service
        self._closed = False

    def select_model(
        self,
        model_spec: ResolvedModelSpec,
        *,
        display_name: str | None = None,
        takeover: bool = False,
    ) -> ModelSelection:
        self._check_open()
        return self._service._select_model(
            self, model_spec, display_name=display_name, takeover=takeover
        )

    def predict(self, media: FileInput, prompts: dict[str, Any] | None = None) -> int:
        self._check_open()
        return self._service._predict(self, media, prompts)

    def inspect(self) -> int:
        self._check_open()
        return self._service._inspect(self)

    def cancel(self, request_id: int) -> None:
        self._check_open()
        self._service._cancel(self, request_id)

    @property
    def owns_session(self) -> bool:
        return self._service._owner is self

    @property
    def has_inference_work(self) -> bool:
        return self.owns_session and self._service._process_manager.has_inference_work

    def can_select_model(self) -> bool:
        return (
            not self.owns_session or self._service._process_manager.can_select_model()
        )

    def release(self) -> None:
        self._check_open()
        self._service._release(self)

    def close(self) -> None:
        self._service._check_thread()
        if not self._closed:
            self._closed = True
            self._service._release(self)
            self.setParent(None)

    def _check_open(self) -> None:
        self._service._check_thread()
        if self._closed:
            raise RuntimeError("Inference client is closed")


class InferenceService(QObject):
    """Owns the inference process and registers backends and model catalogs."""

    activityChanged = Signal(bool)
    activityDescriptionChanged = Signal()
    _sessionFailurePending = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._process_manager = InferenceProcessManager(self)
        self._worker_output_buffer = ""
        self._shutting_down = False
        self._owner: InferenceClient | None = None
        self._requested_model: ResolvedModelSpec | None = None
        self._requests: set[int] = set()
        self._failure_pending = False
        self._model_labels: list[tuple[ResolvedModelSpec, str]] = []
        self._backends: dict[str, RegisteredBackend] = {}
        self._catalogs: dict[str, tuple[ModelCatalogEntry, ...]] = {}
        self._process_manager.sessionReady.connect(self._session_ready)
        self._process_manager.sessionFailed.connect(self._queue_session_failure)
        self._sessionFailurePending.connect(
            self._session_failed, Qt.ConnectionType.QueuedConnection
        )
        self._process_manager.resultReady.connect(
            self._result_ready, Qt.ConnectionType.QueuedConnection
        )
        self._process_manager.inspectionReady.connect(
            self._inspection_ready, Qt.ConnectionType.QueuedConnection
        )
        self._process_manager.requestFailed.connect(
            self._request_failed, Qt.ConnectionType.QueuedConnection
        )
        self._process_manager.outputReceived.connect(self._log_worker_output)
        self._process_manager.sessionStopped.connect(self._flush_worker_output)
        self._process_manager.activityChanged.connect(self.activityChanged)
        self._process_manager.activityChanged.connect(self.activityDescriptionChanged)
        self._process_manager.stateChanged.connect(self.activityDescriptionChanged)

    @property
    def process_manager(self) -> InferenceProcessManager:
        return self._process_manager

    @property
    def active_work(self) -> bool:
        """Whether the shared inference worker is loading or processing work."""
        return self._process_manager.active_work

    @property
    def running_inference(self) -> bool:
        """Whether inference is running or queued for the loaded model."""
        manager = self._process_manager
        return (
            manager.has_inference_work
            and manager.loaded_model_spec is not None
            and manager.state in ("ready", "busy", "switching", "stopping", "failed")
        )

    @property
    def activity_description(self) -> str:
        """Describe the work currently performed by the shared worker."""
        manager = self._process_manager
        if not manager.active_work:
            return ""
        if self.running_inference and manager.loaded_model_spec is not None:
            model = manager.loaded_model_spec
            name = next(
                (label for spec, label in self._model_labels if spec == model),
                model.model_id,
            )
            return f"Running {name} inference..."
        if manager.state == "ready":
            return ""
        model = self._requested_model
        if model is None and self._model_labels:
            model = self._model_labels[0][0]
        name = next(
            (label for spec, label in self._model_labels if spec == model),
            model.model_id if model is not None else "model",
        )
        return f"Loading {name}..."

    def create_client(self) -> InferenceClient:
        self._check_thread()
        return InferenceClient(self)

    @property
    def shutdown_pending(self) -> bool:
        return self._process_manager.worker_running

    def begin_shutdown(self) -> None:
        self._check_thread()
        if self._shutting_down:
            return
        self._shutting_down = True
        owner = self._owner
        self._clear_session()
        self._process_manager.stop()
        if owner is not None:
            owner.sessionLost.emit()

    def shutdown(self) -> None:
        self.begin_shutdown()
        self._process_manager.shutdown()

    def _check_thread(self) -> None:
        if QThread.currentThread() != self.thread():
            raise RuntimeError("Inference service must be used on its owning Qt thread")

    def _select_model(
        self,
        owner: InferenceClient,
        model_spec: ResolvedModelSpec,
        *,
        display_name: str | None = None,
        takeover: bool = False,
    ) -> ModelSelection:
        manager = self._process_manager
        loaded = manager.loaded_model_spec
        current_name = next(
            (label for spec, label in self._model_labels if spec == loaded),
            loaded.model_id if loaded is not None else None,
        )

        if self._shutting_down or self._failure_pending:
            return ModelSelection("transitioning", current_name)
        if owner is not self._owner:
            if manager.has_inference_work:
                return ModelSelection("busy", current_name)
            if not manager.can_take_over:
                return ModelSelection("transitioning", current_name)
            if (self._owner is not None or loaded is not None) and not takeover:
                return ModelSelection("owned", current_name)
        elif not manager.can_select_model():
            return ModelSelection("transitioning", current_name)

        manager.select_model(model_spec)
        previous_owner = self._owner
        if previous_owner is not owner:
            self._requests.clear()
        self._owner = owner
        self._requested_model = model_spec
        model_name = (
            display_name
            or (current_name if loaded == model_spec else None)
            or model_spec.model_id
        )
        self._model_labels = [(model_spec, model_name)]
        if loaded is not None and loaded != model_spec and current_name is not None:
            self._model_labels.append((loaded, current_name))
        self.activityDescriptionChanged.emit()
        ready = manager.state == "ready" and manager.loaded_model_spec == model_spec
        if previous_owner is not None and previous_owner is not owner:
            previous_owner.sessionLost.emit()
        if ready and self._owner is owner and self._requested_model == model_spec:
            owner.sessionReady.emit(model_spec.model_id, model_spec.variant_id)
        return ModelSelection("ready" if ready else "loading", model_name)

    def _predict(
        self, owner: InferenceClient, media: FileInput, prompts: dict[str, Any] | None
    ) -> int:
        manager = self._process_manager
        if (
            owner is not self._owner
            or self._requested_model is None
            or manager.loaded_model_spec != self._requested_model
        ):
            raise RuntimeError("This inference client does not own a loaded model")
        request_id = manager.predict(media, prompts)
        self._requests.add(request_id)
        return request_id

    def _inspect(self, owner: InferenceClient) -> int:
        manager = self._process_manager
        if (
            owner is not self._owner
            or self._requested_model is None
            or manager.loaded_model_spec != self._requested_model
        ):
            raise RuntimeError("This inference client does not own a loaded model")
        request_id = manager.inspect()
        self._requests.add(request_id)
        return request_id

    def _cancel(self, owner: InferenceClient, request_id: int) -> None:
        if owner is self._owner and request_id in self._requests:
            self._process_manager.cancel(request_id)

    def _release(self, owner: InferenceClient) -> None:
        if owner is self._owner:
            self._clear_session()
            self._process_manager.stop()

    def _clear_session(self) -> None:
        self._owner = None
        self._requested_model = None
        self._requests.clear()

    def _session_ready(self, model_id: str, variant_id: str) -> None:
        if (
            self._owner is not None
            and self._process_manager.loaded_model_spec == self._requested_model
        ):
            self._owner.sessionReady.emit(model_id, variant_id)

    def _queue_session_failure(self, message: str) -> None:
        if self._owner is not None:
            self._failure_pending = True
            self._sessionFailurePending.emit(message)

    def _session_failed(self, message: str) -> None:
        self._failure_pending = False
        owner = self._owner
        self._clear_session()
        if owner is not None:
            owner.sessionFailed.emit(message)

    def _take_request_owner(self, request_id: int) -> InferenceClient | None:
        if request_id not in self._requests:
            return None
        self._requests.remove(request_id)
        return self._owner

    def _result_ready(self, request_id: int, result: dict[str, Any]) -> None:
        owner = self._take_request_owner(request_id)
        if owner is not None:
            owner.resultReady.emit(request_id, result)

    def _inspection_ready(self, request_id: int, metadata: dict[str, Any]) -> None:
        owner = self._take_request_owner(request_id)
        if owner is not None:
            owner.inspectionReady.emit(request_id, metadata)

    def _log_worker_output(self, text: str) -> None:
        self._worker_output_buffer += text
        while "\n" in self._worker_output_buffer:
            line, self._worker_output_buffer = self._worker_output_buffer.split("\n", 1)
            _logger.info("Inference worker: %s", line.rstrip())
        if len(self._worker_output_buffer) >= 65536:
            self._flush_worker_output()

    def _flush_worker_output(self) -> None:
        if self._worker_output_buffer:
            _logger.info("Inference worker: %s", self._worker_output_buffer.rstrip())
            self._worker_output_buffer = ""

    def _request_failed(self, request_id: int, message: str) -> None:
        owner = self._take_request_owner(request_id)
        if owner is not None:
            owner.requestFailed.emit(request_id, message)

    def register_backend(
        self,
        backend_id: BackendId,
        *,
        worker_module: str,
        prepare_worker: Callable[[ModelCatalogEntry, ModelVariantSpec], BaseWorker],
    ) -> None:
        if backend_id not in SUPPORTED_BACKEND_IDS:
            raise ValueError(f"Unsupported backend ID: {backend_id}")
        if backend_id in self._backends:
            raise ValueError(f"Backend is already registered: {backend_id}")
        self._backends[backend_id] = RegisteredBackend(worker_module, prepare_worker)

    def get_backend(self, backend_id: BackendId) -> RegisteredBackend:
        try:
            return self._backends[backend_id]
        except KeyError as exc:
            raise KeyError(f"Unknown inference backend: {backend_id}") from exc

    def register_catalog(
        self, backend_id: BackendId, models: tuple[ModelCatalogEntry, ...]
    ) -> None:
        self.get_backend(backend_id)
        if backend_id in self._catalogs:
            raise ValueError(
                f"Model catalog is already registered for backend: {backend_id}"
            )

        model_ids = [model.model_id for model in models]
        if len(set(model_ids)) != len(model_ids):
            raise ValueError("Model IDs must be unique within a backend catalog")
        for model in models:
            if not any(variant.backend_id == backend_id for variant in model.variants):
                raise ValueError(
                    f"Model {model.model_id!r} has no variants for backend {backend_id!r}"
                )

        self._catalogs[backend_id] = tuple(models)

    def models_for_task(
        self, backend_id: BackendId, task_id: str
    ) -> tuple[ModelCatalogEntry, ...]:
        self.get_backend(backend_id)
        if not task_id.strip():
            raise ValueError("Task ID must not be empty")
        try:
            catalog = self._catalogs[backend_id]
        except KeyError as exc:
            raise KeyError(
                f"No model catalog is registered for backend: {backend_id}"
            ) from exc

        available: list[ModelCatalogEntry] = []
        for model in catalog:
            if task_id not in model.task_ids:
                continue
            variants = tuple(
                variant
                for variant in model.variants
                if variant.backend_id == backend_id
            )
            if variants:
                available.append(
                    model
                    if variants == model.variants
                    else replace(model, variants=variants)
                )
        return tuple(available)

    def models_for_achitecture_id(
        self, backend_id: BackendId, architecture_id: str
    ) -> tuple[ModelCatalogEntry, ...]:
        self.get_backend(backend_id)
        if not architecture_id.strip():
            raise ValueError("Architecture ID must not be empty")
        try:
            catalog = self._catalogs[backend_id]
        except KeyError as exc:
            raise KeyError(
                f"No model catalog is registered for backend: {backend_id}"
            ) from exc

        available: list[ModelCatalogEntry] = []
        for model in catalog:
            if model.architecture_id != architecture_id:
                continue
            variants = tuple(
                variant
                for variant in model.variants
                if variant.backend_id == backend_id
            )
            if variants:
                available.append(
                    model
                    if variants == model.variants
                    else replace(model, variants=variants)
                )
        return tuple(available)
