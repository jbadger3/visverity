from __future__ import annotations

from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import numpy as np
import pytest

from visverity.sam import sam_manager as sam_manager_module
from visverity.sam import onnx_backend as onnx_backend_module
from visverity.inference.protocol import WorkerRuntimeSpec
from visverity.inference.inference_service import InferenceClient, ModelSelection
from visverity.inference.inference_model_spec import (
    ResolvedArtifact,
    ResolvedArtifactBundle,
)
from visverity.sam.inference_process_sam_controller import InferenceProcessSamController
from visverity.sam.model_registry import MODEL_REGISTRY
from visverity.sam.backend_provider import SamBackendProvider
from visverity.sam.sam_manager import (
    SAM_MODELS_BY_SELECTION,
    SAMManager,
    SAM_MODEL_NO_SELECTION,
)
from visverity.inference.inference_model_spec import ModelVariantSpec
from visverity.state.app_state import AppState, app_state


@pytest.mark.parametrize("capacity", [0, -1])
def test_process_controller_rejects_nonpositive_box_capacity(capacity) -> None:
    with pytest.raises(ValueError, match="max_box_prompts must be positive"):
        InferenceProcessSamController(max_box_prompts=capacity)


def test_process_controller_rejects_synchronous_prediction_outputs() -> None:
    controller = InferenceProcessSamController(max_box_prompts=1)
    with pytest.raises(RuntimeError, match="submitted asynchronously"):
        controller.get_prediction_outputs({})


def _selection(
    model_id: str = "sam2.1", variant_id: str = "tiny", models=MODEL_REGISTRY
):
    model = next(spec for spec in models if spec.model_id == model_id)
    variant = next(item for item in model.variants if item.variant_id == variant_id)
    return model, variant


def _prepared_payload(
    variant: ModelVariantSpec,
    artifact_paths: dict[str, str],
    *,
    runtime_path: str | None = None,
    device: str | None = None,
) -> dict[str, Any]:
    bundle = variant.artifact_bundle
    resolved_artifacts = ResolvedArtifactBundle(
        bundle.bundle_id,
        tuple(
            ResolvedArtifact(
                artifact.artifact_id,
                artifact.role,
                artifact_paths[artifact.artifact_id],
            )
            for artifact in bundle.files
            if artifact.artifact_id in artifact_paths
        ),
    )
    return {
        "resolved_artifacts": resolved_artifacts,
        "runtime_spec": WorkerRuntimeSpec(
            backend=cast(Any, variant.backend_id),
            runtime_path=runtime_path,
            device=cast(Any, device),
        ),
        "canceled": False,
    }


def _register_test_provider(manager: SAMManager, max_box_prompts: int = 1) -> None:
    def prepare_worker(spec, variant):
        return Mock()

    manager.register_backend_provider(
        "onnx",
        SamBackendProvider(
            models=tuple(MODEL_REGISTRY),
            prepare_worker=prepare_worker,
            create_proxy=lambda spec: InferenceProcessSamController(
                max_box_prompts=max_box_prompts
            ),
        ),
    )


def _capture_runtime_jobs(manager: SAMManager) -> dict[str, Any]:
    callbacks: dict[str, Any] = {}

    def submit(**kwargs):
        callbacks.update(kwargs)
        return "test-load"

    manager._runtime_jobs = cast(
        Any, SimpleNamespace(submit_worker_with_progress=submit, cancel_job=Mock())
    )
    return callbacks


@pytest.mark.parametrize("obsolete_flag", [None, "0", "1"])
def test_process_inference_is_default_regardless_of_obsolete_flag(
    monkeypatch, obsolete_flag
) -> None:

    if obsolete_flag is None:
        monkeypatch.delenv("VISVERITY_INFERENCE_PROCESS", raising=False)
    else:
        monkeypatch.setenv("VISVERITY_INFERENCE_PROCESS", obsolete_flag)
    manager = SAMManager(app_state)
    try:
        assert isinstance(manager._inference_client, InferenceClient)
        assert not manager._inference_service.shutdown_pending
    finally:
        manager.shutdown()


def test_sam_uses_a_client_from_the_injected_service() -> None:
    from visverity.inference.inference_service import InferenceService

    service = InferenceService()
    manager = SAMManager(AppState(), inference_service=service)
    try:
        assert manager._inference_client.parent() is service
        assert service.process_manager.parent() is service
    finally:
        manager.shutdown()


def test_builtin_onnx_specs_retain_backend_and_size_labels() -> None:
    assert all(
        variant.backend_id == "onnx"
        for model in MODEL_REGISTRY
        for variant in model.variants
    )
    assert all(
        "MB" in (variant.display_name or "") or "GB" in (variant.display_name or "")
        for model in MODEL_REGISTRY
        for variant in model.variants
    )


def test_builtin_catalog_uses_family_and_variant_identity() -> None:
    sam2_spec = next(spec for spec in MODEL_REGISTRY if spec.architecture_id == "sam2")
    assert sam2_spec.model_id == "sam2.1"
    assert {variant.variant_id for variant in sam2_spec.variants} == {
        "tiny",
        "small",
        "base-plus",
        "large",
    }
    assert len(
        {
            (spec.model_id, variant.variant_id, variant.backend_id)
            for spec in MODEL_REGISTRY
            for variant in spec.variants
        }
    ) == sum(len(spec.variants) for spec in MODEL_REGISTRY)


@pytest.mark.parametrize(
    "architecture_id,capacity", [("sam2", 1), ("sam3", 20), ("sam3", 7)]
)
def test_onnx_provider_reuses_cached_artifacts_and_builds_session(
    monkeypatch, tmp_path, architecture_id, capacity
) -> None:
    provider = onnx_backend_module.create_onnx_backend()
    model_spec = next(
        spec for spec in MODEL_REGISTRY if spec.architecture_id == architecture_id
    )
    variant_spec = model_spec.variants[0]
    controller_type = (
        onnx_backend_module.SAM2Controller
        if architecture_id == "sam2"
        else onnx_backend_module.SAM3Controller
    )
    monkeypatch.setattr(controller_type, "max_box_prompts", capacity)
    monkeypatch.setattr(
        controller_type,
        "__init__",
        lambda *args, **kwargs: pytest.fail(
            "Proxy creation must not construct a model"
        ),
    )
    proxy = provider.create_proxy(model_spec)
    assert proxy.max_box_prompts == capacity
    assert proxy.model is None
    artifact_bundle = variant_spec.artifact_bundle
    checkpoint_dir = tmp_path / "checkpoints"
    checkpoint_dir.mkdir()
    for artifact in artifact_bundle.files:
        filename = artifact.filename
        (checkpoint_dir / filename).write_bytes(b"cached")

    runtime_path = tmp_path / "runtime"
    runtime_path.mkdir()
    monkeypatch.setattr(
        onnx_backend_module.paths,
        "model_checkpoints_dir",
        lambda _family: checkpoint_dir,
    )
    monkeypatch.setattr(
        onnx_backend_module, "prepare_onnx_runtime", lambda **_kwargs: runtime_path
    )

    worker = provider.prepare_worker(model_spec, variant_spec)
    results = []
    worker.finished.connect(results.append)
    worker.run()

    assert len(results) == 1
    payload = results[0]
    assert "max_box_prompts" not in payload
    resolved_artifacts = payload["resolved_artifacts"]
    runtime_spec = payload["runtime_spec"]
    assert all(
        Path(artifact.local_path).is_file() for artifact in resolved_artifacts.artifacts
    )
    assert runtime_spec.backend == "onnx"
    assert runtime_spec.runtime_path == str(runtime_path)
    encoder_file = next(
        artifact for artifact in artifact_bundle.files if artifact.role == "encoder"
    )
    assert next(
        artifact.local_path
        for artifact in resolved_artifacts.artifacts
        if artifact.artifact_id == encoder_file.artifact_id
    ) == str((checkpoint_dir / encoder_file.filename).resolve())


def test_onnx_proxy_factory_rejects_unsupported_architecture() -> None:
    provider = onnx_backend_module.create_onnx_backend()
    model_spec = replace(MODEL_REGISTRY[0], architecture_id="unsupported")

    with pytest.raises(ValueError, match="Unsupported ONNX SAM architecture"):
        provider.create_proxy(model_spec)


def test_model_lookup_uses_id_even_when_display_label_changes() -> None:
    manager = SAMManager(AppState())
    original = MODEL_REGISTRY[0]
    original_variant = original.variants[0]
    renamed = replace(original, display_name="A new model label")
    try:
        manager._model_specs = (renamed,)
        assert (
            manager.get_model_spec(original.model_id, original_variant.variant_id)
            is renamed
        )
        assert manager.get_model_spec(original.display_name) is None
        assert manager.get_model_spec(renamed.display_name) is None
        assert manager.model_options == (
            (SAM_MODEL_NO_SELECTION, ""),
            *((original.model_id, variant.variant_id) for variant in renamed.variants),
        )
    finally:
        manager.shutdown()


def test_restoring_model_state_does_not_load_model(qapp, monkeypatch) -> None:
    from PySide6.QtWidgets import QMainWindow

    state = AppState()
    window = QMainWindow()
    manager = SAMManager(state, window)
    monkeypatch.setattr(
        manager,
        "select_model",
        lambda *args: pytest.fail("State restoration must not load a model"),
    )
    try:
        model, variant = _selection()
        state.sam.sam_model_id = model.model_id
        state.sam.sam_variant_id = variant.variant_id
        assert not manager.is_loading()
        assert not manager._inference_service.shutdown_pending
    finally:
        manager.shutdown()
        window.deleteLater()


def test_first_use_loads_selected_id_instead_of_reusing_a_different_model(
    monkeypatch,
) -> None:
    state = AppState()
    manager = SAMManager(state)
    model, variant = next(
        (spec, item)
        for spec in MODEL_REGISTRY
        for item in spec.variants
        if spec.architecture_id == "sam3"
    )
    previous_model, previous_variant = _selection()
    state.sam.sam_model_id = model.model_id
    state.sam.sam_variant_id = variant.variant_id
    manager._current_controller = SimpleNamespace(model=object(), teardown=Mock())
    manager._loaded_model_id = previous_model.model_id
    manager._loaded_variant_id = previous_variant.variant_id
    selected = []
    monkeypatch.setattr(
        manager,
        "select_model",
        lambda window, model_id, variant_id: (
            selected.append((model_id, variant_id)) or True
        ),
    )
    try:
        assert manager.ensure_selected_model_ready(object())
        assert selected == [(model.model_id, variant.variant_id)]
    finally:
        manager.shutdown()


def test_provider_registration_keeps_restored_selection() -> None:
    state = AppState()
    model, variant = _selection()
    torch_model = replace(model, variants=(replace(variant, backend_id="torch"),))
    state.sam.sam_model_id = torch_model.model_id
    state.sam.sam_variant_id = variant.variant_id
    manager = SAMManager(state)
    try:
        manager.register_backend_provider(
            "torch",
            SamBackendProvider(
                models=(torch_model,),
                prepare_worker=Mock(),
                create_proxy=Mock(),
            ),
        )
        manager.set_backend("torch", preserve_selection=True)
        assert state.sam.sam_model_id == torch_model.model_id
        assert (
            manager.get_model_spec(torch_model.model_id, variant.variant_id)
            is torch_model
        )
        assert not manager.is_loading()
        assert not manager._inference_service.shutdown_pending
    finally:
        manager.shutdown()


def test_backend_switch_drops_loaded_controller_with_same_model_id() -> None:
    state = AppState()
    onnx_spec, onnx_variant = _selection()
    torch_spec = replace(
        onnx_spec,
        variants=(replace(onnx_variant, backend_id="torch"),),
    )
    manager = SAMManager(state)
    controller = SimpleNamespace(model=object(), teardown=Mock())
    try:
        manager.register_backend_provider(
            "torch",
            SamBackendProvider(
                models=(torch_spec,),
                prepare_worker=Mock(),
                create_proxy=Mock(),
            ),
        )
        state.sam.sam_model_id = onnx_spec.model_id
        state.sam.sam_variant_id = onnx_variant.variant_id
        manager._current_controller = controller
        manager._loaded_model_id = onnx_spec.model_id
        manager._loaded_variant_id = onnx_variant.variant_id
        manager.set_backend("torch")
        assert (
            manager.get_model_spec(onnx_spec.model_id, onnx_variant.variant_id)
            is torch_spec
        )
        assert state.sam.sam_model_id == SAM_MODEL_NO_SELECTION
        assert manager._current_controller is None
        assert manager._loaded_model_id is None
        assert not manager._is_model_already_loaded(torch_spec, torch_spec.variants[0])
        controller.teardown.assert_called_once()
        assert not manager._inference_service.shutdown_pending
    finally:
        manager.shutdown()


def test_coerce_sam_score_filters_invalid_values() -> None:
    assert SAMManager._coerce_sam_score(0.5) == 0.5
    assert SAMManager._coerce_sam_score("1.25") == 1.25
    assert SAMManager._coerce_sam_score(float("nan")) is None
    assert SAMManager._coerce_sam_score(True) is None


def test_select_no_model_clears_runtime_selection() -> None:
    model, variant = _selection()
    app_state.sam.sam_model_id = model.model_id
    app_state.sam.sam_variant_id = variant.variant_id
    manager = SAMManager(app_state)
    manager._current_controller = SimpleNamespace(model=object())
    manager._is_loading = True

    assert manager._select_no_model() is True
    assert manager._current_controller is None
    assert manager._is_loading is False
    assert app_state.sam.sam_model_id == SAM_MODEL_NO_SELECTION


def test_is_model_already_loaded_validates_controller_and_paths(monkeypatch) -> None:
    manager = SAMManager(app_state)

    model_spec, variant_spec = _selection()
    manager._current_controller = SimpleNamespace(model=object())
    manager._loaded_model_id = model_spec.model_id
    manager._loaded_variant_id = variant_spec.variant_id

    assert manager._is_model_already_loaded(model_spec, variant_spec) is True
    assert (
        manager._is_model_already_loaded(
            model_spec, replace(variant_spec, backend_id="torch")
        )
        is False
    )

    manager._loaded_model_id = "other-model"
    assert manager._is_model_already_loaded(model_spec, variant_spec) is False


def test_ensure_selected_model_ready_warns_when_no_model_selected(monkeypatch) -> None:
    manager = SAMManager(app_state)
    app_state.sam.sam_model_id = SAM_MODEL_NO_SELECTION

    calls: list[tuple[str, str]] = []

    def _fake_information(_window: object, title: str, message: str) -> None:
        calls.append((title, message))

    monkeypatch.setattr(
        sam_manager_module.QMessageBox, "information", _fake_information
    )

    fake_window = object()
    assert manager.ensure_selected_model_ready(fake_window) is False
    assert calls and calls[0][0] == "SAM"
    assert "Select a SAM model" in calls[0][1]


@pytest.mark.parametrize("capacity", [1, 7, 20])
def test_select_model_uses_provider_for_preparation_and_session(
    monkeypatch, capacity
) -> None:
    manager = SAMManager(app_state)
    callbacks = _capture_runtime_jobs(manager)
    _register_test_provider(manager, max_box_prompts=capacity)
    model_spec, variant_spec = _selection()
    load_specs = []
    loading_events: list[str] = []
    manager.model_loading.connect(
        lambda model_id, variant_id: loading_events.append((model_id, variant_id))
    )

    monkeypatch.setattr(
        manager, "_ensure_license_accepted", lambda _window, _spec: True
    )
    monkeypatch.setattr(manager, "_is_model_already_loaded", lambda *_args: False)
    monkeypatch.setattr(
        manager._inference_client,
        "select_model",
        lambda *args, **kwargs: load_specs.append(args) or ModelSelection("loading"),
    )

    fake_window = object()
    assert (
        manager.select_model(fake_window, model_spec.model_id, variant_spec.variant_id)
        is True
    )

    assert manager._is_loading is True
    assert app_state.sam.sam_model_id == model_spec.model_id
    assert loading_events == [(model_spec.model_id, variant_spec.variant_id)]
    assert callbacks["window"] is fake_window
    assert isinstance(callbacks["worker"], Mock)
    callbacks["on_finished"](
        _prepared_payload(
            variant_spec,
            {
                "encoder": "/tmp/model.encoder.onnx",
                "decoder": "/tmp/model.decoder.onnx",
            },
            runtime_path="/tmp/onnx-runtime",
        )
    )
    assert len(load_specs) == 1
    assert manager._process_loading is not None
    assert manager._process_loading[1].max_box_prompts == capacity
    (resolved_model_spec,) = load_specs[0]
    assert (
        resolved_model_spec.model_id,
        resolved_model_spec.variant_id,
        resolved_model_spec.architecture_id,
    ) == (model_spec.model_id, variant_spec.variant_id, model_spec.architecture_id)
    assert (
        next(
            artifact.local_path
            for artifact in resolved_model_spec.resolved_artifacts.artifacts
            if artifact.artifact_id == "encoder"
        )
        == "/tmp/model.encoder.onnx"
    )
    assert resolved_model_spec.runtime.backend == "onnx"
    assert resolved_model_spec.runtime.runtime_path == "/tmp/onnx-runtime"


@pytest.mark.parametrize(
    "answer, accepted",
    [
        (sam_manager_module.QMessageBox.StandardButton.No, False),
        (sam_manager_module.QMessageBox.StandardButton.Yes, True),
    ],
)
def test_model_change_during_inference_requires_confirmation(
    monkeypatch, answer, accepted
) -> None:
    manager = SAMManager(app_state)
    callbacks = _capture_runtime_jobs(manager)
    _register_test_provider(manager)
    model_spec, variant_spec = _selection()
    monkeypatch.setattr(
        InferenceClient, "has_inference_work", property(lambda client: True)
    )
    questions = []
    monkeypatch.setattr(manager, "_ensure_license_accepted", lambda *_args: True)
    monkeypatch.setattr(manager, "_is_model_already_loaded", lambda *_args: False)
    monkeypatch.setattr(
        sam_manager_module.QMessageBox,
        "question",
        lambda *args: questions.append(args) or answer,
    )

    result = manager.select_model(
        object(), model_spec.model_id, variant_spec.variant_id
    )

    assert result is accepted
    assert len(questions) == 1
    assert bool(callbacks) is accepted


def test_provider_preparation_failure_resets_loading_state(monkeypatch) -> None:
    manager = SAMManager(app_state)
    callbacks = _capture_runtime_jobs(manager)
    _register_test_provider(manager)
    errors = []

    monkeypatch.setattr(
        manager, "_ensure_license_accepted", lambda _window, _spec: True
    )
    monkeypatch.setattr(manager, "_is_model_already_loaded", lambda *_args: False)
    monkeypatch.setattr(
        sam_manager_module.QMessageBox, "critical", lambda *args: errors.append(args)
    )

    model, variant = _selection()
    assert manager.select_model(object(), model.model_id, variant.variant_id) is True
    callbacks["on_failed"]("download failed")
    assert manager._is_loading is False
    assert manager._current_controller is None
    assert errors and "download failed" in errors[0][-1]


def test_build_controller_creates_sam3_process_proxy_without_data_companions(
    tmp_path,
) -> None:
    _manager = SAMManager(app_state)

    sam3_spec = next(spec for spec in MODEL_REGISTRY if spec.architecture_id == "sam3")
    sam3_variant = sam3_spec.variants[0]

    config_path = tmp_path / "config.yaml"
    image_encoder_path = tmp_path / "sam3_image_encoder_mixed.onnx"
    text_encoder_path = tmp_path / "sam3_text_encoder_mixed.onnx"
    decoder_path = tmp_path / "sam3_decoder_mixed.onnx"

    config_path.write_text("model: sam3\n", encoding="utf-8")
    image_encoder_path.write_bytes(b"onnx")
    text_encoder_path.write_bytes(b"onnx")
    decoder_path.write_bytes(b"onnx")

    prepared = _prepared_payload(
        sam3_variant,
        {
            "config": str(config_path.resolve()),
            "image_encoder": str(image_encoder_path.resolve()),
            "text_encoder": str(text_encoder_path.resolve()),
            "decoder": str(decoder_path.resolve()),
        },
    )
    resolved_artifacts = prepared["resolved_artifacts"]
    controller = InferenceProcessSamController(max_box_prompts=20)

    assert isinstance(controller, InferenceProcessSamController)
    assert controller.max_box_prompts == 20
    assert {artifact.artifact_id for artifact in resolved_artifacts.artifacts} == {
        "image_encoder",
        "text_encoder",
        "decoder",
    }


@pytest.mark.parametrize("with_point", [False, True])
def test_on_prompt_changed_submits_current_snapshot_asynchronously(
    monkeypatch, tmp_path, with_point
) -> None:
    image_path = tmp_path / "image.png"
    image_path.write_bytes(b"not-a-real-png")
    state = AppState()
    state.selection.selected_image_path = image_path
    state.sam.sam_prompt = "foreground tree"
    previous_masks = np.ones((1, 2, 2), dtype=np.uint8)
    state.sam.sam_current_masks = previous_masks
    manager = SAMManager(state)
    controller = InferenceProcessSamController(max_box_prompts=1)
    controller.model = True
    if with_point:
        controller.add_point_prompt((10.0, 20.0), "pos")
        state.sam.sam_point_prompts = [(10.0, 20.0, "pos")]
    manager._current_controller = controller
    requests = []
    monkeypatch.setattr(
        manager._inference_client,
        "predict",
        lambda media, prompts: requests.append((media, prompts)) or 42,
    )
    manager.on_prompt_changed("foreground tree")

    assert len(requests) == 1
    media, snapshot = requests[0]
    assert media.path == str(image_path.resolve())
    assert snapshot == {
        "text": "foreground tree",
        "points": [[10.0, 20.0, "pos"]] if with_point else [],
        "boxes": [],
    }
    assert manager._process_request_id == 42
    assert state.sam.sam_current_masks is previous_masks
    result = {
        "masks": np.array([[[0, 1], [0, 0]]], dtype=np.uint8),
        "scores": np.array([0.7], dtype=np.float32),
    }
    manager._on_process_result(42, result)
    np.testing.assert_array_equal(state.sam.sam_current_masks, result["masks"])
    assert state.sam.sam_current_scores == pytest.approx([0.7])
    manager.shutdown()


def test_process_submission_failure_is_reported(monkeypatch, tmp_path, caplog) -> None:
    state = AppState()
    image = tmp_path / "image.png"
    image.write_bytes(b"input")
    state.selection.selected_image_path = image
    manager = SAMManager(state)
    controller = InferenceProcessSamController(max_box_prompts=1)
    errors = []

    def fail(_media, _prompts):
        raise RuntimeError("Inference submission failed")

    monkeypatch.setattr(manager._inference_client, "predict", fail)
    monkeypatch.setattr(
        sam_manager_module.QMessageBox,
        "critical",
        lambda _parent, title, message: errors.append((title, message)),
    )
    manager._submit_prediction_with_current_state(controller, error_context="test")
    assert errors == [("SAM Inference Error", "Inference submission failed")]
    assert "Inference submission failed" in caplog.text
    manager.shutdown()


@pytest.mark.parametrize(
    "terminal",
    [
        "result",
        "invalid_result",
        "failure",
        "cancelled",
        "image_changed",
        "clear_prompts",
        "session_lost",
        "session_failed",
        "deselect",
        "shutdown",
    ],
)
def test_inference_spinner_tracks_request_lifecycle(
    monkeypatch, tmp_path, qapp, terminal
) -> None:
    from PySide6.QtWidgets import QMainWindow, QMessageBox

    window = QMainWindow()
    window.show()
    state = AppState()
    state.selection.selected_image_path = tmp_path / "image.png"
    state.selection.selected_image_path.write_bytes(b"input")
    manager = SAMManager(state, window)
    controller = InferenceProcessSamController(max_box_prompts=1)
    controller.model = True
    manager._current_controller = controller
    monkeypatch.setattr(manager._inference_client, "predict", lambda *args: 42)
    monkeypatch.setattr(manager._inference_client, "cancel", lambda *args: None)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: None)
    try:
        manager.add_point_prompt(1, 2, "pos")
        qapp.processEvents()
        spinner = manager._inference_spinner
        assert spinner is not None
        assert spinner.isVisible()
        assert spinner._timer.isActive()
        assert spinner.accessibleName() == "Running SAM inference"

        if terminal == "result":
            manager._inference_client.resultReady.emit(
                42, {"masks": np.ones((1, 2, 2), dtype=np.uint8)}
            )
        elif terminal == "invalid_result":
            manager._inference_client.resultReady.emit(42, {})
        elif terminal in ("failure", "cancelled"):
            message = "Cancelled" if terminal == "cancelled" else "Inference failed"
            manager._inference_client.requestFailed.emit(42, message)
        elif terminal == "image_changed":
            state.selection.selected_image_path = tmp_path / "other.png"
        elif terminal == "clear_prompts":
            manager.clear_prompts()
        elif terminal == "session_lost":
            manager._inference_client.sessionLost.emit()
        elif terminal == "session_failed":
            manager._inference_client.sessionFailed.emit("Worker failed")
        elif terminal == "deselect":
            manager._select_no_model()
        else:
            manager.begin_shutdown()

        assert spinner.isHidden()
        assert not spinner._timer.isActive()
    finally:
        manager.shutdown()
        window.close()
        window.deleteLater()


def test_inference_spinner_ignores_stale_requests_and_loading_status(
    monkeypatch, tmp_path, qapp
) -> None:
    from PySide6.QtWidgets import QMainWindow

    window = QMainWindow()
    window.show()
    state = AppState()
    state.selection.selected_image_path = tmp_path / "image.png"
    state.selection.selected_image_path.write_bytes(b"input")
    manager = SAMManager(state, window)
    controller = InferenceProcessSamController(max_box_prompts=1)
    controller.model = True
    manager._current_controller = controller
    requests = iter((1, 2))
    monkeypatch.setattr(
        manager._inference_client, "predict", lambda *args: next(requests)
    )
    try:
        manager.add_point_prompt(1, 2, "pos")
        qapp.processEvents()
        spinner = manager._inference_spinner
        manager.add_point_prompt(3, 4, "pos")
        assert manager._inference_spinner is spinner
        manager._inference_client.resultReady.emit(1, {})
        manager._inference_client.requestFailed.emit(1, "Stale failure")
        assert spinner.isVisible()
        assert spinner._timer.isActive()

        manager._show_loading_status(window, "Test model")
        manager.model_ready.emit("test", "model")
        assert spinner.isVisible()
        manager._show_loading_status(window, "Test model")
        manager._inference_client.resultReady.emit(2, {})
        assert spinner.isHidden()
        assert manager._loading_status.isVisible()
        assert manager._loading_spinner._timer.isActive()
    finally:
        manager.shutdown()
        window.close()
        window.deleteLater()


def test_reset_pending_preview_clears_sam3_text_and_cancels_inference(
    monkeypatch,
    qapp,
) -> None:
    state = AppState()
    state.sam.sam_prompt = "tree"
    manager = SAMManager(state)
    controller = InferenceProcessSamController(max_box_prompts=20)
    controller.model = True
    controller.set_text_prompt("tree")
    manager._current_controller = controller
    manager._process_request_id = 42
    cancelled = []
    monkeypatch.setattr(manager._inference_client, "cancel", cancelled.append)
    predictions = Mock()
    monkeypatch.setattr(manager, "_submit_prediction_with_current_state", predictions)

    assert manager.reset_pending_preview()

    assert cancelled == [42]
    assert manager._process_request_id is None
    assert state.sam.sam_prompt == ""
    assert controller.prompt_snapshot() == {"points": [], "boxes": [], "text": ""}
    predictions.assert_not_called()
    assert not manager.reset_pending_preview()
    manager.shutdown()


@pytest.mark.parametrize("pending", ["2d_mask", "review", "whitespace_text"])
def test_reset_pending_preview_clears_partial_state(qapp, pending) -> None:
    state = AppState()
    manager = SAMManager(state)
    if pending == "2d_mask":
        state.sam.sam_current_masks = np.ones((2, 2), dtype=np.uint8)
    elif pending == "review":
        state.sam.sam_current_scores = [0.9]
        state.sam.sam_review_selection = [True]
        state.sam.sam_review_active_mask_index = 0
    else:
        state.sam.sam_prompt = "  "
    try:
        assert manager.reset_pending_preview()
        assert state.sam.sam_current_masks is None
        assert state.sam.sam_current_scores == []
        assert state.sam.sam_review_selection == []
        assert state.sam.sam_review_active_mask_index is None
        assert state.sam.sam_prompt == ""
    finally:
        manager.shutdown()


@pytest.mark.parametrize("target", ["family", "variant", "none"])
def test_model_change_clears_pending_review_and_updates_dock(
    monkeypatch, qapp, target
) -> None:
    from PySide6.QtWidgets import QMainWindow
    from visverity.ui.main_window.ui_main_window import Ui_MainWindow

    state = AppState()
    old_model, old_variant = _selection()
    state.sam.sam_model_id = old_model.model_id
    state.sam.sam_variant_id = old_variant.variant_id
    state.sam.sam_prompt = "tree"
    manager = SAMManager(state)
    _capture_runtime_jobs(manager)
    controller = InferenceProcessSamController(max_box_prompts=20)
    controller.model = True
    controller.set_text_prompt("tree")
    controller.add_point_prompt((1.0, 2.0), "pos")
    controller.add_box_prompt((1.0, 2.0, 3.0, 4.0), "neg")
    manager._current_controller = controller
    manager._loaded_model_id = old_model.model_id
    manager._loaded_variant_id = old_variant.variant_id
    monkeypatch.setattr(manager, "_ensure_license_accepted", lambda *_args: True)
    cancelled = []
    monkeypatch.setattr(manager._inference_client, "cancel", cancelled.append)
    predictions = Mock()
    monkeypatch.setattr(manager, "_submit_prediction_with_current_state", predictions)
    window = QMainWindow()
    ui = Ui_MainWindow()
    ui.setupUi(window)
    dock = ui.samDockController
    dock.set_model_manager(manager)
    dock.bind_and_wire(state.sam)
    dock._refresh_model_catalog()
    ui.samTableViewController.wire_review_table(
        sam_state=state.sam,
        workflow_controller=SimpleNamespace(commit_sam_preview_annotations=Mock()),
        sam_dock_controller=dock,
    )
    state.sam.sam_point_prompts = [(1.0, 2.0, "pos")]
    state.sam.sam_box_prompts = [(1.0, 2.0, 3.0, 4.0, "neg")]
    state.sam.sam_current_masks = np.ones((1, 2, 2), dtype=np.uint8)
    state.sam.sam_current_scores = [0.9]
    state.sam.sam_review_active_mask_index = 0
    manager._process_request_id = 42
    overlay_updates = []
    state.sam.currentMasksChanged.connect(overlay_updates.append)
    try:
        assert ui.samTableViewController.model().rowCount() == 1
        assert not dock.accept_push_button.isHidden()
        if target == "family":
            model = next(
                spec for spec in MODEL_REGISTRY if spec.architecture_id == "sam3"
            )
            selection = (model.model_id, model.variants[0].variant_id)
        elif target == "variant":
            selection = (old_model.model_id, old_model.variants[1].variant_id)
        else:
            selection = (SAM_MODEL_NO_SELECTION, "")
        index = next(
            index
            for index in range(dock.model_combo_box.count())
            if (
                dock.model_combo_box.itemData(index),
                dock.model_combo_box.itemData(index, dock.MODEL_VARIANT_ROLE) or "",
            )
            == selection
        )
        dock.model_combo_box.setCurrentIndex(index)
        dock.model_combo_box.activated.emit(index)

        assert (state.sam.sam_model_id, state.sam.sam_variant_id) == selection
        assert state.sam.sam_current_masks is None
        assert state.sam.sam_current_scores == []
        assert state.sam.sam_review_selection == []
        assert state.sam.sam_review_active_mask_index is None
        assert state.sam.sam_point_prompts == []
        assert state.sam.sam_box_prompts == []
        assert state.sam.sam_prompt == ""
        assert dock.prompt_text_edit.text() == ""
        assert ui.samTableViewController.model().rowCount() == 0
        assert dock.accept_push_button.isHidden()
        assert overlay_updates == [None]
        assert cancelled == [42]
        assert controller.prompt_snapshot() == {"points": [], "boxes": [], "text": ""}
        predictions.assert_not_called()
        manager._on_process_result(42, {"masks": np.ones((1, 2, 2), dtype=np.uint8)})
        assert state.sam.sam_current_masks is None
    finally:
        manager.shutdown()
        window.deleteLater()
        qapp.processEvents()


@pytest.mark.parametrize("target", ["same", "declined_license", "declined_switch"])
def test_rejected_or_unchanged_model_selection_preserves_pending_review(
    monkeypatch, qapp, target
) -> None:
    state = AppState()
    manager = SAMManager(state)
    old_model, old_variant = _selection()
    controller = InferenceProcessSamController(max_box_prompts=1)
    controller.model = True
    manager._current_controller = controller
    manager._loaded_model_id = old_model.model_id
    manager._loaded_variant_id = old_variant.variant_id
    state.sam.sam_model_id = old_model.model_id
    state.sam.sam_variant_id = old_variant.variant_id
    masks = np.ones((1, 2, 2), dtype=np.uint8)
    state.sam.sam_current_masks = masks
    state.sam.sam_point_prompts = [(1.0, 2.0, "pos")]
    state.sam.sam_prompt = "tree"
    monkeypatch.setattr(
        manager,
        "_confirm_process_model_change",
        lambda *_args: target != "declined_switch",
    )
    monkeypatch.setattr(
        manager, "_ensure_license_accepted", lambda *_args: target != "declined_license"
    )
    variant = old_variant if target == "same" else old_model.variants[1]
    try:
        assert manager.select_model(
            object(), old_model.model_id, variant.variant_id
        ) == (target == "same")
        assert state.sam.sam_current_masks is masks
        assert state.sam.sam_point_prompts == [(1.0, 2.0, "pos")]
        assert state.sam.sam_prompt == "tree"
    finally:
        manager.shutdown()


@pytest.mark.parametrize("capacity", [1, 3, 20])
def test_process_box_prompts_accumulate_to_capacity_and_reset(
    monkeypatch, tmp_path, qapp, capacity
) -> None:
    state = AppState()
    image = tmp_path / "image.png"
    image.write_bytes(b"input")
    state.selection.selected_image_path = image
    manager = SAMManager(state)
    controller = InferenceProcessSamController(max_box_prompts=capacity)
    controller.model = True
    manager._current_controller = controller
    monkeypatch.setattr(manager, "is_model_ready", lambda: True)
    snapshots = []

    def predict(_image, prompts):
        snapshots.append(prompts)
        return len(snapshots)

    monkeypatch.setattr(manager._inference_client, "predict", predict)
    cancelled = []
    monkeypatch.setattr(manager._inference_client, "cancel", cancelled.append)
    for prompt_index in range(25):
        manager.add_box_prompt(
            float(prompt_index),
            1.0,
            float(prompt_index + 1),
            2.0,
            "pos" if prompt_index % 2 == 0 else "neg",
        )

    expected = [
        [
            float(prompt_index),
            1.0,
            float(prompt_index + 1),
            2.0,
            "pos" if prompt_index % 2 == 0 else "neg",
        ]
        for prompt_index in range(25 - capacity, 25)
    ]
    assert snapshots[-1]["boxes"] == expected
    assert controller.prompt_snapshot()["boxes"] == expected
    assert state.sam.sam_box_prompts == [tuple(box) for box in expected]
    assert state.sam.sam_box_prompt == (24.0, 1.0, 25.0, 2.0)
    assert manager.reset_pending_preview()
    assert cancelled == [25]
    assert state.sam.sam_box_prompts == []
    assert controller.prompt_snapshot()["boxes"] == []
    manager.shutdown()


def test_add_box_prompt_passes_current_ui_label_to_controller(
    monkeypatch, tmp_path
) -> None:
    image_path = tmp_path / "image.png"
    image_path.write_bytes(b"not-a-real-png")
    state = AppState()
    state.selection.selected_image_path = image_path
    manager = SAMManager(state)
    controller = InferenceProcessSamController(max_box_prompts=1)
    controller.model = True
    manager._current_controller = controller
    requests = []
    monkeypatch.setattr(
        manager._inference_client,
        "predict",
        lambda media, prompts: requests.append((media, prompts)) or 42,
    )

    manager.add_box_prompt(1.0, 2.0, 3.0, 4.0, "neg")

    assert len(requests) == 1
    media, snapshot = requests[0]
    assert media.path == str(image_path.resolve())
    assert snapshot["boxes"] == [[1.0, 2.0, 3.0, 4.0, "neg"]]
    assert manager._process_request_id == 42
    manager.shutdown()


def test_select_model_tears_down_previous_controller(monkeypatch) -> None:
    class _TeardownController:
        def __init__(self) -> None:
            self.model = object()
            self.teardown_calls = 0

        def teardown(self) -> None:
            self.teardown_calls += 1

        def clear_prompts(self) -> None:
            pass

    state = AppState()
    manager = SAMManager(state)
    callbacks = _capture_runtime_jobs(manager)
    _register_test_provider(manager)
    old_controller = _TeardownController()
    manager._current_controller = old_controller

    selection = next(iter(SAM_MODELS_BY_SELECTION))
    model_spec, variant_spec = SAM_MODELS_BY_SELECTION[selection]
    model_id, variant_id = selection

    monkeypatch.setattr(
        manager, "_ensure_license_accepted", lambda _window, _spec: True
    )
    monkeypatch.setattr(manager, "_is_model_already_loaded", lambda *_args: False)
    selected = []
    monkeypatch.setattr(
        manager._inference_client,
        "select_model",
        lambda *args, **kwargs: selected.append(args) or ModelSelection("loading"),
    )

    assert manager.select_model(object(), model_id, variant_id) is True
    assert old_controller.teardown_calls == 1
    assert manager._is_loading is True
    assert state.sam.sam_model_id == model_id
    assert state.sam.sam_variant_id == variant_id
    assert model_spec.model_id == model_id
    callbacks["on_finished"](
        _prepared_payload(
            variant_spec,
            {
                artifact.artifact_id: f"/tmp/{artifact.filename or artifact.artifact_id}"
                for artifact in variant_spec.artifact_bundle.files
            },
        )
    )
    assert len(selected) == 1


def test_shutdown_tears_down_current_controller() -> None:
    class _TeardownController:
        def __init__(self) -> None:
            self.model = object()
            self.teardown_calls = 0

        def teardown(self) -> None:
            self.teardown_calls += 1

    manager = SAMManager(app_state)
    controller = _TeardownController()
    manager._current_controller = controller
    manager._loaded_model_id = "sam2.1_hiera_tiny"

    manager.shutdown()

    assert controller.teardown_calls == 1
    assert manager._current_controller is None
    assert manager._loaded_model_id is None


def test_process_mode_builds_lightweight_controller_and_accepts_matching_results(
    monkeypatch, tmp_path
) -> None:
    from PySide6.QtWidgets import QApplication, QMainWindow

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    application = QApplication.instance() or QApplication([])
    window = QMainWindow()
    manager = SAMManager(app_state, window)
    model_spec, variant_spec = _selection()
    image = tmp_path / "image.png"
    image.write_bytes(b"test input")
    app_state.selection.selected_image_path = image
    prepared = _prepared_payload(
        variant_spec,
        {
            "encoder": str(tmp_path / "encoder"),
            "decoder": str(tmp_path / "decoder"),
        },
    )
    _resolved_artifacts = prepared["resolved_artifacts"]
    _runtime_spec = prepared["runtime_spec"]
    controller = InferenceProcessSamController(max_box_prompts=1)
    assert isinstance(controller, InferenceProcessSamController)
    assert controller.model is None
    manager._process_loading = (window, controller, model_spec, variant_spec)
    manager._is_loading = True
    manager._on_process_model_ready(model_spec.model_id, variant_spec.variant_id)
    assert manager.is_model_ready()
    assert manager._loaded_model_id == model_spec.model_id
    monkeypatch.setattr(
        manager._inference_client, "predict", lambda *args, **kwargs: 42
    )
    app_state.sam.sam_prompt = ""
    manager.add_point_prompt(1.0, 2.0, "pos")
    assert manager._process_request_id == 42
    assert controller.prompt_snapshot()["points"] == [[1.0, 2.0, "pos"]]
    result = {
        "masks": np.ones((1, 2, 2), dtype=np.uint8),
        "scores": np.array([0.8]),
    }
    manager._on_process_result(42, result)
    assert np.array_equal(app_state.sam.sam_current_masks, result["masks"])
    assert manager.trace_preview_request_id(result["masks"]) == 42
    assert manager.trace_preview_request_id(result["masks"].copy()) is None
    assert app_state.sam.sam_current_scores == [0.8]
    manager.shutdown()
    window.deleteLater()
    application.processEvents()


def test_process_result_accepts_compact_sam_masks(monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication

    from visverity.state.sam_preview_masks import CroppedPreviewMasks

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    application = QApplication.instance() or QApplication([])
    state = AppState()
    manager = SAMManager(state)
    manager._process_request_id = 42
    result = {
        "mask_crop_pixels": np.array([1, 0, 1, 1], dtype=np.uint8),
        "mask_crop_bounds": np.array([[3, 4, 5, 6]], dtype=np.int32),
        "mask_image_shape": np.array([10, 12], dtype=np.int32),
        "scores": np.array([0.75], dtype=np.float32),
    }

    manager._on_process_result(42, result)

    masks = state.sam.sam_current_masks
    assert isinstance(masks, CroppedPreviewMasks)
    assert masks.origins == ((3, 4),)
    np.testing.assert_array_equal(masks.crops[0], [[1, 0], [1, 1]])
    assert state.sam.sam_current_scores == [0.75]
    assert manager.trace_preview_request_id(masks) == 42
    manager.shutdown()
    application.processEvents()


def test_empty_process_result_clears_previous_preview_and_shows_status() -> None:
    from PySide6.QtWidgets import QApplication, QMainWindow

    application = QApplication.instance() or QApplication([])
    window = QMainWindow()
    state = AppState()
    state.sam.sam_current_masks = np.ones((1, 2, 2), dtype=np.uint8)
    state.sam.sam_current_scores = [0.8]
    state.sam.sam_review_selection = [True]
    state.sam.sam_review_active_mask_index = 0
    manager = SAMManager(state, window)
    manager._process_request_id = 42
    result = {
        "mask_crop_pixels": np.empty(0, dtype=np.uint8),
        "mask_crop_bounds": np.empty((0, 4), dtype=np.int32),
        "mask_image_shape": np.asarray([8, 12], dtype=np.int32),
        "scores": np.empty(0, dtype=np.float32),
    }

    manager._on_process_result(42, result)

    assert state.sam.sam_current_masks is None
    assert state.sam.sam_current_scores == []
    assert state.sam.sam_review_selection == []
    assert state.sam.sam_review_active_mask_index is None
    assert window.statusBar().currentMessage() == "SAM inference: No masks found"
    manager.shutdown()
    window.deleteLater()
    application.processEvents()


@pytest.mark.parametrize(
    ("request_id", "message", "shutting_down", "expect_dialog"),
    [
        (42, "Decoder input dimensions do not match", False, True),
        (41, "Stale failure", False, False),
        (42, "Cancelled before execution", False, False),
        (42, "Decoder failed during shutdown", True, False),
    ],
)
def test_process_request_failure_shows_dialog_for_current_inference_error(
    monkeypatch, request_id, message, shutting_down, expect_dialog
) -> None:
    from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox

    application = QApplication.instance() or QApplication([])
    window = QMainWindow()
    manager = SAMManager(app_state, window)
    dialogs = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: dialogs.append(args))
    manager._process_request_id = 42
    manager._shutting_down = shutting_down

    manager._on_process_request_failed(request_id, message)

    assert dialogs == (
        [(window, "SAM Inference Error", message)] if expect_dialog else []
    )
    manager.shutdown()
    window.deleteLater()
    application.processEvents()


def test_process_mode_drops_result_after_image_selection_changes(
    monkeypatch, tmp_path
) -> None:
    from PySide6.QtWidgets import QApplication

    application = QApplication.instance() or QApplication([])
    manager = SAMManager(app_state)
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    app_state.selection.selected_image_path = first
    manager._process_request_id = 42
    app_state.selection.selected_image_path = second
    app_state.sam.sam_current_masks = None
    manager._on_process_result(
        42,
        {
            "masks": np.ones((1, 2, 2), dtype=np.uint8),
            "scores": np.array([0.8]),
        },
    )
    assert app_state.sam.sam_current_masks is None
    manager.shutdown()
    application.processEvents()


@pytest.mark.parametrize(
    "terminal_signal", ["model_ready", "model_failed", "model_canceled"]
)
def test_loading_status_persists_until_terminal_signal(terminal_signal) -> None:
    from PySide6.QtWidgets import QApplication, QMainWindow

    application = QApplication.instance() or QApplication([])
    window = QMainWindow()
    manager = SAMManager(app_state, window)
    window.resize(640, 320)
    window.show()
    manager._show_loading_status(window, "SAM2.1 Hiera Small")
    window.statusBar().showMessage("Preparing inference process")
    application.processEvents()
    assert manager._loading_status.isVisible()
    assert manager._loading_spinner._timer.isActive()
    assert "SAM2.1 Hiera Small" in manager._loading_label.text()
    assert manager._loading_spinner.width() == 14
    previous_angle = manager._loading_spinner._angle
    manager._loading_spinner._advance()
    assert manager._loading_spinner._angle != previous_angle
    signal = getattr(manager, terminal_signal)
    if terminal_signal == "model_canceled":
        signal.emit()
    elif terminal_signal == "model_ready":
        signal.emit("test", "tiny")
    else:
        signal.emit("test")
    assert manager._loading_status.isHidden()
    assert not manager._loading_spinner._timer.isActive()
    manager.shutdown()
    window.close()
    window.deleteLater()


def test_loading_status_reuses_widget_and_stops_on_deselect() -> None:
    from PySide6.QtWidgets import QApplication, QMainWindow

    application = QApplication.instance() or QApplication([])
    window = QMainWindow()
    manager = SAMManager(app_state, window)
    manager._show_loading_status(window, "First model")
    status = manager._loading_status
    manager._show_loading_status(window, "Second model")
    assert manager._loading_status is status
    assert "Second model" in manager._loading_label.text()
    manager._select_no_model()
    assert status.isHidden()
    assert not manager._loading_spinner._timer.isActive()
    manager.shutdown()
    window.deleteLater()
    application.processEvents()


@pytest.mark.parametrize("architecture", ["sam2", "sam3"])
@pytest.mark.parametrize("first_load", [True, False])
def test_coreml_first_load_notice_follows_preparation(
    monkeypatch, architecture, first_load
) -> None:
    from PySide6.QtWidgets import QApplication, QMainWindow

    application = QApplication.instance() or QApplication([])
    window = QMainWindow()
    manager = SAMManager(app_state, window)
    callbacks = _capture_runtime_jobs(manager)
    spec = next(spec for spec in MODEL_REGISTRY if spec.architecture_id == architecture)
    variant = spec.variants[0]
    monkeypatch.setattr(
        manager._inference_client,
        "select_model",
        lambda *args, **kwargs: ModelSelection("loading"),
    )
    try:
        manager._prepare_model(window, spec, variant)
        assert "CoreML" not in manager._loading_label.text()
        artifact = variant.artifact_bundle.files[0]
        payload = _prepared_payload(variant, {artifact.artifact_id: "/tmp/model.onnx"})
        payload["coreml_first_load"] = first_load
        callbacks["on_finished"](payload)
        text = manager._loading_label.text()
        assert ("Compiling this model for CoreML execution" in text) == first_load
        if first_load:
            assert "may take several minutes" in text
        manager._show_loading_status(window, "Another model")
        assert "CoreML" not in manager._loading_label.text()
    finally:
        manager.shutdown()
        window.deleteLater()
        application.processEvents()


@pytest.mark.parametrize("busy", [False, True])
def test_process_loading_status_survives_preparation_handoff(monkeypatch, busy) -> None:
    from PySide6.QtWidgets import QApplication, QMainWindow

    application = QApplication.instance() or QApplication([])
    callbacks = {}

    def submit(**kwargs):
        callbacks.update(kwargs)
        return "model-load"

    window = QMainWindow()
    runtime_jobs = SimpleNamespace(
        submit_worker_with_progress=submit, cancel_job=lambda job_id: None
    )
    manager = SAMManager(app_state, window, runtime_jobs=runtime_jobs)
    model_spec, variant_spec = _selection()
    _register_test_provider(manager)
    monkeypatch.setattr(manager, "_ensure_license_accepted", lambda *args: True)
    selected = []
    notice = Mock()
    monkeypatch.setattr(sam_manager_module.QMessageBox, "information", notice)
    monkeypatch.setattr(
        manager._inference_client,
        "select_model",
        lambda *args, **kwargs: (
            selected.append(args)
            or (
                ModelSelection("busy", "Other Model")
                if busy
                else ModelSelection("loading")
            )
        ),
    )
    try:
        assert manager.select_model(
            window, model_spec.model_id, variant_spec.variant_id
        )
        assert not manager._loading_status.isHidden()
        callbacks["on_finished"](
            _prepared_payload(
                variant_spec,
                {
                    artifact.artifact_id: f"/tmp/{artifact.filename or artifact.artifact_id}"
                    for artifact in variant_spec.artifact_bundle.files
                },
            )
        )
        assert selected
        if busy:
            notice.assert_called_once_with(
                window,
                "Inference Worker Busy",
                "Inference is running with Other Model.",
            )
            assert not manager.is_loading()
            assert manager._process_loading is None
            assert manager._loading_status.isHidden()
            return
        assert manager._is_loading
        assert not manager._loading_status.isHidden()
        assert manager._loading_spinner._timer.isActive()
        assert window.statusBar().currentMessage() == ""
        manager._inference_client.sessionReady.emit(
            model_spec.model_id, variant_spec.variant_id
        )
        assert manager.is_model_ready()
        assert manager._loading_status.isHidden()
        assert not manager._loading_spinner._timer.isActive()
        manager._process_request_id = 42
        app_state.sam.sam_current_masks = np.ones((1, 2, 2), dtype=np.uint8)
        manager._inference_client.sessionLost.emit()
        assert not manager.is_model_ready()
        assert manager._process_request_id is None
        assert app_state.sam.sam_current_masks is None
    finally:
        manager.shutdown()
        window.deleteLater()
        application.processEvents()


def test_process_switch_rejects_selection_during_preparation(
    monkeypatch, tmp_path
) -> None:
    from PySide6.QtWidgets import QApplication, QMainWindow

    application = QApplication.instance() or QApplication([])
    jobs, cancelled = [], []

    def submit(**kwargs):
        jobs.append(kwargs)
        return f"load-{len(jobs)}"

    window = QMainWindow()
    manager = SAMManager(
        app_state,
        window,
        runtime_jobs=SimpleNamespace(
            submit_worker_with_progress=submit,
            cancel_job=cancelled.append,
        ),
    )
    _register_test_provider(manager)
    first = next(spec for spec in MODEL_REGISTRY if spec.architecture_id == "sam2")
    first_variant, second_variant = first.variants[:2]
    monkeypatch.setattr(manager, "_ensure_license_accepted", lambda *args: True)
    selected, errors, messages = [], [], []
    monkeypatch.setattr(
        manager._inference_client,
        "select_model",
        lambda *args, **kwargs: selected.append(args) or ModelSelection("loading"),
    )
    monkeypatch.setattr(
        sam_manager_module.QMessageBox, "critical", lambda *args: errors.append(args)
    )
    monkeypatch.setattr(
        sam_manager_module.QMessageBox,
        "information",
        lambda *args: messages.append(args),
    )
    try:
        assert manager.select_model(window, first.model_id, first_variant.variant_id)
        assert manager.select_model(window, first.model_id, first_variant.variant_id)
        assert len(jobs) == 1
        assert not manager.select_model(
            window, first.model_id, second_variant.variant_id
        )
        assert messages
        assert cancelled == []
        jobs[0]["on_finished"](
            _prepared_payload(
                first_variant,
                {
                    artifact.artifact_id: f"/tmp/{artifact.filename or artifact.artifact_id}"
                    for artifact in first_variant.artifact_bundle.files
                },
            )
        )
        assert len(selected) == 1 and errors == []
        assert manager.is_loading()
        assert manager._process_target_model_id == first.model_id
        assert [selection[0].model_id for selection in selected] == [first.model_id]
        manager._on_process_model_ready(first.model_id, first_variant.variant_id)
        assert manager._loaded_model_id == first.model_id
        assert manager._loaded_variant_id == first_variant.variant_id
    finally:
        manager.shutdown()
        window.deleteLater()
        application.processEvents()


@pytest.mark.parametrize("callback", ["on_finished", "on_failed"])
def test_shutdown_ignores_late_preparation_completion(
    monkeypatch, tmp_path, callback
) -> None:
    from PySide6.QtWidgets import QApplication, QMainWindow

    application = QApplication.instance() or QApplication([])
    callbacks = {}

    def submit(**kwargs):
        callbacks.update(kwargs)
        return "load"

    window = QMainWindow()
    manager = SAMManager(
        app_state,
        window,
        runtime_jobs=SimpleNamespace(
            submit_worker_with_progress=submit,
            cancel_job=lambda job_id: None,
        ),
    )
    _register_test_provider(manager)
    spec, variant_spec = _selection()
    monkeypatch.setattr(manager, "_ensure_license_accepted", lambda *args: True)
    selected, errors = [], []
    monkeypatch.setattr(
        manager._inference_client,
        "select_model",
        lambda *args, **kwargs: selected.append(args) or ModelSelection("loading"),
    )
    monkeypatch.setattr(
        sam_manager_module.QMessageBox, "critical", lambda *args: errors.append(args)
    )
    try:
        assert manager.select_model(window, spec.model_id, variant_spec.variant_id)
        manager.begin_shutdown()
        callbacks[callback](
            {"canceled": False} if callback == "on_finished" else "late error"
        )
        assert selected == [] and errors == []
        assert not manager.is_loading()
        assert not manager.is_model_ready()
        assert not manager.select_model(window, spec.model_id, variant_spec.variant_id)
        assert manager._loading_status.isHidden()
    finally:
        manager.shutdown()
        window.deleteLater()
        application.processEvents()
