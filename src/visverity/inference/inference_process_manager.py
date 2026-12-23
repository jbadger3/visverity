from __future__ import annotations

from pathlib import Path
import logging
import tempfile
from typing import Any
from uuid import uuid4

from PySide6.QtCore import (
    QObject,
    QProcess,
    QProcessEnvironment,
    QThread,
    QTimer,
    Signal,
)

from visverity.inference.protocol import (
    MAX_MESSAGE_BYTES,
    PROTOCOL_VERSION,
    ErrorResponse,
    FileInput,
    InspectRequest,
    InspectResponse,
    InferRequest,
    InferResponse,
    LoadModelRequest,
    LoadResponse,
    UnloadModelRequest,
    UnloadModelResponse,
    InferenceProtocolError,
    ReadyResponse,
    decode_message,
    encode_message,
    response_from_dict,
)
from visverity.inference.backend_ids import (
    BackendId,
    ONNX_BACKEND_ID,
    SUPPORTED_BACKEND_IDS,
)
from visverity.inference.inference_model_spec import (
    ResolvedModelSpec,
)
from visverity.app_support.worker_launch import build_worker_launch_config
from visverity.app_support import performance_trace as perf

_logger = logging.getLogger(__name__)

_CLEANUP_RETRY_INTERVAL_MS = 100
_CLEANUP_MAX_ATTEMPTS = 30


class InferenceProcessManager(QObject):
    """Qt-owned supervisor for one model process and its shared output leases."""

    sessionReady = Signal(str, str)
    sessionStopped = Signal()
    sessionFailed = Signal(str)
    resultReady = Signal(int, object)
    inspectionReady = Signal(int, object)
    requestFailed = Signal(int, str)
    stateChanged = Signal(str)
    activityChanged = Signal(bool)
    outputReceived = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        startup_timeout_ms: int = 15000,
        load_timeout_ms: int = 300000,
        switch_timeout_ms: int = 10000,
        stop_timeout_ms: int = 1500,
    ) -> None:
        super().__init__(parent)
        self._worker_commands: dict[BackendId, str | tuple[str, tuple[str, ...]]] = {}
        self.register_worker_module(
            ONNX_BACKEND_ID, "visverity.inference.inference_process_worker"
        )
        self._startup_timeout_ms = startup_timeout_ms
        self._load_timeout_ms = load_timeout_ms
        self._switch_timeout_ms = switch_timeout_ms
        self._stop_timeout_ms = stop_timeout_ms
        self._process: QProcess | None = None
        self._desired_model_spec: ResolvedModelSpec | None = None
        self._worker_model_spec: ResolvedModelSpec | None = None
        self._process_token = ""
        self._next_request_id = 0
        self._inference_token: str | None = None
        self._active: (
            LoadModelRequest | UnloadModelRequest | InspectRequest | InferRequest | None
        ) = None
        self._active_discarded = False
        self._unload_requires_restart = False
        self._pending_inference_request: InferRequest | None = None
        self._session_directory: tempfile.TemporaryDirectory | None = None
        self._cleanup_pending = False
        self._buffer = bytearray()
        self._stderr = ""
        self._state = "idle"
        self._active_work = False
        self._faulted = False
        self._shutting_down = False
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.timeout.connect(
            lambda: self._fail("Inference worker startup/model load timed out")
        )
        self._switch_deadline = QTimer(self)
        self._switch_deadline.setSingleShot(True)
        self._switch_deadline.timeout.connect(self._restart_for_desired_model)
        self._stop_timer = QTimer(self)
        self._stop_timer.setSingleShot(True)
        self._stop_timer.timeout.connect(self._escalate_stop)

    @property
    def state(self) -> str:
        return self._state

    def can_select_model(self) -> bool:
        return (
            not self._shutting_down
            and not self._cleanup_pending
            and self._state
            in (
                "idle",
                "ready",
                "busy",
                "failed",
            )
        )

    @property
    def has_inference_work(self) -> bool:
        return (
            isinstance(self._active, (InferRequest, InspectRequest))
            or self._pending_inference_request is not None
        )

    @property
    def active_work(self) -> bool:
        return self._active_work

    @property
    def can_take_over(self) -> bool:
        return (
            not self._shutting_down
            and not self.has_inference_work
            and (
                self._state == "ready"
                or (self._state in ("idle", "failed") and not self.worker_running)
            )
        )

    @property
    def loaded_model_spec(self) -> ResolvedModelSpec | None:
        return self._worker_model_spec

    @property
    def worker_running(self) -> bool:
        return self._process is not None

    @property
    def process_id(self) -> int:
        return int(self._process.processId()) if self._process is not None else 0

    def _check_thread(self) -> None:
        if QThread.currentThread() != self.thread():
            raise RuntimeError(
                "Inference supervisor must be used on its owning Qt thread"
            )

    def _set_state(self, state: str) -> None:
        if self._state != state:
            self._state = state
            self.stateChanged.emit(state)
        self._update_activity()

    def _update_activity(self) -> None:
        active = (
            self._state in ("starting", "loading", "busy", "switching", "unloading")
            or self.has_inference_work
            or isinstance(self._active, LoadModelRequest)
            or (
                self._state in ("idle", "stopping")
                and self._desired_model_spec is not None
            )
        )
        if active != self._active_work:
            self._active_work = active
            self.activityChanged.emit(active)

    def _new_request_id(self) -> int:
        self._next_request_id += 1
        return self._next_request_id

    def register_worker_module(self, backend_id: BackendId, module: str) -> None:
        self._check_thread()
        if backend_id not in SUPPORTED_BACKEND_IDS:
            raise ValueError(f"Unsupported inference backend {backend_id!r}")
        if backend_id in self._worker_commands:
            raise ValueError(
                f"Inference worker already registered for backend {backend_id!r}"
            )
        if not module.strip():
            raise ValueError("Inference worker module must not be empty")
        self._worker_commands[backend_id] = module

    def select_model(
        self,
        model_spec: ResolvedModelSpec,
    ) -> None:
        self._check_thread()
        if self._shutting_down:
            raise RuntimeError("Inference supervisor has been shut down")
        if not isinstance(model_spec, ResolvedModelSpec):
            raise InferenceProtocolError("A resolved model specification is required")
        backend = model_spec.runtime.backend
        if backend not in self._worker_commands:
            raise InferenceProtocolError(
                f"No inference worker registered for backend {backend!r}"
            )
        if self._desired_model_spec == model_spec and self._state not in (
            "failed",
            "idle",
        ):
            return
        if not self.can_select_model():
            raise RuntimeError(
                f"Cannot select a model while the worker is {self._state}"
            )
        self._desired_model_spec = model_spec
        if self._process is None:
            self._start()
            return
        if self._state in ("starting", "failed"):
            return
        if self._worker_model_spec == self._desired_model_spec:
            return
        self._begin_model_switch()

    def _can_reuse_worker_for_desired(self) -> bool:
        return (
            self._worker_model_spec is not None
            and self._desired_model_spec is not None
            and self._worker_model_spec.runtime == self._desired_model_spec.runtime
        )

    def _begin_model_switch(self) -> None:
        self._fail_pending_inference("Cancelled because the selected model changed")
        self._switch_deadline.start(self._switch_timeout_ms)
        if isinstance(self._active, (InferRequest, InspectRequest)):
            if not self._active_discarded:
                self.cancel(self._active.id)
            self._set_state("switching")
            return
        if isinstance(self._active, LoadModelRequest):
            self._deadline.stop()
            self._set_state("switching")
            return
        if isinstance(self._active, UnloadModelRequest):
            self._set_state("switching")
            return
        if self._worker_model_spec is None:
            self._load_desired_model()
            return
        self._send_unload()

    def _load_desired_model(self) -> None:
        if self._desired_model_spec is None:
            self._begin_stop()
            return
        if self._process is None:
            self._start()
            return
        desired_model = self._desired_model_spec
        self._inference_token = uuid4().hex
        request = LoadModelRequest(
            id=self._new_request_id(),
            process_token=self._process_token,
            inference_token=self._inference_token,
            model_spec=desired_model,
        )
        self._active = request
        self._active_discarded = False
        self._switch_deadline.stop()
        self._set_state("loading")
        self._deadline.start(self._load_timeout_ms)
        self._write(request)

    def _send_unload(self) -> None:
        if self._worker_model_spec is None or self._inference_token is None:
            self._load_desired_model()
            return
        request = UnloadModelRequest(
            id=self._new_request_id(),
            process_token=self._process_token,
            inference_token=self._inference_token,
        )
        self._active = request
        self._active_discarded = False
        self._set_state("unloading")
        self._switch_deadline.start(self._switch_timeout_ms)
        self._write(request)

    def _restart_for_desired_model(self) -> None:
        if self._process is None or self._desired_model_spec is None:
            return
        self._switch_deadline.stop()
        self._deadline.stop()
        self._clear_active()
        self._worker_model_spec = None
        self._inference_token = None
        self._set_state("stopping")
        self._process.kill()

    def predict(self, media: FileInput, prompts: dict[str, Any] | None = None) -> int:
        self._check_thread()
        if self._desired_model_spec is None or self._state in (
            "stopping",
            "failed",
            "idle",
            "switching",
            "unloading",
        ):
            raise RuntimeError("Select a model before submitting inference")
        inference_token = self._inference_token
        if inference_token is None:
            raise RuntimeError("The selected model is not ready for inference")
        if self._session_directory is None:
            raise InferenceProtocolError("Inference output directory is unavailable")
        request_id = self._new_request_id()
        request = InferRequest(
            id=request_id,
            process_token=self._process_token,
            inference_token=inference_token,
            media=media,
            prompts=prompts,
            output_directory=self._session_directory.name,
        )
        perf.event(
            "inference.submitted", request_id=request_id, worker_pid=self.process_id
        )

        previous_pending, self._pending_inference_request = (
            self._pending_inference_request,
            request,
        )
        if previous_pending is not None:
            perf.event(
                "inference.superseded",
                request_id=previous_pending.id,
                worker_pid=self.process_id,
            )
            self.requestFailed.emit(
                previous_pending.id, "Superseded by a newer request"
            )
        if isinstance(self._active, InferRequest):
            self.cancel(self._active.id)
        if self._state == "ready" and self._active is None:
            pending, self._pending_inference_request = (
                self._pending_inference_request,
                None,
            )
            if pending is not None:
                self._send_inference_request(pending)
        return request.id

    def inspect(self) -> int:
        self._check_thread()
        if (
            self._state != "ready"
            or self._active is not None
            or self._inference_token is None
        ):
            raise RuntimeError("The selected model is not ready for inspection")
        request = InspectRequest(
            self._new_request_id(), self._process_token, self._inference_token
        )
        self._active = request
        self._active_discarded = False
        try:
            self._write(request)
        except Exception:
            self._clear_active()
            raise
        self._set_state("busy")
        return request.id

    def cancel(self, request_id: int) -> None:
        self._check_thread()
        if (
            self._pending_inference_request is not None
            and self._pending_inference_request.id == request_id
        ):
            _pending, self._pending_inference_request = (
                self._pending_inference_request,
                None,
            )
            perf.event(
                "inference.cancelled_pending",
                request_id=request_id,
                worker_pid=self.process_id,
            )
            self.requestFailed.emit(request_id, "Cancelled before execution")
            self._update_activity()
        elif (
            isinstance(self._active, (InferRequest, InspectRequest))
            and self._active.id == request_id
            and not self._active_discarded
        ):
            self._active_discarded = True
            perf.event(
                "inference.cancelled_active",
                request_id=request_id,
                worker_pid=self.process_id,
            )
            self.requestFailed.emit(
                request_id,
                "Cancelled; any running computation will finish and be discarded",
            )

    def stop(self) -> None:
        self._check_thread()
        self._desired_model_spec = None
        self._switch_deadline.stop()
        self._begin_stop()

    def shutdown(self) -> None:
        self._check_thread()
        self._shutting_down = True
        self.stop()
        process = self._process
        if process is not None and not process.waitForFinished(self._stop_timeout_ms):
            process.kill()
            process.waitForFinished(3000)

    def _start(self) -> None:
        if (
            self._shutting_down
            or self._desired_model_spec is None
            or self._process is not None
        ):
            return
        command = self._worker_commands[self._desired_model_spec.runtime.backend]
        self._faulted = False
        if isinstance(command, str):
            try:
                executable, arguments, environment = build_worker_launch_config(command)
            except RuntimeError as exc:
                self._fail(str(exc))
                return
        else:
            executable, arguments = command
            environment = QProcessEnvironment.systemEnvironment()
        self._worker_model_spec = None
        self._inference_token = None
        self._process_token = uuid4().hex
        self._faulted = False
        self._buffer.clear()
        self._stderr = ""
        process = QProcess(self)
        self._process = process
        self._session_directory = tempfile.TemporaryDirectory(
            prefix="visverity-inference-session-"
        )
        (Path(self._session_directory.name) / ".owner").write_text(
            self._process_token, encoding="ascii"
        )
        environment.insert(
            "VISVERITY_INFERENCE_SESSION_DIR", self._session_directory.name
        )
        environment.insert("VISVERITY_INFERENCE_PROCESS_TOKEN", self._process_token)
        process.setProcessEnvironment(environment)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.readyReadStandardOutput.connect(self._read_stdout)
        process.readyReadStandardError.connect(self._read_stderr)
        process.finished.connect(self._finished)
        process.errorOccurred.connect(self._process_error)
        self._set_state("starting")
        self._deadline.start(self._startup_timeout_ms)
        process.start(executable, list(arguments))

    def _write(
        self,
        message: LoadModelRequest | UnloadModelRequest | InspectRequest | InferRequest,
    ) -> None:
        if self._process is None:
            raise InferenceProtocolError("Inference worker is not running")
        data = encode_message(message.to_dict())
        if self._process.write(data) != len(data):
            raise InferenceProtocolError("Failed to send inference control message")

    def _send_pending_inference(self) -> None:
        if (
            self._state != "ready"
            or self._active is not None
            or self._pending_inference_request is None
        ):
            return
        pending, self._pending_inference_request = self._pending_inference_request, None
        try:
            self._send_inference_request(pending)
        except Exception as exc:
            perf.event(
                "inference.failed",
                request_id=pending.id,
                worker_pid=self.process_id,
                discarded=False,
                stage="send",
            )
            self.requestFailed.emit(pending.id, str(exc))
            self._update_activity()

    def _send_inference_request(self, request: InferRequest) -> None:
        if self._process is None or self._session_directory is None:
            raise InferenceProtocolError(
                "Inference worker or output directory is unavailable"
            )
        if request.process_token != self._process_token:
            raise InferenceProtocolError(
                "Inference request belongs to a different worker process"
            )
        if request.inference_token != self._inference_token:
            raise InferenceProtocolError(
                "Inference request belongs to a different model load"
            )
        self._active = request
        self._active_discarded = False
        try:
            self._write(request)
        except Exception:
            self._clear_active()
            raise
        perf.event("inference.sent", request_id=request.id, worker_pid=self.process_id)
        self._set_state("busy")

    def _read_stdout(self) -> None:
        process = self._process
        if process is None:
            return
        self._buffer.extend(process.readAllStandardOutput().data())
        try:
            while b"\n" in self._buffer:
                raw, _, remainder = self._buffer.partition(b"\n")
                self._buffer = bytearray(remainder)
                if self._state not in ("stopping", "failed"):
                    self._handle_message(decode_message(bytes(raw)))
            if len(self._buffer) > MAX_MESSAGE_BYTES:
                raise InferenceProtocolError(
                    "Worker control message exceeds the size limit"
                )
        except Exception as exc:
            self._fail(f"Invalid inference worker response: {exc}")

    def _handle_message(self, message: dict[str, Any]) -> None:
        response = response_from_dict(message)
        if isinstance(response, ReadyResponse):
            if (
                self._state != "starting"
                or response.protocol_version != PROTOCOL_VERSION
            ):
                raise InferenceProtocolError(
                    "Unexpected readiness or incompatible worker protocol"
                )
            if response.process_token != self._process_token:
                raise InferenceProtocolError(
                    "Worker token does not match the started process"
                )
            self._load_desired_model()
            return
        if self._active is None:
            raise InferenceProtocolError("Unexpected inference session response")

        if isinstance(response, ErrorResponse):
            if response.id is not None and response.id != self._active.id:
                raise InferenceProtocolError(
                    "Worker error does not match the active request"
                )
            if response.process_token not in (None, self._process_token):
                raise InferenceProtocolError("Worker error belongs to another session")
            if (
                response.inference_token is not None
                and response.inference_token != self._active.inference_token
            ):
                raise InferenceProtocolError(
                    "Worker error belongs to another model load"
                )
            if isinstance(self._active, LoadModelRequest):
                failed_model_spec = self._active.model_spec
                self._inference_token = None
                self._worker_model_spec = None
                if failed_model_spec != self._desired_model_spec:
                    self._restart_for_desired_model()
                else:
                    self._fail(response.error)
            elif isinstance(self._active, UnloadModelRequest):
                self._restart_for_desired_model()
            else:
                self._complete_error(response.error)
            return
        if isinstance(self._active, LoadModelRequest) and isinstance(
            response, LoadResponse
        ):
            if (
                response.id != self._active.id
                or response.process_token != self._process_token
                or response.inference_token != self._active.inference_token
            ):
                raise InferenceProtocolError(
                    "Worker load response does not match the active request"
                )
            loaded_model_spec = self._active.model_spec
            self._deadline.stop()
            self._active = None
            self._worker_model_spec = loaded_model_spec
            if self._worker_model_spec != self._desired_model_spec:
                self._begin_model_switch()
                return
            self._switch_deadline.stop()
            self._set_state("ready")
            if self._worker_model_spec is not None:
                self.sessionReady.emit(
                    self._worker_model_spec.model_id, self._worker_model_spec.variant_id
                )
            self._send_pending_inference()
            return
        if isinstance(self._active, UnloadModelRequest) and isinstance(
            response, UnloadModelResponse
        ):
            unload = self._active
            if (
                response.id != unload.id
                or response.process_token != self._process_token
                or response.inference_token != unload.inference_token
            ):
                raise InferenceProtocolError(
                    "Worker unload response does not match the active request"
                )
            can_reuse = self._can_reuse_worker_for_desired()
            self._deadline.stop()
            self._switch_deadline.stop()
            self._active = None
            self._inference_token = None
            self._worker_model_spec = None
            if self._desired_model_spec is None:
                self._begin_stop()
            elif can_reuse:
                self._load_desired_model()
            else:
                self._begin_stop()
            return
        if isinstance(self._active, InspectRequest) and isinstance(
            response, InspectResponse
        ):
            active = self._active
            if (
                response.id != active.id
                or response.process_token != self._process_token
                or response.inference_token != active.inference_token
            ):
                raise InferenceProtocolError(
                    "Worker inspection response does not match the active request"
                )
            discarded = self._active_discarded
            self._clear_active()
            if self._desired_model_spec != self._worker_model_spec:
                self._begin_model_switch()
                return
            self._switch_deadline.stop()
            self._set_state("ready")
            if not discarded:
                self.inspectionReady.emit(active.id, response.metadata)
            self._send_pending_inference()
            return
        if not isinstance(self._active, InferRequest) or not isinstance(
            response, InferResponse
        ):
            raise InferenceProtocolError(
                "Worker response type does not match the active request"
            )
        active = self._active
        if not isinstance(active, InferRequest):
            raise InferenceProtocolError("No active inference request exists")
        if (
            response.id != active.id
            or response.process_token != self._process_token
            or response.inference_token != active.inference_token
        ):
            raise InferenceProtocolError(
                "Worker inference response does not match the active request"
            )
        output_directory = Path(active.output_directory).resolve(strict=True)
        perf.event(
            "inference.response_received",
            request_id=active.id,
            worker_pid=self.process_id,
        )
        outputs = {}
        with perf.span(
            "inference.output_read",
            request_id=active.id,
            worker_pid=self.process_id,
            output_count=len(response.outputs),
        ):
            for output in response.outputs:
                if (
                    output.request_id != active.id
                    or output.name is None
                    or output.path.parent != output_directory
                    or output.path.parent.is_symlink()
                    or output.path.parent.resolve(strict=True) != output_directory
                    or output.path.name != f"output-{active.id}-{output.token}.bin"
                ):
                    raise InferenceProtocolError(
                        "Worker inference output is outside the active request"
                    )
                outputs[output.name] = output.read(output.to_dict())
                output.close()
        discarded = self._active_discarded
        perf.event(
            "inference.completed",
            request_id=active.id,
            worker_pid=self.process_id,
            discarded=discarded,
        )
        self._clear_active()
        if self._desired_model_spec != self._worker_model_spec:
            self._begin_model_switch()
            return
        self._switch_deadline.stop()
        self._set_state("ready")
        if not discarded:
            self.resultReady.emit(active.id, outputs)
        self._send_pending_inference()

    def _clear_active(self) -> None:
        _active, self._active = self._active, None
        self._active_discarded = False

    def _fail_pending_inference(self, message: str) -> None:
        pending, self._pending_inference_request = self._pending_inference_request, None
        if pending is not None:
            perf.event(
                "inference.cancelled_pending",
                request_id=pending.id,
                worker_pid=self.process_id,
            )
            self.requestFailed.emit(pending.id, message)

    def _complete_error(self, message: str) -> None:
        active = self._active
        discarded = self._active_discarded
        if isinstance(active, InferRequest):
            perf.event(
                "inference.failed",
                request_id=active.id,
                worker_pid=self.process_id,
                discarded=discarded,
            )
        self._clear_active()
        if self._desired_model_spec != self._worker_model_spec:
            self._begin_model_switch()
            return
        self._switch_deadline.stop()
        self._set_state("ready")
        if active is not None and not discarded:
            self.requestFailed.emit(active.id, message)
        self._send_pending_inference()

    def _read_stderr(self) -> None:
        if self._process is not None:
            text = bytes(self._process.readAllStandardError().data()).decode(
                "utf-8", errors="replace"
            )
            self._stderr = (self._stderr + text)[-16000:]
            self.outputReceived.emit(text)

    def _begin_stop(self) -> None:
        self._switch_deadline.stop()
        self._fail_pending_inference("Session closed before execution")
        if isinstance(self._active, (InferRequest, InspectRequest)):
            self.cancel(self._active.id)
        if self._cleanup_pending:
            return
        if self._process is None:
            self._set_state("idle")
            return
        if self._state == "stopping":
            return
        self._deadline.stop()
        self._set_state("stopping")
        self._inference_token = None
        self._process.closeWriteChannel()
        self._stop_timer.start(self._stop_timeout_ms)

    def _escalate_stop(self) -> None:
        if self._process is not None:
            self._process.kill()

    def _fail(self, message: str) -> None:
        if self._faulted:
            return
        _logger.error(
            "Inference worker session failed: %s",
            message,
            extra={
                "fields": {
                    "state": self._state,
                    "worker_pid": self.process_id,
                    "request_id": self._active.id if self._active is not None else None,
                    "stderr_tail": self._stderr[-2000:],
                }
            },
        )
        self._faulted = True
        self._desired_model_spec = None
        self._switch_deadline.stop()
        self._deadline.stop()
        self._begin_stop()
        self._set_state("failed")
        self.sessionFailed.emit(message)
        if self._process is not None:
            self._process.kill()

    def _process_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._fail("Inference worker could not start")
            self._finished(-1, QProcess.ExitStatus.CrashExit)

    def _finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        process = self._process
        if process is None or self._cleanup_pending:
            return
        self._cleanup_pending = True
        self._read_stdout()
        self._read_stderr()
        expected = self._state in ("stopping", "failed")
        if not expected:
            _logger.error(
                "Inference worker exited unexpectedly",
                extra={
                    "fields": {"exit_code": exit_code, "exit_status": exit_status.name}
                },
            )
        self._deadline.stop()
        self._switch_deadline.stop()
        self._stop_timer.stop()
        if isinstance(self._active, InferRequest):
            perf.event(
                "inference.worker_exited",
                request_id=self._active.id,
                worker_pid=self.process_id,
                discarded=self._active_discarded,
                expected=expected,
            )
        active = self._active
        active_discarded = self._active_discarded
        self._clear_active()
        self._worker_model_spec = None
        self._inference_token = None
        if not expected:
            self._set_state("stopping")
        self._cleanup_finished_process(
            process, exit_code, expected, active, active_discarded, 1
        )

    def _cleanup_finished_process(
        self,
        process: QProcess,
        exit_code: int,
        expected: bool,
        active: LoadModelRequest
        | UnloadModelRequest
        | InspectRequest
        | InferRequest
        | None,
        active_discarded: bool,
        attempt: int,
    ) -> None:
        cleanup_error: str | None = None
        if self._session_directory is not None:
            try:
                self._session_directory.cleanup()
            except PermissionError as exc:
                if attempt < _CLEANUP_MAX_ATTEMPTS:
                    if attempt == 1:
                        _logger.warning(
                            "Inference output cleanup is blocked for %s; retrying: %s",
                            self._session_directory.name,
                            exc,
                        )
                    QTimer.singleShot(
                        _CLEANUP_RETRY_INTERVAL_MS,
                        self,
                        lambda: self._cleanup_finished_process(
                            process,
                            exit_code,
                            expected,
                            active,
                            active_discarded,
                            attempt + 1,
                        ),
                    )
                    return
                cleanup_error = (
                    f"Inference output cleanup failed for "
                    f"{self._session_directory.name}: {exc}"
                )
                _logger.error(
                    "Inference output cleanup failed for %s",
                    self._session_directory.name,
                    exc_info=True,
                )
            self._session_directory = None
        self._process = None
        process.deleteLater()
        self._cleanup_pending = False
        if cleanup_error is not None:
            self._faulted = True
            self._desired_model_spec = None
            self._fail_pending_inference(cleanup_error)
            if (
                isinstance(active, (InferRequest, InspectRequest))
                and not active_discarded
            ):
                self.requestFailed.emit(active.id, cleanup_error)
            self._set_state("failed")
            self.sessionFailed.emit(cleanup_error)
        elif not expected:
            self._desired_model_spec = None
            self._fail_pending_inference("Inference worker exited before execution")
            if (
                isinstance(active, (InferRequest, InspectRequest))
                and not active_discarded
            ):
                self.requestFailed.emit(
                    active.id, "Inference worker exited during execution"
                )
            self._set_state("failed")
            self.sessionFailed.emit(
                f"Inference worker exited ({exit_code}). {self._stderr[-2000:]}"
            )
        else:
            self._set_state("failed" if self._faulted else "idle")
        self.sessionStopped.emit()
        if self._desired_model_spec is not None:
            self._start()
