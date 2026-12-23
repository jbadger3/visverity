from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast, Protocol

from visverity.inference.backend_ids import (
    BackendId,
    ONNX_BACKEND_ID,
    SUPPORTED_BACKEND_IDS,
)
from visverity.inference.inference_model_spec import ResolvedModelSpec

if TYPE_CHECKING:
    from visverity.inference.shared_inference_output import SharedInferenceOutput


PROTOCOL_VERSION = 10
MAX_MESSAGE_BYTES = 1024 * 1024


class InferenceProtocolError(ValueError):
    pass


def encode_message(message: dict[str, Any]) -> bytes:
    try:
        encoded = json.dumps(message, allow_nan=False, separators=(",", ":")).encode(
            "utf-8"
        )
    except (TypeError, ValueError) as exc:
        raise InferenceProtocolError(str(exc)) from exc
    if len(encoded) > MAX_MESSAGE_BYTES:
        raise InferenceProtocolError("Control message exceeds the size limit")
    return encoded + b"\n"


def decode_message(raw: bytes) -> dict[str, Any]:
    def _reject_constant(value: str) -> None:
        raise InferenceProtocolError(f"Invalid JSON constant: {value}")

    if len(raw) > MAX_MESSAGE_BYTES:
        raise InferenceProtocolError("Control message exceeds the size limit")
    try:
        message = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, UnicodeError) as exc:
        raise InferenceProtocolError(str(exc)) from exc
    if not isinstance(message, dict):
        raise InferenceProtocolError("Control message must be an object")
    return message


@dataclass(frozen=True)
class FileInput:
    path: str

    @classmethod
    def from_path(cls, path: str | Path) -> FileInput:
        resolved = Path(path).resolve(strict=True)
        if not resolved.is_file():
            raise InferenceProtocolError("Media input must be a file")
        return cls(str(resolved))

    @classmethod
    def from_dict(cls, data: Any) -> FileInput:
        if not isinstance(data, dict):
            raise InferenceProtocolError("Media input must be an object")
        path = data["path"]
        if not Path(path).is_absolute():
            raise InferenceProtocolError("Media path must be absolute")
        return cls(path)

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path}


@dataclass(frozen=True)
class WorkerRuntimeSpec:
    """Worker-lifetime configuration retained when loading another compatible model."""

    backend: BackendId = ONNX_BACKEND_ID
    runtime_path: str | None = None
    device: Literal["cpu", "cuda"] | None = None

    def __post_init__(self) -> None:
        if self.backend not in SUPPORTED_BACKEND_IDS:
            raise InferenceProtocolError(
                f"Unsupported worker backend: {self.backend!r}"
            )
        if self.runtime_path is not None and (
            not isinstance(self.runtime_path, str)
            or not Path(self.runtime_path).is_absolute()
        ):
            raise InferenceProtocolError("Runtime path must be absolute")
        if self.backend == "torch":
            if self.runtime_path is None:
                raise InferenceProtocolError(
                    "Torch workers require an absolute runtime path"
                )
            if self.device not in {"cpu", "cuda"}:
                raise InferenceProtocolError(
                    "Torch workers require an explicit CPU/CUDA device"
                )

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "runtime_path": self.runtime_path,
            "device": self.device,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WorkerRuntimeSpec:
        return cls(
            backend=cast(BackendId, data.get("backend")),
            runtime_path=data.get("runtime_path"),
            device=data.get("device"),
        )


@dataclass(frozen=True)
class LoadModelRequest:
    """Load a model under a new inference token in an available worker."""

    id: int
    process_token: str
    inference_token: str
    model_spec: ResolvedModelSpec
    request_type: Literal["load"] = field(default="load", init=False)

    def __post_init__(self) -> None:
        if not self.inference_token:
            raise InferenceProtocolError("Inference token must not be empty")
        if not isinstance(self.model_spec, ResolvedModelSpec):
            raise InferenceProtocolError("A resolved model specification is required")

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_type": self.request_type,
            "id": self.id,
            "process_token": self.process_token,
            "inference_token": self.inference_token,
            "model_spec": self.model_spec.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LoadModelRequest:
        if data["request_type"] != "load":
            raise InferenceProtocolError(
                f"Initialization failed! {cls.__name__} expected request_type 'load'. Received request_type {data['request_type']!r}."
            )
        try:
            model_spec = ResolvedModelSpec.from_dict(data["model_spec"])
        except (KeyError, TypeError, ValueError) as exc:
            raise InferenceProtocolError(
                f"Invalid resolved model specification: {exc}"
            ) from exc
        return cls(
            id=data["id"],
            process_token=data["process_token"],
            inference_token=data["inference_token"],
            model_spec=model_spec,
        )


@dataclass(frozen=True)
class UnloadModelRequest:
    """Unload the model identified by the inference token."""

    id: int
    process_token: str
    inference_token: str
    request_type: Literal["unload"] = field(default="unload", init=False)

    def __post_init__(self) -> None:
        if not self.inference_token:
            raise InferenceProtocolError("Inference token must not be empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_type": self.request_type,
            "id": self.id,
            "process_token": self.process_token,
            "inference_token": self.inference_token,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UnloadModelRequest:
        if data.get("request_type") != "unload":
            raise InferenceProtocolError(
                f"Initialization failed! {cls.__name__} expected request_type 'unload'. "
                f"Received request_type {data.get('request_type')!r}."
            )
        return cls(
            id=data["id"],
            process_token=data["process_token"],
            inference_token=data["inference_token"],
        )


@dataclass(frozen=True)
class InspectRequest:
    """Inspect the model loaded under the given inference token."""

    id: int
    process_token: str
    inference_token: str
    request_type: Literal["inspect"] = field(default="inspect", init=False)

    def __post_init__(self) -> None:
        if not self.inference_token:
            raise InferenceProtocolError("Inference token must not be empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_type": self.request_type,
            "id": self.id,
            "process_token": self.process_token,
            "inference_token": self.inference_token,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InspectRequest:
        if data.get("request_type") != "inspect":
            raise InferenceProtocolError("Expected an inspection request")
        return cls(data["id"], data["process_token"], data["inference_token"])


@dataclass(frozen=True)
class InferRequest:
    """Infer with the loaded session and return outputs in the session directory."""

    id: int
    process_token: str
    media: FileInput
    output_directory: str
    inference_token: str
    prompts: dict[str, Any] | None = None
    request_type: Literal["infer"] = field(default="infer", init=False)

    def __post_init__(self) -> None:
        if not self.inference_token:
            raise InferenceProtocolError("Inference token must not be empty")
        if not Path(self.output_directory).is_absolute():
            raise InferenceProtocolError("Inference output directory must be absolute")
        if self.prompts is not None and not isinstance(self.prompts, dict):
            raise InferenceProtocolError("Prompts must be an object or null")

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_type": self.request_type,
            "id": self.id,
            "process_token": self.process_token,
            "inference_token": self.inference_token,
            "media": self.media.to_dict(),
            "prompts": self.prompts,
            "output_directory": self.output_directory,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InferRequest:
        if data["request_type"] != "infer":
            raise InferenceProtocolError(
                f"Initialization failed! {cls.__name__} expected request_type 'infer'. Received request_type {data['request_type']!r}."
            )
        return cls(
            id=data["id"],
            process_token=data["process_token"],
            inference_token=data["inference_token"],
            media=FileInput.from_dict(data["media"]),
            prompts=data.get("prompts"),
            output_directory=data["output_directory"],
        )


@dataclass(frozen=True)
class ReadyResponse:
    """Sent after an inference worker has been initialized."""

    process_token: str
    protocol_version: int = PROTOCOL_VERSION
    response_type: Literal["ready"] = field(default="ready", init=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "response_type": self.response_type,
            "process_token": self.process_token,
            "protocol_version": self.protocol_version,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReadyResponse:
        if data["response_type"] != "ready":
            raise InferenceProtocolError(
                f"Initialization failed! {cls.__name__} expected response_type 'ready'. Received response_type {data['response_type']!r}."
            )
        return cls(data["process_token"], data["protocol_version"])


@dataclass(frozen=True)
class LoadResponse:
    """Indicates that the requested model is initialized and ready."""

    id: int
    process_token: str
    inference_token: str
    response_type: Literal["load_result"] = field(default="load_result", init=False)

    def __post_init__(self) -> None:
        if not self.inference_token:
            raise InferenceProtocolError("Inference token must not be empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            "response_type": self.response_type,
            "id": self.id,
            "process_token": self.process_token,
            "result": {"inference_token": self.inference_token},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LoadResponse:
        if data["response_type"] != "load_result":
            raise InferenceProtocolError(
                f"Initialization failed! {cls.__name__} expected response_type 'load_result'. Received response_type {data['response_type']!r}."
            )
        result = data["result"]
        return cls(
            id=data["id"],
            process_token=data["process_token"],
            inference_token=result["inference_token"],
        )


@dataclass(frozen=True)
class UnloadModelResponse:
    """Confirms teardown of the requested inference session."""

    id: int
    process_token: str
    inference_token: str
    response_type: Literal["unload_result"] = field(default="unload_result", init=False)

    def __post_init__(self) -> None:
        if not self.inference_token:
            raise InferenceProtocolError("Inference token must not be empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            "response_type": self.response_type,
            "id": self.id,
            "process_token": self.process_token,
            "result": {"inference_token": self.inference_token},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UnloadModelResponse:
        if data.get("response_type") != "unload_result":
            raise InferenceProtocolError(
                f"Initialization failed! {cls.__name__} expected response_type 'unload_result'. "
                f"Received response_type {data.get('response_type')!r}."
            )
        return cls(
            id=data["id"],
            process_token=data["process_token"],
            inference_token=data["result"]["inference_token"],
        )


@dataclass(frozen=True)
class InspectResponse:
    """Inspection metadata for a loaded inference session."""

    id: int
    process_token: str
    inference_token: str
    metadata: dict[str, Any]
    response_type: Literal["inspect_result"] = field(
        default="inspect_result", init=False
    )

    def __post_init__(self) -> None:
        if not self.inference_token:
            raise InferenceProtocolError("Inference token must not be empty")
        if not isinstance(self.metadata, dict):
            raise InferenceProtocolError("Inspection metadata must be an object")

    def to_dict(self) -> dict[str, Any]:
        return {
            "response_type": self.response_type,
            "id": self.id,
            "process_token": self.process_token,
            "result": {
                "inference_token": self.inference_token,
                "metadata": self.metadata,
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InspectResponse:
        if data.get("response_type") != "inspect_result":
            raise InferenceProtocolError("Expected an inspection response")
        result = data["result"]
        return cls(
            data["id"],
            data["process_token"],
            result["inference_token"],
            result["metadata"],
        )


@dataclass(frozen=True)
class InferResponse:
    """Completed inference, correlated with its request and inference token."""

    id: int
    process_token: str
    outputs: list[SharedInferenceOutput]
    inference_token: str
    response_type: Literal["infer_result"] = field(default="infer_result", init=False)

    def __post_init__(self) -> None:
        if not self.inference_token:
            raise InferenceProtocolError("Inference token must not be empty")
        names = [output.name for output in self.outputs]
        if any(not name for name in names) or len(names) != len(set(names)):
            raise InferenceProtocolError(
                "Inference response outputs must have unique names"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "response_type": self.response_type,
            "id": self.id,
            "process_token": self.process_token,
            "result": {
                "outputs": [output.to_dict() for output in self.outputs],
                "inference_token": self.inference_token,
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InferResponse:
        from visverity.inference.shared_inference_output import SharedInferenceOutput

        if data["response_type"] != "infer_result":
            raise InferenceProtocolError(
                f"Initialization failed! {cls.__name__} expected response_type 'infer_result'. Received response_type {data['response_type']!r}."
            )
        result = data["result"]
        return cls(
            id=data["id"],
            process_token=data["process_token"],
            outputs=[
                SharedInferenceOutput.from_dict(output) for output in result["outputs"]
            ],
            inference_token=result["inference_token"],
        )


@dataclass(frozen=True)
class ErrorResponse:
    """A failure; correlation fields may be absent when a request cannot be decoded."""

    error: str
    id: int | None = None
    process_token: str | None = None
    inference_token: str | None = None
    response_type: Literal["error"] = field(default="error", init=False)

    def __post_init__(self) -> None:
        if self.inference_token is not None and not self.inference_token:
            raise InferenceProtocolError("Inference token must not be empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            "response_type": self.response_type,
            "id": self.id,
            "process_token": self.process_token,
            "inference_token": self.inference_token,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ErrorResponse:
        if data["response_type"] != "error":
            raise InferenceProtocolError(
                f"Initialization failed! {cls.__name__} expected response_type 'error'. Received response_type {data['response_type']!r}."
            )
        return cls(
            error=data["error"],
            id=data.get("id"),
            process_token=data.get("process_token"),
            inference_token=data.get("inference_token"),
        )


InferenceRequest = LoadModelRequest | UnloadModelRequest | InspectRequest | InferRequest
InferenceResponse = (
    ReadyResponse
    | LoadResponse
    | UnloadModelResponse
    | InspectResponse
    | InferResponse
    | ErrorResponse
)


def request_from_dict(data: dict[str, Any]) -> InferenceRequest:
    request_type = data.get("request_type")
    if request_type == "load":
        return LoadModelRequest.from_dict(data)
    if request_type == "unload":
        return UnloadModelRequest.from_dict(data)
    if request_type == "inspect":
        return InspectRequest.from_dict(data)
    if request_type == "infer":
        return InferRequest.from_dict(data)
    raise InferenceProtocolError(
        f"Unsupported inference request type: {request_type!r}"
    )


def response_from_dict(data: dict[str, Any]) -> InferenceResponse:
    response_type = data.get("response_type")
    if response_type == "ready":
        return ReadyResponse.from_dict(data)
    if response_type == "load_result":
        return LoadResponse.from_dict(data)
    if response_type == "unload_result":
        return UnloadModelResponse.from_dict(data)
    if response_type == "inspect_result":
        return InspectResponse.from_dict(data)
    if response_type == "infer_result":
        return InferResponse.from_dict(data)
    if response_type == "error":
        return ErrorResponse.from_dict(data)
    raise InferenceProtocolError(
        f"Unsupported inference response type: {response_type!r}"
    )


class InferenceAdapter(Protocol):
    pass
