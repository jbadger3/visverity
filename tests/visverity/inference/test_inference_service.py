from __future__ import annotations

from dataclasses import replace
from typing import Any, cast
from unittest.mock import Mock

import pytest

from visverity.inference.inference_model_spec import (
    ArtifactBundleSpec,
    ArtifactFileSpec,
    ArtifactSourceSpec,
    ModelCatalogEntry,
    ModelVariantSpec,
    ResolvedArtifact,
    ResolvedArtifactBundle,
    ResolvedModelSpec,
)
from visverity.inference.inference_service import InferenceService
from visverity.inference.protocol import FileInput, WorkerRuntimeSpec


def test_worker_output_is_logged_as_complete_lines(caplog) -> None:
    import logging

    caplog.set_level(logging.INFO, logger="visverity.inference.inference_service")
    service = InferenceService()
    service._log_worker_output('{"event":')
    assert not caplog.records
    service._log_worker_output('"one"}\nnext')
    service._flush_worker_output()
    assert [record.getMessage() for record in caplog.records] == [
        'Inference worker: {"event":"one"}',
        "Inference worker: next",
    ]


def _variant(variant_id: str, backend_id: str, adapter_id: str) -> ModelVariantSpec:
    bundle = ArtifactBundleSpec(
        bundle_id=f"{backend_id}-{variant_id}",
        source=ArtifactSourceSpec(source_type="test", location="fixture"),
        files=(ArtifactFileSpec("weights", "weights", "weights.bin"),),
    )
    return ModelVariantSpec(
        variant_id=variant_id,
        artifact_bundle=bundle,
        backend_id=backend_id,
        adapter_id=adapter_id,
    )


def _model() -> ModelCatalogEntry:
    return ModelCatalogEntry(
        model_id="example",
        display_name="Example",
        architecture_id="example",
        task_ids=("segmentation", "classification"),
        variants=(
            _variant("onnx-tiny", "onnx", "onnxruntime"),
            _variant("torch-tiny", "torch", "transformers"),
            _variant("torch-small", "torch", "test-other-adapter"),
        ),
    )


def _register_backends(service: InferenceService) -> None:
    service.register_backend(
        "onnx", worker_module="test.onnx_worker", prepare_worker=Mock()
    )
    service.register_backend(
        "torch", worker_module="test.torch_worker", prepare_worker=Mock()
    )


def test_register_and_get_backend() -> None:
    service = InferenceService()
    prepare_worker = Mock()

    service.register_backend(
        "onnx", worker_module="test.onnx_worker", prepare_worker=prepare_worker
    )

    registration = service.get_backend("onnx")
    assert registration.worker_module == "test.onnx_worker"
    assert registration.prepare_worker is prepare_worker


def test_backend_registration_rejects_duplicate_and_unknown_ids() -> None:
    service = InferenceService()
    service.register_backend(
        "onnx", worker_module="test.onnx_worker", prepare_worker=Mock()
    )

    with pytest.raises(ValueError, match="already registered"):
        service.register_backend(
            "onnx", worker_module="test.other_worker", prepare_worker=Mock()
        )
    with pytest.raises(ValueError, match="Unsupported backend ID"):
        service.register_backend(
            cast(Any, "sam"), worker_module="test.sam_worker", prepare_worker=Mock()
        )
    with pytest.raises(KeyError, match="Unknown inference backend"):
        service.get_backend("torch")


def test_catalog_registration_requires_registered_backend_and_matching_variants() -> (
    None
):
    service = InferenceService()
    model = _model()

    with pytest.raises(KeyError, match="Unknown inference backend"):
        service.register_catalog("onnx", (model,))

    service.register_backend(
        "torch", worker_module="test.torch_worker", prepare_worker=Mock()
    )
    with pytest.raises(ValueError, match="no variants"):
        service.register_catalog(
            "torch", (replace(model, variants=(model.variants[0],)),)
        )


def test_models_for_task_filters_by_model_task_and_backend_not_adapter() -> None:
    service = InferenceService()
    _register_backends(service)
    model = _model()
    service.register_catalog("onnx", (model,))
    service.register_catalog("torch", (model,))

    onnx_segmentation = service.models_for_task("onnx", "segmentation")
    torch_segmentation = service.models_for_task("torch", "segmentation")
    onnx_classification = service.models_for_task("onnx", "classification")

    assert [variant.variant_id for variant in onnx_segmentation[0].variants] == [
        "onnx-tiny"
    ]
    assert [variant.adapter_id for variant in torch_segmentation[0].variants] == [
        "transformers",
        "test-other-adapter",
    ]
    assert onnx_classification == onnx_segmentation
    assert service.models_for_task("torch", "classification") == torch_segmentation
    assert service.models_for_task("onnx", "unknown-task") == ()


def test_catalog_registration_rejects_duplicates() -> None:
    service = InferenceService()
    _register_backends(service)
    model = _model()

    with pytest.raises(ValueError, match="Model IDs must be unique"):
        service.register_catalog("onnx", (model, model))

    service.register_catalog("onnx", (model,))
    with pytest.raises(ValueError, match="already registered"):
        service.register_catalog("onnx", (model,))


@pytest.fixture
def client_service(monkeypatch, qtbot, tmp_path):
    service = InferenceService()
    manager = service.process_manager
    model = ResolvedModelSpec(
        "example",
        "tiny",
        "sam2",
        ResolvedArtifactBundle(
            "example",
            (ResolvedArtifact("encoder", "encoder", str(tmp_path / "encoder")),),
        ),
        WorkerRuntimeSpec(),
        "onnxruntime",
    )
    monkeypatch.setattr(manager, "select_model", Mock())
    monkeypatch.setattr(manager, "predict", Mock(side_effect=[10, 11]))
    monkeypatch.setattr(manager, "cancel", Mock())
    monkeypatch.setattr(manager, "stop", Mock())
    return service, model, FileInput(str(tmp_path / "image.png"))


def test_client_receives_only_its_registered_requests(client_service, qtbot) -> None:
    service, model, media = client_service
    manager = service.process_manager
    owner, observer = service.create_client(), service.create_client()
    owner_ready, observer_ready, observer_result = Mock(), Mock(), Mock()
    owner.sessionReady.connect(owner_ready)
    observer.sessionReady.connect(observer_ready)
    observer.resultReady.connect(observer_result)
    assert owner.select_model(model).status == "loading"
    manager._worker_model_spec = model
    manager._state = "ready"
    manager.sessionReady.emit(model.model_id, model.variant_id)
    owner_ready.assert_called_once_with(model.model_id, model.variant_id)
    observer_ready.assert_not_called()
    with pytest.raises(RuntimeError, match="does not own"):
        observer.predict(media)

    request_id = owner.predict(media)
    observer.cancel(request_id)
    owner.cancel(request_id + 1)
    manager.cancel.assert_not_called()
    owner.cancel(request_id)
    manager.cancel.assert_called_once_with(request_id)

    outputs = {"labels": ["cat"]}
    with qtbot.waitSignal(owner.resultReady, timeout=1000) as delivered:
        manager.resultReady.emit(request_id + 1, {})
        manager.resultReady.emit(request_id, outputs)
    assert delivered.args == [request_id, outputs]
    observer_result.assert_not_called()


def test_inspection_is_delivered_only_to_session_owner(
    client_service, qtbot, monkeypatch
) -> None:
    service, model, _ = client_service
    manager = service.process_manager
    owner, observer = service.create_client(), service.create_client()
    observer_result = Mock()
    observer.inspectionReady.connect(observer_result)
    owner.select_model(model)
    manager._worker_model_spec = model
    manager._state = "ready"
    monkeypatch.setattr(manager, "inspect", Mock(return_value=12))
    with pytest.raises(RuntimeError, match="does not own"):
        observer.inspect()

    request_id = owner.inspect()
    with qtbot.waitSignal(owner.inspectionReady, timeout=1000) as delivered:
        manager.inspectionReady.emit(request_id, {"inputs": []})
    assert delivered.args == [12, {"inputs": []}]
    observer_result.assert_not_called()


def test_takeover_drops_queued_result_and_revokes_old_client(
    client_service, qtbot
) -> None:
    service, model, media = client_service
    manager = service.process_manager
    owner, successor = service.create_client(), service.create_client()
    lost, stale_result = Mock(), Mock()
    owner.sessionLost.connect(lost)
    owner.resultReady.connect(stale_result)
    owner.select_model(model)
    manager._worker_model_spec = model
    manager._state = "ready"
    old_request = owner.predict(media)
    manager.resultReady.emit(old_request, {"stale": True})

    assert successor.select_model(model, takeover=True).status == "ready"
    lost.assert_called_once_with()
    owner.release()
    owner.close()
    manager.stop.assert_not_called()
    with pytest.raises(RuntimeError, match="closed"):
        owner.select_model(model)

    request_id = successor.predict(media)
    with qtbot.waitSignal(successor.resultReady, timeout=1000):
        manager.resultReady.emit(request_id, {})
    stale_result.assert_not_called()
    successor.release()
    manager.stop.assert_called_once_with()


def test_client_delivers_synchronous_supersession_and_worker_failure_in_order(
    client_service, qtbot
) -> None:
    service, model, media = client_service
    manager = service.process_manager
    owner = service.create_client()
    notifications = Mock()
    owner.requestFailed.connect(notifications.request_failed)
    owner.sessionFailed.connect(notifications.session_failed)
    owner.select_model(model)
    manager._worker_model_spec = model
    manager._state = "ready"
    first_request = owner.predict(media)

    def submit(media, prompts):
        manager.requestFailed.emit(first_request, "Superseded")
        notifications.request_failed.assert_not_called()
        return 11

    manager.predict.side_effect = submit
    next_request = owner.predict(media)
    with qtbot.waitSignal(owner.sessionFailed, timeout=1000):
        manager.requestFailed.emit(next_request, "Worker exited")
        manager.sessionFailed.emit("Worker crashed")
    assert [entry.args for entry in notifications.mock_calls] == [
        (first_request, "Superseded"),
        (next_request, "Worker exited"),
        ("Worker crashed",),
    ]
    with pytest.raises(RuntimeError, match="does not own"):
        owner.predict(media)
