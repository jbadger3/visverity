from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from visverity.app_support.runtime import onnx_runtime
from visverity.sam import sam2_controller, sam3_controller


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
    create = Mock(side_effect=lambda path, providers: object())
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
    assert all(call.kwargs["providers"] == available for call in create.call_args_list)
    preload.assert_not_called()


def test_incompatible_component_retries_cpu(controller, monkeypatch) -> None:
    module, instance, paths = controller
    calls = []

    def create(path, *, providers):
        calls.append((path, providers))
        if path == str(paths[-1]) and "CoreMLExecutionProvider" in providers:
            raise RuntimeError("unsupported model")
        return object()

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
    assert calls[-2:] == [
        (str(paths[-1]), ["CoreMLExecutionProvider", "CPUExecutionProvider"]),
        (str(paths[-1]), ["CPUExecutionProvider"]),
    ]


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
    create = Mock(side_effect=lambda path, providers: object())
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
    create = Mock(side_effect=lambda path, providers: object())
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
        get_modelmeta=lambda: metadata, get_inputs=lambda: [], get_outputs=lambda: []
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

    result = sam2_controller.SAM2Controller._probe_single_onnx_file(tmp_path / "m.onnx")
    assert create.call_count == 2
    assert result["providers"] == ["CPUExecutionProvider"]
