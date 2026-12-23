from __future__ import annotations

from dataclasses import replace
import io
import json
import os
import subprocess
import sys
import threading
from unittest.mock import Mock

import numpy as np
import pytest

from visverity.inference.adapter import InferenceAdapter
from visverity.inference.inference_process_worker import InferenceProcessWorker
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
    ReadyResponse,
    WorkerRuntimeSpec,
    decode_message,
    encode_message,
    response_from_dict,
)
from visverity.inference.inference_model_spec import (
    ModelInputSpec,
    ResolvedArtifact,
    ResolvedArtifactBundle,
    ResolvedModelSpec,
)
from visverity.sam.sam_controller import SamController
from visverity.sam.sam_inference_adapter import SamInferenceAdapter


class Predictor(SamController):
    max_box_prompts = 1

    def __init__(self) -> None:
        self.model = None
        self.prompts = []
        self.closed = False
        self.path: str | None = None

    @property
    def current_image_path(self) -> str | None:
        return self.path

    def init_model(self):
        return True

    def clear_prompts(self):
        self.prompts.clear()

    def set_text_prompt(self, text):
        self.text = text

    def set_current_image(self, path):
        self.path = path

    def add_point_prompt(self, point, label):
        self.prompts.append((point, label))

    def add_box_prompt(self, box, label=None):
        self.prompts.append((box, label))

    def predict(self):
        return {"masks": np.ones((1, 2, 2), dtype=np.uint8), "scores": [0.8]}

    def extract_masks_from_prediction(self, prediction):
        return prediction["masks"], prediction["scores"]

    def get_prediction_outputs(self, prediction):
        return {
            "masks": np.asarray(prediction["masks"]),
            "scores": np.asarray(prediction["scores"], dtype=np.float32),
        }

    def teardown(self):
        self.closed = True


def test_sam_adapter_reports_inspection_is_unsupported() -> None:
    adapter: InferenceAdapter = SamInferenceAdapter(Predictor())

    with pytest.raises(NotImplementedError, match="inspection is not supported"):
        adapter.inspect()


def load_request(
    request_id: int,
    token: str,
    architecture_id: str,
    artifacts: dict[str, str],
    runtime: WorkerRuntimeSpec | None = None,
    inference_token: str | None = None,
    adapter_id: str = "onnxruntime",
) -> LoadModelRequest:
    return LoadModelRequest(
        id=request_id,
        process_token=token,
        inference_token=inference_token or f"inference-{request_id}",
        model_spec=ResolvedModelSpec(
            model_id="test-model",
            variant_id="default",
            architecture_id=architecture_id,
            adapter_id=adapter_id,
            resolved_artifacts=ResolvedArtifactBundle(
                "test-bundle",
                tuple(
                    ResolvedArtifact(artifact_id, artifact_id, path)
                    for artifact_id, path in artifacts.items()
                ),
            ),
            runtime=runtime or WorkerRuntimeSpec(),
        ),
    )


def test_worker_passes_serialized_input_spec_to_adapter_factory(tmp_path) -> None:
    request = load_request(
        1, "worker-token", "sam2", {"encoder": str(tmp_path / "encoder")}
    )
    input_spec = ModelInputSpec(height=640, width=480).with_clip_normalization()
    request = replace(
        request, model_spec=replace(request.model_spec, input_spec=input_spec)
    )
    factory = Mock(return_value=Mock())
    worker = InferenceProcessWorker(
        io.BytesIO(encode_message(request.to_dict())),
        io.BytesIO(),
        adapter_factory=factory,
    )

    worker.run()

    factory.assert_called_once_with(request.model_spec)
    factory.return_value.initialize.assert_called_once_with()


def test_pipe_is_read_in_background_and_unmanaged_eof_exits_normally() -> None:
    readers = []

    class InputStream(io.BytesIO):
        def readline(self, size: int = -1, /) -> bytes:
            readers.append(threading.current_thread().name)
            return super().readline(size)

    output = io.BytesIO()
    worker = InferenceProcessWorker(InputStream(), output)
    worker.run()
    assert readers == ["inference-control-reader"]
    assert (
        ReadyResponse.from_dict(decode_message(output.getvalue())).response_type
        == "ready"
    )
    assert worker._input_buffer.empty()


def test_input_read_error_propagates_from_run() -> None:
    class FailedInput(io.BytesIO):
        def readline(self, size: int = -1, /) -> bytes:
            raise OSError("pipe read failed")

    worker = InferenceProcessWorker(FailedInput(), io.BytesIO())
    with pytest.raises(OSError, match="pipe read failed"):
        worker.run()


@pytest.mark.parametrize("family", ["sam2", "sam3"])
@pytest.mark.parametrize("managed", [False, True])
def test_onnx_worker_passes_selected_runtime_to_native_controller(
    monkeypatch, tmp_path, family, managed
) -> None:
    from visverity.app_support import paths, pyenv
    from visverity.inference import inference_process_worker
    from visverity.sam import sam2_controller, sam3_controller

    runtime = tmp_path / "selected-runtime" if managed else None
    if runtime is not None:
        runtime.mkdir()
        (runtime / "packages").mkdir()
    else:
        monkeypatch.setattr(inference_process_worker.sys, "platform", "win32")
    artifact = tmp_path / "model.onnx"
    artifact.write_bytes(b"model")
    roles = (
        ("encoder", "decoder")
        if family == "sam2"
        else ("image_encoder", "text_encoder", "decoder")
    )
    imports = []
    monkeypatch.setattr(pyenv, "ensure_path_visible_to_python", imports.append)
    monkeypatch.setattr(
        paths,
        "get_runtime_profile_dir",
        lambda *args, **kwargs: pytest.fail("Must not use default runtime"),
    )
    constructor = Mock()
    monkeypatch.setattr(
        sam2_controller if family == "sam2" else sam3_controller,
        "SAM2Controller" if family == "sam2" else "SAM3Controller",
        constructor,
    )
    request = load_request(
        1,
        "worker-token",
        family,
        {role: str(artifact) for role in roles},
        WorkerRuntimeSpec(runtime_path=str(runtime) if runtime is not None else None),
    )
    adapter = inference_process_worker.build_adapter(request.model_spec)
    assert imports == ([runtime / "packages"] if runtime is not None else [])
    assert constructor.call_args.kwargs["runtime_path"] == runtime
    constructor.return_value.init_model.assert_not_called()
    adapter.initialize()
    constructor.return_value.init_model.assert_called_once_with()


def test_linux_onnx_worker_requires_selected_runtime(monkeypatch, tmp_path) -> None:
    from visverity.inference import inference_process_worker

    monkeypatch.setattr(inference_process_worker.sys, "platform", "linux")
    request = load_request(
        1, "worker-token", "sam2", {"encoder": str(tmp_path / "encoder")}
    )
    with pytest.raises(InferenceProtocolError, match="prepared runtime path"):
        inference_process_worker.build_adapter(request.model_spec)


@pytest.mark.parametrize("adapter_id", ["transformers", "unknown"])
def test_base_worker_rejects_other_adapters_before_runtime_setup(
    tmp_path, adapter_id
) -> None:
    from visverity.inference.inference_process_worker import build_adapter

    request = load_request(
        1,
        "worker-token",
        "sam2",
        {"encoder": str(tmp_path / "encoder")},
        WorkerRuntimeSpec(runtime_path=str(tmp_path / "missing-runtime")),
        adapter_id=adapter_id,
    )
    with pytest.raises(
        InferenceProtocolError, match=f"Unsupported adapter '{adapter_id}'"
    ):
        build_adapter(request.model_spec)


def test_onnx_worker_rejects_runtime_without_packages(tmp_path) -> None:
    from visverity.inference.inference_process_worker import build_adapter

    runtime = tmp_path / "runtime"
    runtime.mkdir()
    request = load_request(
        1,
        "worker-token",
        "sam2",
        {"encoder": str(tmp_path / "encoder")},
        WorkerRuntimeSpec(runtime_path=str(runtime)),
    )
    with pytest.raises(InferenceProtocolError, match="packages directory"):
        build_adapter(request.model_spec)


@pytest.mark.parametrize("relative", [False, True])
def test_onnx_worker_rejects_invalid_selected_runtime(tmp_path, relative) -> None:
    from visverity.inference.inference_process_worker import build_adapter

    runtime_path = "relative-runtime" if relative else str(tmp_path / "missing-runtime")
    if relative:
        with pytest.raises(
            InferenceProtocolError, match="Runtime path must be absolute"
        ):
            WorkerRuntimeSpec(runtime_path=runtime_path)
        return
    request = load_request(
        1,
        "worker-token",
        "sam2",
        {"encoder": str(tmp_path / "encoder")},
        WorkerRuntimeSpec(runtime_path=runtime_path),
    )
    with pytest.raises(InferenceProtocolError, match="existing absolute directory"):
        build_adapter(request.model_spec)


@pytest.mark.parametrize(
    "final_prompts, expected_prompts",
    [
        ({"points": [[3, 4, "neg"]]}, [((3, 4), "neg")]),
        (None, []),
    ],
)
def test_worker_load_infer_cleanup_and_complete_prompt_snapshots(
    tmp_path, final_prompts, expected_prompts
) -> None:
    path = tmp_path / "image.png"
    path.write_bytes(b"image")
    media = FileInput.from_path(path)
    controller = Predictor()
    runtime = WorkerRuntimeSpec()
    requests = [
        load_request(1, "one", "sam2", {"encoder": str(tmp_path / "encoder")}, runtime),
        InferRequest(
            id=2,
            process_token="one",
            media=media,
            prompts={"points": [[1, 2, "pos"]]},
            output_directory=str(tmp_path),
            inference_token="inference-1",
        ),
        InferRequest(
            id=3,
            process_token="one",
            media=media,
            prompts=final_prompts,
            output_directory=str(tmp_path),
            inference_token="inference-1",
        ),
    ]
    output = io.BytesIO()
    worker = InferenceProcessWorker(
        io.BytesIO(b"".join(encode_message(request.to_dict()) for request in requests)),
        output,
        adapter_factory=lambda _model_spec: SamInferenceAdapter(controller),
        process_token="one",
    )
    messages = []
    try:
        assert not list(tmp_path.glob("output-*.bin"))
        worker.run()
        messages = [
            response_from_dict(decode_message(line))
            for line in output.getvalue().splitlines()
        ]
        assert [message.response_type for message in messages] == [
            "ready",
            "load_result",
            "infer_result",
            "infer_result",
        ]
        assert controller.prompts == expected_prompts
        assert isinstance(messages[1], LoadResponse)
        assert isinstance(messages[2], InferResponse) and isinstance(
            messages[3], InferResponse
        )
        assert [output.name for output in messages[2].outputs] == ["masks", "scores"]
        assert np.array_equal(
            messages[2].outputs[0].read(messages[2].outputs[0].to_dict()),
            np.ones((1, 2, 2)),
        )
        assert np.array_equal(
            messages[2].outputs[1].read(messages[2].outputs[1].to_dict()),
            np.array([0.8], dtype=np.float32),
        )
        assert np.array_equal(
            messages[3].outputs[0].read(messages[3].outputs[0].to_dict()),
            np.ones((1, 2, 2)),
        )
        for message in messages:
            if isinstance(message, InferResponse):
                for output in message.outputs:
                    output.close()
        assert not list(tmp_path.glob("output-*.bin"))
        assert controller.closed
    finally:
        for message in messages:
            if isinstance(message, InferResponse):
                for output in message.outputs:
                    output.close()


def test_worker_round_trips_non_sam_adapter_outputs(tmp_path) -> None:
    image = tmp_path / "image.png"
    image.write_bytes(b"image")
    media = FileInput.from_path(image)
    load = load_request(1, "one", "detector", {"weights": str(tmp_path / "weights")})
    boxes = np.array([[1, 2, 3, 4]], dtype=np.float32)
    class_ids = np.array([3], dtype=np.int64)
    adapter = Mock(spec=["initialize", "predict", "teardown"])
    adapter.predict.return_value = {"boxes": boxes, "class_ids": class_ids}
    factory = Mock(return_value=adapter)
    worker = InferenceProcessWorker(
        io.BytesIO(),
        io.BytesIO(),
        adapter_factory=factory,
        process_token="one",
    )

    worker.handle(load)
    factory.assert_called_once_with(load.model_spec)
    adapter.initialize.assert_called_once_with()
    response = worker.handle(
        InferRequest(
            id=2,
            process_token="one",
            media=media,
            output_directory=str(tmp_path),
            inference_token=load.inference_token,
        )
    )
    assert isinstance(response, InferResponse)
    try:
        adapter.predict.assert_called_once_with(media, None)
        assert [output.name for output in response.outputs] == ["boxes", "class_ids"]
        for output, expected in zip(response.outputs, (boxes, class_ids), strict=True):
            actual = output.read(output.to_dict())
            np.testing.assert_array_equal(actual, expected)
            assert actual.dtype == expected.dtype
        worker.handle(UnloadModelRequest(3, "one", load.inference_token))
        adapter.teardown.assert_called_once_with()
    finally:
        for output in response.outputs:
            output.close()


def test_worker_traces_prediction_and_output_for_the_request(
    tmp_path, monkeypatch, caplog
) -> None:
    import logging

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    image = tmp_path / "private-image.png"
    image.write_bytes(b"image")
    load = load_request(1, "one", "detector", {"weights": str(tmp_path / "weights")})
    adapter = Mock(spec=["initialize", "predict", "teardown"])
    adapter.predict.return_value = {"masks": np.ones((1, 2, 2), dtype=np.uint8)}
    worker = InferenceProcessWorker(
        io.BytesIO(),
        io.BytesIO(),
        adapter_factory=lambda _: adapter,
        process_token="one",
    )
    worker.handle(load)
    response = worker.handle(
        InferRequest(
            id=2,
            process_token="one",
            media=FileInput.from_path(image),
            output_directory=str(tmp_path),
            inference_token=load.inference_token,
        )
    )
    try:
        fields = [
            record.fields
            for record in caplog.records
            if record.name == "visverity.performance"
        ]
        events = {entry["event"]: entry for entry in fields}
        assert events["worker.model_load"]["request_id"] == 1
        assert events["worker.predict"]["request_id"] == 2
        assert events["worker.output_write"]["request_id"] == 2
        assert events["worker.output_write"]["output_bytes"] == 4
        assert all(str(image) not in str(entry) for entry in fields)
    finally:
        for output in response.outputs:
            output.close()


def test_worker_inspection_is_session_scoped_and_returns_metadata(tmp_path) -> None:
    adapter = Mock(spec=["initialize", "inspect", "teardown"])
    adapter.inspect.return_value = {"inputs": [{"shape": [1, 3, 224, 224]}]}
    worker = InferenceProcessWorker(
        io.BytesIO(),
        io.BytesIO(),
        adapter_factory=lambda _: adapter,
        process_token="one",
    )
    load = load_request(1, "one", "classifier", {"model": str(tmp_path / "model.pt2")})
    worker.handle(load)

    with pytest.raises(InferenceProtocolError, match="token"):
        worker.handle(InspectRequest(2, "one", "wrong-token"))
    response = worker.handle(InspectRequest(3, "one", load.inference_token))

    assert isinstance(response, InspectResponse)
    assert response.metadata == adapter.inspect.return_value
    assert (
        response_from_dict(decode_message(encode_message(response.to_dict())))
        == response
    )
    adapter.inspect.assert_called_once_with()


def test_worker_requires_the_loaded_inference_token(tmp_path) -> None:
    controllers = []

    def create_adapter(_model_spec):
        controller = Predictor()
        controllers.append(controller)
        return SamInferenceAdapter(controller)

    worker = InferenceProcessWorker(
        io.BytesIO(),
        io.BytesIO(),
        adapter_factory=create_adapter,
        process_token="one",
    )
    first = load_request(
        1,
        "one",
        "sam2",
        {"encoder": str(tmp_path / "encoder")},
        inference_token="model-token-one",
    )
    loaded = worker.handle(first)
    assert isinstance(loaded, LoadResponse)
    assert loaded.inference_token == first.inference_token

    image = tmp_path / "image.png"
    image.write_bytes(b"image")
    stale_infer = InferRequest(
        id=2,
        process_token="one",
        inference_token="wrong-token",
        media=FileInput.from_path(image),
        output_directory=str(tmp_path),
    )
    with pytest.raises(
        InferenceProtocolError, match="does not match the loaded model token"
    ):
        worker.handle(stale_infer)

    with pytest.raises(InferenceProtocolError, match="loaded inference token"):
        worker.handle(UnloadModelRequest(3, "one", "wrong-token"))
    unloaded = worker.handle(UnloadModelRequest(4, "one", first.inference_token))
    assert isinstance(unloaded, UnloadModelResponse)
    assert unloaded.inference_token == first.inference_token
    assert controllers[0].closed
    assert worker._adapter is None
    assert worker._inference_token is None

    second = load_request(
        5,
        "one",
        "sam2",
        {"encoder": str(tmp_path / "encoder")},
        inference_token="model-token-two",
    )
    loaded = worker.handle(second)
    assert isinstance(loaded, LoadResponse)
    assert loaded.inference_token == second.inference_token
    with pytest.raises(
        InferenceProtocolError, match="does not match the loaded model token"
    ):
        worker.handle(stale_infer)
    controllers[1].teardown()
    worker._adapter = None


def test_worker_rejects_unsupported_backend_without_loading(tmp_path) -> None:
    request = LoadModelRequest(
        id=1,
        process_token="one",
        inference_token="torch-token",
        model_spec=ResolvedModelSpec(
            model_id="torch-model",
            variant_id="tiny",
            architecture_id="sam2",
            adapter_id="transformers",
            resolved_artifacts=ResolvedArtifactBundle(
                "torch-model",
                (ResolvedArtifact("snapshot", "snapshot", str(tmp_path)),),
            ),
            runtime=WorkerRuntimeSpec("torch", str(tmp_path), "cpu"),
        ),
    )
    output = io.BytesIO()
    InferenceProcessWorker(
        io.BytesIO(encode_message(request.to_dict())), output, process_token="one"
    ).run()
    messages = [decode_message(line) for line in output.getvalue().splitlines()]
    response = ErrorResponse.from_dict(messages[-1])
    assert "PyTorch" in response.error


@pytest.mark.parametrize("stage", ["construct", "initialize"])
@pytest.mark.parametrize(
    "error",
    [
        ModuleNotFoundError("No module named 'torch'"),
        OSError("Unable to load Torch native library"),
        RuntimeError("CUDA device is unavailable; choose CPU explicitly"),
    ],
)
def test_worker_reports_runtime_load_errors_with_context(
    tmp_path, stage, error
) -> None:
    class FailedPredictor(Predictor):
        def init_model(self):
            raise error

    controller = FailedPredictor()

    def factory(_model_spec):
        if stage == "construct":
            raise error
        return SamInferenceAdapter(controller)

    request = LoadModelRequest(
        id=1,
        process_token="one",
        inference_token="torch-token",
        model_spec=ResolvedModelSpec(
            model_id="test-torch",
            variant_id="tiny",
            architecture_id="sam2",
            adapter_id="transformers",
            resolved_artifacts=ResolvedArtifactBundle(
                "test-torch", (ResolvedArtifact("snapshot", "snapshot", str(tmp_path)),)
            ),
            runtime=WorkerRuntimeSpec("torch", str(tmp_path), "cuda"),
        ),
    )
    output = io.BytesIO()
    InferenceProcessWorker(
        io.BytesIO(encode_message(request.to_dict())),
        output,
        adapter_factory=factory,
        process_token="one",
    ).run()
    message = ErrorResponse.from_dict(
        decode_message(output.getvalue().splitlines()[-1])
    )
    assert message.id == 1 and message.process_token == "one"
    assert "test-torch" in message.error
    assert "cuda" in message.error
    assert str(tmp_path) in message.error
    assert type(error).__name__ in message.error
    assert str(error) in message.error
    assert controller.closed == (stage == "initialize")


def test_parent_pipe_close_stops_busy_worker_and_removes_session_files(
    tmp_path,
) -> None:
    session_directory = tmp_path / "session"
    session_directory.mkdir()
    (session_directory / ".owner").write_text("test-process", encoding="ascii")
    marker = session_directory / "masks.bin"
    marker.write_bytes(b"output")
    script = "\n".join(
        [
            "import sys, threading",
            "from visverity.inference import inference_process_worker as worker",
            "class Adapter:",
            "    def initialize(self):",
            "        print('BUSY', file=sys.stderr, flush=True)",
            "        threading.Event().wait()",
            "    def teardown(self): pass",
            "worker.build_adapter = lambda model_spec: Adapter()",
            "raise SystemExit(worker.main())",
        ]
    )
    environment = {
        **os.environ,
        "VISVERITY_INFERENCE_SESSION_DIR": str(session_directory),
        "VISVERITY_INFERENCE_PROCESS_TOKEN": "test-process",
    }
    process = subprocess.Popen(
        [sys.executable, "-u", "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment,
    )
    try:
        assert (
            ReadyResponse.from_dict(json.loads(process.stdout.readline())).response_type
            == "ready"
        )
        load_request = LoadModelRequest(
            id=1,
            process_token="test-process",
            inference_token="test-inference-token",
            model_spec=ResolvedModelSpec(
                model_id="test",
                variant_id="default",
                architecture_id="sam2",
                adapter_id="onnxruntime",
                resolved_artifacts=ResolvedArtifactBundle(
                    "test",
                    (
                        ResolvedArtifact(
                            "encoder", "encoder", str(tmp_path / "encoder")
                        ),
                    ),
                ),
                runtime=WorkerRuntimeSpec(),
            ),
        )
        process.stdin.write(encode_message(load_request.to_dict()))
        process.stdin.flush()
        for _ in range(10):
            if process.stderr.readline().strip() == b"BUSY":
                break
        else:
            pytest.fail("Worker did not enter initialization")
        process.stdin.close()
        process.wait(timeout=10)
        assert process.returncode == 0
        assert not session_directory.exists()
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)
        process.stdout.close()
        process.stderr.close()


@pytest.mark.parametrize("fails", [False, True])
def test_worker_main_logs_load_diagnostics_to_stderr_not_protocol(
    tmp_path, fails
) -> None:
    script = "\n".join(
        [
            "from visverity.inference import inference_process_worker as worker",
            "class Adapter:",
            "    def initialize(self):",
            "        raise RuntimeError('CoreML compilation failed')"
            if fails
            else "        pass",
            "    def teardown(self): pass",
            "raise SystemExit(worker.main(adapter_factory=lambda spec: Adapter()))",
        ]
    )
    environment = dict(os.environ)
    environment.pop("VISVERITY_INFERENCE_SESSION_DIR", None)
    environment.pop("VISVERITY_INFERENCE_PROCESS_TOKEN", None)
    request = load_request(1, "worker", "sam2", {"encoder": str(tmp_path / "encoder")})
    result = subprocess.run(
        [sys.executable, "-u", "-c", script],
        input=encode_message(request.to_dict()),
        capture_output=True,
        env=environment,
        timeout=10,
    )
    assert result.returncode == 0
    responses = [
        response_from_dict(decode_message(line)) for line in result.stdout.splitlines()
    ]
    assert isinstance(responses[0], ReadyResponse)
    assert isinstance(responses[1], ErrorResponse if fails else LoadResponse)
    events = [json.loads(line) for line in result.stderr.splitlines()]
    if fails:
        assert len(events) == 1
        assert events[0]["message"] == "Inference model load failed"
        assert events[0]["fields"]["model_id"] == "test-model"
        assert "CoreML compilation failed" in events[0]["exception"]
    else:
        assert not events


def test_parent_cleanup_rejects_mismatched_directory_owner(tmp_path) -> None:
    marker = tmp_path / ".owner"
    marker.write_text("actual-owner", encoding="ascii")
    with pytest.raises(InferenceProtocolError, match="ownership"):
        InferenceProcessWorker(
            io.BytesIO(),
            io.BytesIO(),
            session_directory=str(tmp_path),
            process_token="wrong-owner",
        )
    assert marker.read_text() == "actual-owner"
