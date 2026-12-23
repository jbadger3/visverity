from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from visverity.inference.protocol import (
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
    PROTOCOL_VERSION,
    ReadyResponse,
    WorkerRuntimeSpec,
    decode_message,
    encode_message,
)
from visverity.sam.sam_prompt_snapshot import SAMPromptSnapshot
from visverity.inference.inference_model_spec import (
    ModelInputSpec,
    ResolvedArtifact,
    ResolvedArtifactBundle,
    ResolvedModelSpec,
)


def test_control_message_round_trip() -> None:
    message = {"request_type": "health_check", "id": 1, "process_token": "process-1"}
    assert decode_message(encode_message(message)) == message


@pytest.mark.parametrize("raw", [b"[]", b'{"value":NaN}', b"\xff", b"not json"])
def test_invalid_control_messages(raw: bytes) -> None:
    with pytest.raises(InferenceProtocolError):
        decode_message(raw)


def test_file_input_contains_only_the_absolute_path(tmp_path) -> None:
    path = tmp_path / "image.png"
    path.write_bytes(b"contents")
    media = FileInput.from_path(path)
    assert FileInput.from_dict(media.to_dict()) == media
    assert media.to_dict() == {"path": str(path.resolve())}


@pytest.mark.parametrize("missing_field", ["path"])
def test_file_input_requires_serialized_fields(tmp_path, missing_field) -> None:
    data = {"path": str(tmp_path / "image.png")}
    del data[missing_field]
    with pytest.raises(KeyError, match=missing_field):
        FileInput.from_dict(data)


def test_load_request_requires_model_identity(tmp_path) -> None:
    with pytest.raises(InferenceProtocolError, match="model_id"):
        LoadModelRequest.from_dict(
            {
                "request_type": "load",
                "id": 1,
                "process_token": "test",
                "model_spec": {
                    "model_id": "",
                    "variant_id": "tiny",
                    "architecture_id": "sam2",
                    "adapter_id": "onnxruntime",
                    "resolved_artifacts": ResolvedArtifactBundle(
                        "bundle",
                        (
                            ResolvedArtifact(
                                "encoder", "encoder", str(tmp_path / "encoder")
                            ),
                        ),
                    ).to_dict(),
                    "runtime": WorkerRuntimeSpec().to_dict(),
                },
            }
        )


def test_resolved_artifact_bundle_normalizes_order(tmp_path) -> None:
    artifacts = ResolvedArtifactBundle(
        "bundle",
        (
            ResolvedArtifact("decoder", "decoder", str(tmp_path / "decoder")),
            ResolvedArtifact("encoder", "encoder", str(tmp_path / "encoder")),
        ),
    )
    assert [artifact.artifact_id for artifact in artifacts.artifacts] == [
        "decoder",
        "encoder",
    ]
    reversed_bundle = ResolvedArtifactBundle.from_dict(
        {
            "bundle_id": "bundle",
            "artifacts": [
                artifact.to_dict() for artifact in reversed(artifacts.artifacts)
            ],
        }
    )
    assert reversed_bundle == artifacts


def test_worker_runtime_rejects_unregistered_backend() -> None:
    with pytest.raises(InferenceProtocolError, match="backend"):
        WorkerRuntimeSpec.from_dict({"backend": "pytorch"})


@pytest.mark.parametrize(
    "points", [[[float("inf"), 2, "pos"]], [[True, 2, "pos"]], [[1, 2, "other"]]]
)
def test_sam_prompt_snapshot_rejects_invalid_points(points: list) -> None:
    with pytest.raises(InferenceProtocolError):
        SAMPromptSnapshot.from_dict({"points": points})


def test_sam_prompt_snapshot_validates_direct_construction() -> None:
    with pytest.raises(InferenceProtocolError, match="dimensions"):
        SAMPromptSnapshot(points=cast(Any, ((1.0, 2.0),)))
    with pytest.raises(InferenceProtocolError, match="text"):
        SAMPromptSnapshot(text=cast(Any, 1))


def test_complete_sam_prompt_snapshot() -> None:
    assert SAMPromptSnapshot.from_dict(
        {"points": [[1, 2, "pos"]]}
    ) == SAMPromptSnapshot(points=((1, 2, "pos"),))


def test_torch_runtime_requires_runtime_and_device(tmp_path) -> None:
    data = {"backend": "torch"}
    with pytest.raises(InferenceProtocolError, match="runtime path"):
        WorkerRuntimeSpec.from_dict(data)
    data["runtime_path"] = str(tmp_path)
    with pytest.raises(InferenceProtocolError, match="device"):
        WorkerRuntimeSpec.from_dict(data)
    data["device"] = "cpu"
    runtime = WorkerRuntimeSpec.from_dict(data)
    assert runtime.backend == "torch" and runtime.device == "cpu"
    assert WorkerRuntimeSpec.from_dict(runtime.to_dict()) == runtime


@pytest.fixture
def message_examples(tmp_path):
    from visverity.inference.shared_inference_output import SharedInferenceOutput

    model_id, variant_id, architecture_id = "sam2.1", "tiny", "sam2"
    artifacts = ResolvedArtifactBundle(
        "tiny-bundle",
        (ResolvedArtifact("snapshot", "snapshot", str(tmp_path / "snapshot")),),
    )
    media = FileInput(str(tmp_path / "image.png"))
    output = SharedInferenceOutput(directory=tmp_path, request_id=2, name="masks")
    score_output = SharedInferenceOutput(
        directory=tmp_path, request_id=2, name="scores"
    )
    masks = SharedInferenceOutput(
        path=output.path,
        token=output.token,
        request_id=2,
        shape=(1, 2, 2),
        dtype="uint8",
        name="masks",
    )
    scores = SharedInferenceOutput(
        path=score_output.path,
        token=score_output.token,
        request_id=2,
        shape=(1,),
        dtype="float32",
        name="scores",
    )
    prompts = {"points": {"domain_specific": [1, 2]}, "threshold": 0.5}
    return {
        "load": LoadModelRequest(
            id=1,
            process_token="process-1",
            inference_token="inference-1",
            model_spec=ResolvedModelSpec(
                model_id,
                variant_id,
                architecture_id,
                artifacts,
                WorkerRuntimeSpec(),
                "onnxruntime",
            ),
        ),
        "unload": UnloadModelRequest(
            id=3,
            process_token="process-1",
            inference_token="inference-1",
        ),
        "inspect": InspectRequest(
            id=4, process_token="process-1", inference_token="inference-1"
        ),
        "inspected": InspectResponse(
            id=4,
            process_token="process-1",
            inference_token="inference-1",
            metadata={"inputs": []},
        ),
        "infer": InferRequest(
            id=2,
            process_token="process-1",
            inference_token="inference-1",
            media=media,
            prompts=prompts,
            output_directory=str(tmp_path),
        ),
        "ready": ReadyResponse(process_token="process-1"),
        "loaded": LoadResponse(
            id=1,
            process_token="process-1",
            inference_token="inference-1",
        ),
        "unloaded": UnloadModelResponse(
            id=3,
            process_token="process-1",
            inference_token="inference-1",
        ),
        "inferred": InferResponse(
            id=2,
            process_token="process-1",
            inference_token="inference-1",
            outputs=[masks, scores],
        ),
        "error": ErrorResponse(
            error="Model failed to load", id=1, process_token="process-1"
        ),
        "uncorrelated_error": ErrorResponse(error="Invalid JSON"),
    }


@pytest.mark.parametrize(
    "name",
    [
        "load",
        "unload",
        "inspect",
        "inspected",
        "infer",
        "ready",
        "loaded",
        "unloaded",
        "inferred",
        "error",
        "uncorrelated_error",
    ],
)
def test_typed_message_round_trip_through_json(message_examples, name) -> None:
    message = message_examples[name]
    wire = decode_message(encode_message(message.to_dict()))
    restored = type(message).from_dict(wire)
    assert restored.to_dict() == wire
    assert restored.to_dict() == message.to_dict()
    assert "action" not in wire
    assert "type" not in wire
    assert "action_type" not in wire


def test_load_request_contains_model_and_separate_worker_runtime(
    message_examples,
) -> None:
    request = message_examples["load"]
    assert request.to_dict() == {
        "request_type": "load",
        "id": 1,
        "process_token": "process-1",
        "inference_token": "inference-1",
        "model_spec": {
            "model_id": "sam2.1",
            "variant_id": "tiny",
            "architecture_id": "sam2",
            "adapter_id": "onnxruntime",
            "resolved_artifacts": request.model_spec.resolved_artifacts.to_dict(),
            "runtime": {"backend": "onnx", "runtime_path": None, "device": None},
        },
    }


def test_load_request_contains_resolved_model_spec(tmp_path) -> None:
    request = LoadModelRequest(
        id=3,
        process_token="process-token",
        inference_token="inference-token",
        model_spec=ResolvedModelSpec(
            "sam2.1",
            "tiny",
            "sam2",
            ResolvedArtifactBundle(
                "tiny",
                (ResolvedArtifact("encoder", "encoder", str(tmp_path / "encoder")),),
            ),
            WorkerRuntimeSpec(),
            "onnxruntime",
        ),
    )
    round_tripped = LoadModelRequest.from_dict(
        decode_message(encode_message(request.to_dict()))
    )
    assert round_tripped == request
    assert request.model_spec.runtime.backend == "onnx"
    assert request.model_spec.resolved_artifacts.bundle_id == "tiny"
    assert set(request.to_dict()) == {
        "request_type",
        "id",
        "process_token",
        "inference_token",
        "model_spec",
    }


@pytest.mark.parametrize(
    "input_spec",
    [
        ModelInputSpec(
            height=640, width=480, resize="letterbox"
        ).with_clip_normalization(),
        ModelInputSpec(dtype="uint8", mean=None, std=None),
    ],
)
def test_load_request_preserves_input_spec_through_json(
    message_examples, input_spec
) -> None:
    request = message_examples["load"]
    request = replace(
        request, model_spec=replace(request.model_spec, input_spec=input_spec)
    )

    wire = decode_message(encode_message(request.to_dict()))
    assert wire["model_spec"]["input_spec"]["pad_value"] == list(input_spec.pad_value)
    assert LoadModelRequest.from_dict(wire) == request


def test_load_request_accepts_missing_or_null_input_spec(message_examples) -> None:
    request = message_examples["load"]
    data = request.to_dict()
    assert "input_spec" not in data["model_spec"]
    assert LoadModelRequest.from_dict(data) == request
    data["model_spec"]["input_spec"] = None
    assert LoadModelRequest.from_dict(data) == request


def test_load_request_rejects_invalid_input_spec(message_examples) -> None:
    data = message_examples["load"].to_dict()
    data["model_spec"]["input_spec"] = ModelInputSpec().to_dict()
    data["model_spec"]["input_spec"]["std"] = [1.0, 0.0, 1.0]
    with pytest.raises(InferenceProtocolError, match="std"):
        LoadModelRequest.from_dict(data)


def test_load_request_requires_adapter_id(message_examples) -> None:
    data = message_examples["load"].to_dict()
    del data["model_spec"]["adapter_id"]
    with pytest.raises(InferenceProtocolError, match="adapter_id"):
        LoadModelRequest.from_dict(data)


def test_unload_request_requires_an_inference_token(message_examples) -> None:
    data = message_examples["unload"].to_dict()
    del data["inference_token"]
    with pytest.raises(KeyError, match="inference_token"):
        UnloadModelRequest.from_dict(data)
        with pytest.raises(InferenceProtocolError, match="Inference token"):
            UnloadModelRequest(3, "process-1", "")


@pytest.mark.parametrize(
    "backend,device", [("onnx", None), ("torch", "cpu"), ("torch", "cuda")]
)
def test_worker_runtime_round_trip_is_independent_of_model(
    tmp_path, backend, device
) -> None:
    runtime = WorkerRuntimeSpec.from_dict(
        {
            "backend": backend,
            "runtime_path": str(tmp_path) if backend == "torch" else None,
            "device": device,
        }
    )
    assert (
        WorkerRuntimeSpec.from_dict(decode_message(encode_message(runtime.to_dict())))
        == runtime
    )
    assert set(runtime.to_dict()) == {"backend", "runtime_path", "device"}


@pytest.mark.parametrize(
    "data,reason",
    [
        ({"backend": "other"}, "backend"),
        ({"backend": "torch", "device": "cpu"}, "runtime path"),
        (
            {"backend": "torch", "runtime_path": "relative", "device": "cuda"},
            "[Rr]untime path",
        ),
    ],
)
def test_worker_runtime_rejects_unsupported_configuration(data, reason) -> None:
    with pytest.raises(InferenceProtocolError, match=reason):
        WorkerRuntimeSpec.from_dict(data)
    with pytest.raises(InferenceProtocolError, match=reason):
        WorkerRuntimeSpec(**data)


def test_torch_worker_runtime_requires_explicit_device(tmp_path) -> None:
    with pytest.raises(InferenceProtocolError, match="device"):
        WorkerRuntimeSpec.from_dict({"backend": "torch", "runtime_path": str(tmp_path)})


def test_multiple_model_sessions_share_one_worker_runtime(tmp_path) -> None:
    runtime = WorkerRuntimeSpec(
        backend="torch", runtime_path=str(tmp_path), device="cuda"
    )
    before = runtime.to_dict()
    first = LoadModelRequest(
        id=1,
        process_token="session-tiny",
        inference_token="inference-tiny",
        model_spec=ResolvedModelSpec(
            "sam2.1",
            "tiny",
            "sam2",
            ResolvedArtifactBundle(
                "tiny",
                (ResolvedArtifact("snapshot", "snapshot", str(tmp_path / "tiny")),),
            ),
            runtime,
            "transformers",
        ),
    )
    second = LoadModelRequest(
        id=2,
        process_token="session-small",
        inference_token="inference-small",
        model_spec=ResolvedModelSpec(
            "sam2.1",
            "small",
            "sam2",
            ResolvedArtifactBundle(
                "small",
                (ResolvedArtifact("snapshot", "snapshot", str(tmp_path / "small")),),
            ),
            runtime,
            "transformers",
        ),
    )
    assert first.process_token != second.process_token
    assert first.inference_token != second.inference_token
    assert first.model_spec.variant_id != second.model_spec.variant_id
    assert runtime.to_dict() == before
    assert (
        set(first.to_dict())
        == set(second.to_dict())
        == {"request_type", "id", "process_token", "inference_token", "model_spec"}
    )


def test_inference_request_preserves_prompt_and_output_directory(
    message_examples,
) -> None:
    request = message_examples["infer"]
    restored = InferRequest.from_dict(decode_message(encode_message(request.to_dict())))
    assert restored.prompts == request.prompts
    assert restored.output_directory == request.output_directory
    assert restored.media == request.media
    assert Path(restored.output_directory).is_absolute()


def test_inference_request_accepts_missing_or_null_prompts(message_examples) -> None:
    data = message_examples["infer"].to_dict()
    data.pop("prompts")
    request = InferRequest.from_dict(data)
    assert request.prompts is None
    assert InferRequest.from_dict(request.to_dict()).prompts is None


def test_inference_request_rejects_non_object_prompts(message_examples) -> None:
    data = message_examples["infer"].to_dict()
    data["prompts"] = ["not an object"]
    with pytest.raises(
        InferenceProtocolError, match="Prompts must be an object or null"
    ):
        InferRequest.from_dict(data)


def test_inference_result_preserves_completed_array_reference(message_examples) -> None:
    message = message_examples["inferred"]
    restored = InferResponse.from_dict(
        decode_message(encode_message(message.to_dict()))
    )
    assert [output.name for output in restored.outputs] == ["masks", "scores"]
    assert restored.outputs[0].shape == (1, 2, 2)
    assert restored.outputs[0].dtype == "uint8"
    assert restored.outputs[1].shape == (1,)
    assert restored.outputs[1].dtype == "float32"


def test_inference_response_rejects_duplicate_output_names(message_examples) -> None:
    response = message_examples["inferred"]
    duplicate = type(response.outputs[0]).from_dict(response.outputs[0].to_dict())
    with pytest.raises(InferenceProtocolError, match="unique names"):
        InferResponse(
            id=response.id,
            process_token=response.process_token,
            outputs=[response.outputs[0], duplicate],
            inference_token=response.inference_token,
        )


def test_ready_response_describes_worker_not_model_session() -> None:
    assert ReadyResponse(process_token="process-1").to_dict() == {
        "response_type": "ready",
        "process_token": "process-1",
        "protocol_version": PROTOCOL_VERSION,
    }


@pytest.mark.parametrize(
    "name,field",
    [
        ("load", "request_type"),
        ("unload", "request_type"),
        ("infer", "request_type"),
        ("ready", "response_type"),
        ("loaded", "response_type"),
        ("unloaded", "response_type"),
        ("inferred", "response_type"),
        ("error", "response_type"),
    ],
)
@pytest.mark.parametrize("supplied", ["unknown", None, 42])
def test_typed_message_rejects_wrong_discriminator(
    message_examples, name, field, supplied
) -> None:
    message = message_examples[name]
    wire = message.to_dict()
    expected = wire[field]
    wire[field] = supplied
    with pytest.raises(InferenceProtocolError) as caught:
        type(message).from_dict(wire)
    assert str(caught.value) == (
        f"Initialization failed! {type(message).__name__} expected {field} {expected!r}. "
        f"Received {field} {supplied!r}."
    )


@pytest.mark.parametrize(
    "name,response_type",
    [
        ("ready", "ready"),
        ("loaded", "load_result"),
        ("unloaded", "unload_result"),
        ("inferred", "infer_result"),
        ("error", "error"),
    ],
)
def test_response_type_identifies_response_without_action(
    message_examples, name, response_type
) -> None:
    response = message_examples[name]
    wire = response.to_dict()
    assert wire["response_type"] == response_type
    assert "action_type" not in wire
    assert "request_type" not in wire
    assert not hasattr(response, "action_type")


@pytest.mark.parametrize(
    "name", ["load", "unload", "infer", "loaded", "unloaded", "inferred"]
)
def test_correlated_message_requires_process_token(message_examples, name) -> None:
    message = message_examples[name]
    wire = message.to_dict()
    del wire["process_token"]
    with pytest.raises(KeyError, match="process_token"):
        type(message).from_dict(wire)


def test_uncorrelated_error_can_be_read_without_request_fields() -> None:
    assert ErrorResponse.from_dict(
        {"response_type": "error", "error": "Invalid JSON"}
    ) == ErrorResponse("Invalid JSON")


def test_empty_prompt_snapshot() -> None:
    assert SAMPromptSnapshot.from_dict({}) == SAMPromptSnapshot()
    assert SAMPromptSnapshot().to_dict() == {"points": [], "boxes": [], "text": ""}
