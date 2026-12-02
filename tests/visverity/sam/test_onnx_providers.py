from __future__ import annotations

import hashlib
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from visverity.app_support.runtime import onnx_runtime
from visverity.inference.inference_model_spec import ResolvedArtifact
from visverity.sam import onnx_backend, sam2_controller, sam3_controller


@pytest.mark.parametrize(
    ("platform", "available", "expected"),
    [
        (
            "darwin",
            ["CoreMLExecutionProvider", "CPUExecutionProvider"],
            ["CoreMLExecutionProvider", "CPUExecutionProvider"],
        ),
        ("darwin", ["CPUExecutionProvider"], ["CPUExecutionProvider"]),
        (
            "linux",
            [
                "CoreMLExecutionProvider",
                "CUDAExecutionProvider",
                "CPUExecutionProvider",
            ],
            ["CUDAExecutionProvider", "CPUExecutionProvider"],
        ),
        ("linux", [], ["CPUExecutionProvider"]),
    ],
)
def test_select_available_providers(monkeypatch, platform, available, expected) -> None:
    monkeypatch.setattr(onnx_runtime.sys, "platform", platform)
    ort = SimpleNamespace(get_available_providers=lambda: available)
    assert onnx_runtime.select_onnx_providers(ort) == expected


@pytest.fixture(params=["sam2", "sam3"])
def controller(request, monkeypatch, tmp_path):
    monkeypatch.setattr(
        onnx_runtime, "coreml_model_cache_dir", lambda: tmp_path / "coreml"
    )
    if request.param == "sam2":
        module = sam2_controller
        instance = module.SAM2Controller(
            "test", tmp_path / "encoder.onnx", tmp_path / "decoder.onnx"
        )
        paths = [instance.encoder_checkpoint_path, instance.decoder_checkpoint_path]
    else:
        module = sam3_controller
        monkeypatch.setattr(module, "SimpleTokenizer", Mock())
        paths = [
            tmp_path / name for name in ("image.onnx", "text.onnx", "decoder.onnx")
        ]
        instance = module.SAM3Controller(
            image_encoder_checkpoint_path=paths[0],
            image_encoder_data_path=None,
            language_encoder_checkpoint_path=paths[1],
            language_encoder_data_path=None,
            decoder_checkpoint_path=paths[2],
            decoder_data_path=None,
        )
        monkeypatch.setattr(instance, "_log_model_signatures", lambda: None)
    for path in paths:
        path.touch()
    return module, instance, paths


@pytest.mark.parametrize("coreml_available", [True, False])
def test_model_sessions_select_coreml_or_cpu(
    controller, monkeypatch, coreml_available
) -> None:
    module, instance, paths = controller
    available = ["CPUExecutionProvider"]
    if coreml_available:
        available.insert(0, "CoreMLExecutionProvider")
    create = Mock(
        side_effect=lambda path, providers: SimpleNamespace(
            get_providers=lambda: providers
        )
    )
    monkeypatch.setitem(
        sys.modules,
        "onnxruntime",
        SimpleNamespace(
            get_available_providers=lambda: available, InferenceSession=create
        ),
    )
    monkeypatch.setattr(onnx_runtime.sys, "platform", "darwin")
    preload = Mock(side_effect=AssertionError("CUDA preload is not needed"))
    monkeypatch.setattr(module, "preload_onnx_runtime_libraries", preload)

    assert instance.init_model()
    assert [call.args[0] for call in create.call_args_list] == [
        str(path) for path in paths
    ]
    for index, call in enumerate(create.call_args_list):
        configured = call.kwargs["providers"]
        assert [p[0] if isinstance(p, tuple) else p for p in configured] == available
        if coreml_available:
            assert configured[0][1]["ModelCacheDirectory"].startswith(
                str(paths[0].parent / "coreml")
            )
            assert configured[0][1]["EnableOnSubgraphs"] == "0"
            assert configured[0][1]["ModelFormat"] == "MLProgram"
            assert configured[0][1]["RequireStaticInputShapes"] == "1"
            expected_compute_units = (
                ("CPUAndGPU", "CPUOnly", "CPUAndGPU")[index]
                if module is sam3_controller
                else "CPUAndGPU"
            )
            assert configured[0][1]["MLComputeUnits"] == expected_compute_units
    preload.assert_not_called()


def test_incompatible_component_retries_cpu(controller, monkeypatch) -> None:
    module, instance, paths = controller
    calls = []

    def create(path, *, providers):
        calls.append((path, providers))
        names = [p[0] if isinstance(p, tuple) else p for p in providers]
        if path == str(paths[-1]) and "CoreMLExecutionProvider" in names:
            raise RuntimeError("unsupported model")
        return SimpleNamespace(get_providers=lambda: providers)

    monkeypatch.setitem(
        sys.modules,
        "onnxruntime",
        SimpleNamespace(
            get_available_providers=lambda: [
                "CoreMLExecutionProvider",
                "CPUExecutionProvider",
            ],
            InferenceSession=create,
        ),
    )
    monkeypatch.setattr(onnx_runtime.sys, "platform", "darwin")
    monkeypatch.setattr(module, "preload_onnx_runtime_libraries", Mock())

    assert instance.init_model()
    assert calls[-2][0] == str(paths[-1])
    assert calls[-2][1][0][0] == "CoreMLExecutionProvider"
    assert calls[-1] == (str(paths[-1]), ["CPUExecutionProvider"])


def test_failed_accelerator_and_cpu_report_both_errors(controller, monkeypatch) -> None:
    module, instance, _ = controller
    create = Mock(
        side_effect=[RuntimeError("accelerator failed"), RuntimeError("cpu failed")]
    )
    monkeypatch.setitem(
        sys.modules,
        "onnxruntime",
        SimpleNamespace(
            get_available_providers=lambda: [
                "CoreMLExecutionProvider",
                "CPUExecutionProvider",
            ],
            InferenceSession=create,
        ),
    )
    monkeypatch.setattr(onnx_runtime.sys, "platform", "darwin")
    monkeypatch.setattr(module, "preload_onnx_runtime_libraries", Mock())

    with pytest.raises(RuntimeError, match="accelerator failed.*cpu failed"):
        instance.init_model()
    assert instance.model is None


def test_cuda_preload_failure_retries_cpu(controller, monkeypatch) -> None:
    module, instance, paths = controller
    create = Mock(
        side_effect=lambda path, providers: SimpleNamespace(
            get_providers=lambda: providers
        )
    )
    monkeypatch.setitem(
        sys.modules,
        "onnxruntime",
        SimpleNamespace(
            get_available_providers=lambda: [
                "CUDAExecutionProvider",
                "CPUExecutionProvider",
            ],
            InferenceSession=create,
        ),
    )
    monkeypatch.setattr(onnx_runtime.sys, "platform", "linux")
    monkeypatch.setattr(
        module,
        "preload_onnx_runtime_libraries",
        Mock(side_effect=RuntimeError("CUDA unavailable")),
    )

    assert instance.init_model()
    assert create.call_count == len(paths)
    assert all(
        call.kwargs["providers"] == ["CPUExecutionProvider"]
        for call in create.call_args_list
    )


def test_cuda_preload_and_selection(controller, monkeypatch) -> None:
    module, instance, paths = controller
    create = Mock(
        side_effect=lambda path, providers: SimpleNamespace(
            get_providers=lambda: providers
        )
    )
    monkeypatch.setitem(
        sys.modules,
        "onnxruntime",
        SimpleNamespace(
            get_available_providers=lambda: [
                "CUDAExecutionProvider",
                "CPUExecutionProvider",
            ],
            InferenceSession=create,
        ),
    )
    monkeypatch.setattr(onnx_runtime.sys, "platform", "linux")
    preload = Mock()
    monkeypatch.setattr(module, "preload_onnx_runtime_libraries", preload)

    assert instance.init_model()
    assert preload.call_count == len(paths)
    assert all(
        call.kwargs["providers"] == ["CUDAExecutionProvider", "CPUExecutionProvider"]
        for call in create.call_args_list
    )


def test_sam2_probe_retries_cpu(monkeypatch, tmp_path) -> None:
    metadata = SimpleNamespace(
        producer_name="",
        graph_name="",
        domain="",
        description="",
        graph_description="",
        version=1,
        custom_metadata_map={},
    )
    session = SimpleNamespace(
        get_modelmeta=lambda: metadata,
        get_inputs=lambda: [],
        get_outputs=lambda: [],
        get_providers=lambda: ["CPUExecutionProvider"],
    )
    create = Mock(side_effect=[RuntimeError("unsupported model"), session])
    monkeypatch.setitem(
        sys.modules,
        "onnxruntime",
        SimpleNamespace(
            get_available_providers=lambda: [
                "CoreMLExecutionProvider",
                "CPUExecutionProvider",
            ],
            InferenceSession=create,
        ),
    )
    monkeypatch.setattr(onnx_runtime.sys, "platform", "darwin")

    monkeypatch.setattr(
        onnx_runtime, "coreml_model_cache_dir", lambda: tmp_path / "coreml"
    )
    (tmp_path / "m.onnx").touch()
    result = sam2_controller.SAM2Controller._probe_single_onnx_file(tmp_path / "m.onnx")
    assert create.call_count == 2
    assert result["providers"] == ["CPUExecutionProvider"]


def test_session_success_does_not_log_steps(monkeypatch, tmp_path, caplog) -> None:
    monkeypatch.setattr(onnx_runtime.sys, "platform", "darwin")
    monkeypatch.setattr(
        onnx_runtime, "coreml_model_cache_dir", lambda: tmp_path / "coreml"
    )
    checkpoint = tmp_path / "encoder.onnx"
    checkpoint.touch()
    create = Mock(return_value=object())
    with caplog.at_level("INFO", logger=onnx_runtime.__name__):
        onnx_runtime.create_onnx_session(
            SimpleNamespace(InferenceSession=create),
            checkpoint,
            ["CoreMLExecutionProvider", "CPUExecutionProvider"],
            label="SAM2 encoder",
        )

    assert not caplog.records


def test_session_failure_logs_traceback_and_preserves_exception(
    monkeypatch, tmp_path, caplog
) -> None:
    monkeypatch.setattr(onnx_runtime.sys, "platform", "linux")
    error = RuntimeError("CoreML compilation failed")
    with caplog.at_level("INFO", logger=onnx_runtime.__name__):
        with pytest.raises(RuntimeError) as raised:
            onnx_runtime.create_onnx_session(
                SimpleNamespace(InferenceSession=Mock(side_effect=error)),
                tmp_path / "encoder.onnx",
                ["CoreMLExecutionProvider", "CPUExecutionProvider"],
                label="SAM2 encoder",
            )

    assert raised.value is error
    failed = caplog.records[-1]
    assert failed.message == "ONNX session initialization failed"
    assert failed.exc_info[1] is error
    assert failed.fields["component"] == "SAM2 encoder"


def test_coreml_cache_reused_and_invalidated_for_model_and_external_weights(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(onnx_runtime.sys, "platform", "darwin")
    monkeypatch.setattr(
        onnx_runtime, "coreml_model_cache_dir", lambda: tmp_path / "coreml"
    )
    checkpoint = tmp_path / "image.onnx"
    data = tmp_path / "image.onnx.data"
    checkpoint.write_bytes(b"graph")
    data.write_bytes(b"weights")
    create = Mock(return_value=object())
    ort = SimpleNamespace(InferenceSession=create, __version__="test")

    def cache_path(
        coreml_model_format: onnx_runtime.CoreMLModelFormat = "NeuralNetwork",
        coreml_compute_units: onnx_runtime.CoreMLComputeUnits | None = None,
    ) -> Path:
        onnx_runtime.create_onnx_session(
            ort,
            checkpoint,
            ["CoreMLExecutionProvider", "CPUExecutionProvider"],
            label="SAM3 image encoder",
            external_data_path=data,
            coreml_model_format=coreml_model_format,
            coreml_compute_units=coreml_compute_units,
        )
        configured = create.call_args.kwargs["providers"]
        assert configured[1] == "CPUExecutionProvider"
        path = Path(configured[0][1]["ModelCacheDirectory"])
        assert path.is_dir()
        return path

    first = cache_path()
    assert cache_path() == first
    mlprogram_cache = cache_path("MLProgram")
    assert mlprogram_cache != first
    assert cache_path("MLProgram") == mlprogram_cache
    old_fingerprint = hashlib.sha256()
    old_fingerprint.update(f"test:{onnx_runtime.platform.machine()}".encode())
    old_fingerprint.update(b"\0ModelFormat=MLProgram")
    for path in (checkpoint, data):
        stat = path.stat()
        old_fingerprint.update(
            f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ctime_ns}".encode()
        )
    assert mlprogram_cache != tmp_path / "coreml" / old_fingerprint.hexdigest()
    cpu_gpu_cache = cache_path("MLProgram", "CPUAndGPU")
    assert cpu_gpu_cache != mlprogram_cache
    assert cache_path("MLProgram", "CPUAndGPU") == cpu_gpu_cache
    data.write_bytes(b"updated weights")
    second = cache_path()
    assert second != first
    checkpoint.write_bytes(b"updated graph")
    assert cache_path() != second


def test_coreml_default_format_reuses_legacy_cache(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(onnx_runtime.sys, "platform", "darwin")
    monkeypatch.setattr(onnx_runtime.platform, "machine", lambda: "test-machine")
    monkeypatch.setattr(
        onnx_runtime, "coreml_model_cache_dir", lambda: tmp_path / "coreml"
    )
    checkpoint = tmp_path / "model.onnx"
    checkpoint.write_bytes(b"graph")
    stat = checkpoint.stat()
    fingerprint = hashlib.sha256()
    fingerprint.update(b"test:test-machine")
    fingerprint.update(
        f"{checkpoint.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ctime_ns}".encode()
    )
    legacy_cache = tmp_path / "coreml" / fingerprint.hexdigest()
    legacy_cache.mkdir(parents=True)
    create = Mock(return_value=object())

    onnx_runtime.create_onnx_session(
        SimpleNamespace(InferenceSession=create, __version__="test"),
        checkpoint,
        ["CoreMLExecutionProvider", "CPUExecutionProvider"],
        label="model",
    )

    options = create.call_args.kwargs["providers"][0][1]
    assert options["ModelFormat"] == "NeuralNetwork"
    assert Path(options["ModelCacheDirectory"]) == legacy_cache


@pytest.mark.parametrize("architecture", ["sam2", "sam3"])
def test_coreml_first_load_checks_each_compiled_component(
    monkeypatch, tmp_path, architecture
) -> None:
    monkeypatch.setattr(onnx_runtime.sys, "platform", "darwin")
    monkeypatch.setattr(
        onnx_runtime, "coreml_model_cache_dir", lambda: tmp_path / "cache"
    )
    ort = SimpleNamespace(
        __version__="test",
        get_available_providers=lambda: [
            "CoreMLExecutionProvider",
            "CPUExecutionProvider",
        ],
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    components = (
        [("encoder", None, "CPUAndGPU"), ("decoder", None, "CPUAndGPU")]
        if architecture == "sam2"
        else [
            ("image_encoder", "image_encoder_data", "CPUAndGPU"),
            ("text_encoder", "text_encoder_data", "CPUOnly"),
            ("decoder", "decoder_data", "CPUAndGPU"),
        ]
    )
    paths = {}
    for component, companion, _ in components:
        for name in (component, companion):
            if name is not None:
                paths[name] = tmp_path / name
                paths[name].write_bytes(b"model")
    artifacts = [
        ResolvedArtifact(name, "data", str(path)) for name, path in paths.items()
    ]
    assert onnx_backend._coreml_first_load(architecture, artifacts)
    cache_dirs = []
    for component, companion, units in components:
        cache = onnx_runtime.coreml_cache_path(
            ort,
            paths[component],
            external_data_path=paths.get(companion),
            coreml_model_format="MLProgram",
            coreml_compute_units=units,
        )
        cache_dirs.append(cache)
        (
            cache
            / "ort-key"
            / "0_static_mlprogram"
            / "model"
            / "compiled_model.mlmodelc"
        ).mkdir(parents=True)
    assert not onnx_backend._coreml_first_load(architecture, artifacts)
    (cache_dirs[-1] / "ort-key" / "1_static_mlprogram").mkdir(parents=True)
    assert onnx_backend._coreml_first_load(architecture, artifacts)
    ort.get_available_providers = lambda: ["CPUExecutionProvider"]
    assert not onnx_backend._coreml_first_load(architecture, artifacts)
    monkeypatch.setattr(onnx_runtime.sys, "platform", "linux")
    assert not onnx_backend._coreml_first_load(architecture, artifacts)


def test_coreml_cache_failure_is_logged_and_propagated(
    monkeypatch, tmp_path, caplog
) -> None:
    monkeypatch.setattr(onnx_runtime.sys, "platform", "darwin")
    checkpoint = tmp_path / "encoder.onnx"
    checkpoint.touch()

    def fail():
        raise PermissionError("Cache directory not writable")

    monkeypatch.setattr(onnx_runtime, "coreml_model_cache_dir", fail)
    create = Mock()
    with pytest.raises(PermissionError, match="not writable"):
        onnx_runtime.create_onnx_session(
            SimpleNamespace(InferenceSession=create),
            checkpoint,
            ["CoreMLExecutionProvider"],
            label="SAM2 encoder",
        )
    create.assert_not_called()
    assert "Cache directory not writable" in caplog.text
