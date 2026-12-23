from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
import faulthandler
import logging
import os
from pathlib import Path
from queue import Queue
import shutil
import sys
import threading
from typing import Any, BinaryIO
from uuid import uuid4

from visverity.app_support.logging_runtime import JsonLogFormatter, _SafeStreamHandler
from visverity.app_support import performance_trace as perf

from visverity.inference.adapter import InferenceAdapter, ONNXRUNTIME_ADAPTER_ID
from visverity.inference.backend_ids import ONNX_BACKEND_ID
from visverity.inference.inference_model_spec import ResolvedModelSpec
from visverity.inference.protocol import (
    MAX_MESSAGE_BYTES,
    PROTOCOL_VERSION,
    ErrorResponse,
    InspectRequest,
    InspectResponse,
    InferResponse,
    LoadModelRequest,
    UnloadModelRequest,
    UnloadModelResponse,
    InferenceRequest,
    LoadResponse,
    InferenceProtocolError,
    ReadyResponse,
    decode_message,
    encode_message,
    request_from_dict,
)

_logger = logging.getLogger(__name__)


def build_adapter(model_spec: ResolvedModelSpec) -> InferenceAdapter:
    runtime = model_spec.runtime
    if runtime.backend != ONNX_BACKEND_ID:
        raise InferenceProtocolError(
            "The PyTorch backend is available only in VisVerity Pro"
        )
    if model_spec.adapter_id != ONNXRUNTIME_ADAPTER_ID:
        raise InferenceProtocolError(
            f"Unsupported adapter {model_spec.adapter_id!r} for the ONNX backend"
        )
    if model_spec.architecture_id not in ("sam2", "sam3"):
        raise InferenceProtocolError(
            f"Unsupported ONNX SAM architecture {model_spec.architecture_id!r}"
        )
    from visverity.app_support.pyenv import ensure_path_visible_to_python

    runtime_path = (
        Path(runtime.runtime_path) if runtime.runtime_path is not None else None
    )
    if runtime_path is not None:
        if not runtime_path.is_absolute() or not runtime_path.is_dir():
            raise InferenceProtocolError(
                "Selected ONNX runtime must be an existing absolute directory"
            )
        packages_path = runtime_path / "packages"
        if not packages_path.is_dir():
            raise InferenceProtocolError(
                "Selected ONNX runtime is missing its packages directory"
            )
        ensure_path_visible_to_python(packages_path)
    elif sys.platform.lower() == "linux":
        raise InferenceProtocolError(
            "Linux ONNX workers require a prepared runtime path"
        )
    paths = {
        artifact.artifact_id: Path(artifact.local_path)
        for artifact in model_spec.resolved_artifacts.artifacts
    }
    if any(not path.is_file() for path in paths.values()):
        raise InferenceProtocolError("A model artifact is missing or unreadable")
    from visverity.sam.sam_inference_adapter import SamInferenceAdapter

    if model_spec.architecture_id == "sam2":
        from visverity.sam.sam2_controller import SAM2Controller

        controller = SAM2Controller(
            model_spec.architecture_id,
            paths["encoder"],
            paths["decoder"],
            runtime_path=runtime_path,
        )
    else:
        from visverity.sam.sam3_controller import SAM3Controller

        controller = SAM3Controller(
            image_encoder_checkpoint_path=paths["image_encoder"],
            image_encoder_data_path=paths.get("image_encoder_data"),
            language_encoder_checkpoint_path=paths.get("text_encoder")
            or paths["language_encoder"],
            language_encoder_data_path=paths.get("text_encoder_data")
            or paths.get("language_encoder_data"),
            decoder_checkpoint_path=paths["decoder"],
            decoder_data_path=paths.get("decoder_data"),
            runtime_path=runtime_path,
        )
    return SamInferenceAdapter(controller)


class InferenceProcessWorker:
    def __init__(
        self,
        input_stream: BinaryIO,
        output_stream: BinaryIO,
        *,
        adapter_factory: Callable[
            [ResolvedModelSpec], InferenceAdapter
        ] = build_adapter,
        session_directory: str | None = None,
        process_token: str = "",
    ) -> None:
        self._input_stream = input_stream
        self._input_buffer: Queue[bytes] = Queue(maxsize=2)
        self._input_error: Exception | None = None
        self._output = output_stream
        self._factory = adapter_factory
        self._adapter: InferenceAdapter | None = None
        self._inference_token: str | None = None
        self._session_directory = Path(session_directory) if session_directory else None
        self._process_token = process_token
        if self._session_directory is not None:
            directory = self._session_directory
            if (
                not process_token
                or directory.is_symlink()
                or (directory / ".owner").read_text(encoding="ascii") != process_token
            ):
                raise InferenceProtocolError(
                    "Invalid inference session directory ownership"
                )

    def _monitor_pipe(self) -> None:
        """
        Runs in a separate thread to monitor the input stream for cancellation or closure
        by the parent process allowing interruption of the inference process.
        """
        try:
            while True:
                line = self._input_stream.readline(MAX_MESSAGE_BYTES + 2)
                if not line:
                    break
                self._input_buffer.put(line)
        except Exception as exc:
            self._input_error = exc
        finally:
            if self._session_directory is None:
                self._input_buffer.put(b"")
            else:
                try:
                    directory = self._session_directory
                    if (
                        not directory.is_symlink()
                        and (directory / ".owner").read_text(encoding="ascii")
                        == self._process_token
                    ):
                        shutil.rmtree(directory, ignore_errors=True)
                finally:
                    os._exit(0)

    def send(self, message: dict[str, Any]) -> None:
        self._output.write(encode_message(message))
        self._output.flush()

    def handle(
        self, request: InferenceRequest
    ) -> LoadResponse | UnloadModelResponse | InspectResponse | InferResponse:
        if isinstance(request, LoadModelRequest):
            if self._adapter is not None:
                raise InferenceProtocolError("A worker can load only one model session")
            if self._process_token and request.process_token != self._process_token:
                raise InferenceProtocolError(
                    "Load request does not match the worker process token"
                )
            model_spec = request.model_spec
            fields = {
                "request_id": request.id,
                "model_id": model_spec.model_id,
                "variant_id": model_spec.variant_id,
                "architecture": model_spec.architecture_id,
                "backend": model_spec.runtime.backend,
                "adapter_id": model_spec.adapter_id,
            }
            adapter = None
            try:
                with perf.span(
                    "worker.model_load",
                    request_id=request.id,
                    model_id=model_spec.model_id,
                    variant_id=model_spec.variant_id,
                    architecture=model_spec.architecture_id,
                    backend=model_spec.runtime.backend,
                    device=model_spec.runtime.device,
                ):
                    adapter = self._factory(model_spec)
                    adapter.initialize()
            except Exception as exc:
                _logger.exception(
                    "Inference model load failed",
                    extra={"fields": fields},
                )
                if adapter is not None:
                    with suppress(Exception):
                        adapter.teardown()
                context = (
                    f"{model_spec.runtime.backend} model {model_spec.model_id!r}/{model_spec.variant_id!r}"
                    f" with adapter {model_spec.adapter_id!r}"
                )
                if model_spec.runtime.runtime_path is not None:
                    context += f" on {model_spec.runtime.device} using runtime {model_spec.runtime.runtime_path}"
                raise InferenceProtocolError(
                    f"Failed to load {context}: {type(exc).__name__}: {exc}"
                ) from exc
            self._adapter = adapter
            self._inference_token = request.inference_token
            return LoadResponse(
                id=request.id,
                process_token=request.process_token,
                inference_token=request.inference_token,
            )

        if isinstance(request, UnloadModelRequest):
            if request.process_token != self._process_token:
                raise InferenceProtocolError(
                    "Unload request does not match the worker process token"
                )
            if (
                self._adapter is None
                or request.inference_token != self._inference_token
            ):
                raise InferenceProtocolError(
                    "Unload request does not match the loaded inference token"
                )
            self._adapter.teardown()
            self._adapter = None
            self._inference_token = None
            return UnloadModelResponse(
                id=request.id,
                process_token=request.process_token,
                inference_token=request.inference_token,
            )

        if request.process_token != self._process_token or self._adapter is None:
            raise InferenceProtocolError("No matching loaded session")
        if request.inference_token != self._inference_token:
            raise InferenceProtocolError(
                "Inference request does not match the loaded model token"
            )
        if isinstance(request, InspectRequest):
            return InspectResponse(
                id=request.id,
                process_token=request.process_token,
                inference_token=request.inference_token,
                metadata=dict(self._adapter.inspect()),
            )
        import numpy as np

        from visverity.inference.shared_inference_output import SharedInferenceOutput

        with perf.request_context(request.id):
            with perf.span("worker.predict"):
                named_outputs = self._adapter.predict(request.media, request.prompts)
        if any(not isinstance(name, str) or not name for name in named_outputs):
            raise InferenceProtocolError("Adapter output names must be non-empty text")
        outputs = []
        try:
            with perf.span(
                "worker.output_write",
                request_id=request.id,
                output_count=len(named_outputs),
                output_bytes=sum(
                    value.nbytes
                    for value in named_outputs.values()
                    if isinstance(value, np.ndarray)
                )
                if perf.enabled()
                else 0,
            ):
                for name, array in named_outputs.items():
                    output = SharedInferenceOutput(
                        directory=request.output_directory,
                        request_id=request.id,
                        name=name,
                    )
                    try:
                        descriptor = SharedInferenceOutput.write(
                            output.to_dict(), np.asarray(array)
                        )
                        outputs.append(SharedInferenceOutput.from_dict(descriptor))
                    except Exception:
                        output.close()
                        raise
        except Exception:
            for output in outputs:
                output.close()
            raise
        return InferResponse(
            id=request.id,
            process_token=request.process_token,
            outputs=outputs,
            inference_token=request.inference_token,
        )

    def run(self) -> None:
        threading.Thread(
            target=self._monitor_pipe, daemon=True, name="inference-control-reader"
        ).start()
        self.send(
            ReadyResponse(
                process_token=self._process_token,
                protocol_version=PROTOCOL_VERSION,
            ).to_dict()
        )
        try:
            while True:
                line = self._input_buffer.get()
                if not line:
                    if self._input_error is not None:
                        raise self._input_error
                    return
                request_data: dict[str, Any] = {}
                request: InferenceRequest | None = None
                try:
                    request_data = decode_message(line)
                    request = request_from_dict(request_data)
                    response = self.handle(request)
                    self.send(response.to_dict())
                except Exception as exc:
                    request_id = (
                        request.id if request is not None else request_data.get("id")
                    )
                    process_token = (
                        request.process_token
                        if request is not None
                        else request_data.get("process_token")
                    )
                    inference_token = (
                        request.inference_token
                        if request is not None
                        else request_data.get("inference_token")
                    )
                    if not isinstance(inference_token, str) or not inference_token:
                        inference_token = None
                    self.send(
                        ErrorResponse(
                            error=str(exc),
                            id=request_id,
                            process_token=process_token,
                            inference_token=inference_token,
                        ).to_dict()
                    )
                    if len(line) > MAX_MESSAGE_BYTES:
                        return
        finally:
            if self._adapter is not None:
                self._adapter.teardown()


def main(
    *,
    adapter_factory: Callable[[ResolvedModelSpec], InferenceAdapter] | None = None,
) -> int:
    sys.stdout.flush()
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as protocol_output:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        sys.stdout = sys.stderr
        faulthandler.enable(file=sys.stderr, all_threads=True)
        session_directory = os.environ.get("VISVERITY_INFERENCE_SESSION_DIR")
        from PySide6.QtCore import QCoreApplication

        QCoreApplication.setOrganizationName("DabblingBadgerLLC")
        QCoreApplication.setApplicationName("VisVerity")
        handler = _SafeStreamHandler(sys.stderr)
        handler.setFormatter(JsonLogFormatter(uuid4().hex))
        logger = logging.getLogger("visverity")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        logger.addHandler(handler)
        try:
            InferenceProcessWorker(
                sys.stdin.buffer,
                protocol_output,
                adapter_factory=adapter_factory or build_adapter,
                session_directory=session_directory,
                process_token=os.environ.get("VISVERITY_INFERENCE_PROCESS_TOKEN", ""),
            ).run()
        except BrokenPipeError:
            return 1
        except Exception:
            _logger.exception("Inference worker terminated unexpectedly")
            return 1
        finally:
            logger.removeHandler(handler)
            handler.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
