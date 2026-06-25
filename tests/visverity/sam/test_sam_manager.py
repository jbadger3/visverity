from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from visverity.sam import sam_manager as sam_manager_module
from visverity.sam.model_registry import MODEL_REGISTRY
from visverity.sam.sam_manager import (
    SAM_MODELS_BY_DISPLAY_NAME,
    SAMManager,
    SAM_MODEL_NO_SELECTION,
    _sam2_model_url,
    _sam2_onnx_path,
)
from visverity.state.app_state import AppState


class _PromptAwareController:
    def __init__(self) -> None:
        self.model = object()
        self.calls: list[tuple[str, object]] = []

    def set_text_prompt(self, prompt: str) -> None:
        self.calls.append(("set_text_prompt", prompt))

    def set_current_image(self, image: object) -> None:
        self.calls.append(("set_current_image", image))

    def perform_inference(self) -> dict[str, np.ndarray]:
        self.calls.append(("perform_inference", None))
        return {
            "masks": np.array([[[1, 0], [0, 0]]], dtype=np.uint8),
            "scores": np.array([0.9], dtype=np.float32),
        }


class _ExtractAwareController(_PromptAwareController):
    def extract_masks_from_prediction(
        self,
        _prediction: object,
    ) -> tuple[np.ndarray | None, np.ndarray | None]:
        self.calls.append(("extract_masks_from_prediction", None))
        return (
            np.array([[[0, 1], [0, 0]]], dtype=np.uint8),
            np.array([0.7], dtype=np.float32),
        )


class _BoxAwareController(_PromptAwareController):
    def add_box_prompt(self, box: tuple[float, float, float, float], label: str | None = None) -> None:
        self.calls.append(("add_box_prompt", (box, label)))


def test_sam2_model_url_supports_decoder_fallback() -> None:
    model_config = {"onnx_url": "https://example.com/decoder.onnx"}
    assert _sam2_model_url(model_config, "onnx_decoder_url") == "https://example.com/decoder.onnx"


def test_sam2_onnx_path_rejects_missing_filename() -> None:
    model_config = {"onnx_encoder_url": "https://example.com"}
    try:
        _sam2_onnx_path(model_config, "onnx_encoder_url")
    except ValueError as exc:
        assert "Unable to determine ONNX file name" in str(exc)
    else:
        raise AssertionError("Expected ValueError for URL without file name")


def test_coerce_sam_score_filters_invalid_values() -> None:
    assert SAMManager._coerce_sam_score(0.5) == 0.5
    assert SAMManager._coerce_sam_score("1.25") == 1.25
    assert SAMManager._coerce_sam_score(float("nan")) is None
    assert SAMManager._coerce_sam_score(True) is None


def test_select_no_model_clears_runtime_selection() -> None:
    app_state = AppState()
    app_state.sam.sam_model = "SAM2.1 Hiera Tiny (126 MB)"
    manager = SAMManager(app_state)
    manager._current_controller = SimpleNamespace(model=object())
    manager._is_loading = True

    assert manager._select_no_model() is True
    assert manager._current_controller is None
    assert manager._is_loading is False
    assert app_state.sam.sam_model == SAM_MODEL_NO_SELECTION


def test_is_model_already_loaded_validates_controller_and_paths(monkeypatch) -> None:
    app_state = AppState()
    manager = SAMManager(app_state)

    model_spec = MODEL_REGISTRY[0]
    manager._current_controller = SimpleNamespace(model=object())
    manager._loaded_model_id = model_spec.model_id

    assert manager._is_model_already_loaded(model_spec) is True

    manager._loaded_model_id = "other-model"
    assert manager._is_model_already_loaded(model_spec) is False


def test_ensure_selected_model_ready_warns_when_no_model_selected(monkeypatch) -> None:
    app_state = AppState()
    manager = SAMManager(app_state)
    app_state.sam.sam_model = SAM_MODEL_NO_SELECTION

    calls: list[tuple[str, str]] = []

    def _fake_information(_window: object, title: str, message: str) -> None:
        calls.append((title, message))

    monkeypatch.setattr(sam_manager_module.QMessageBox, "information", _fake_information)

    fake_window = object()
    assert manager.ensure_selected_model_ready(fake_window) is False
    assert calls and calls[0][0] == "SAM"
    assert "Select a SAM model" in calls[0][1]


def test_select_model_hands_off_to_async_init_with_resolved_artifacts(monkeypatch) -> None:
    app_state = AppState()
    manager = SAMManager(app_state)

    model_name = next(iter(SAM_MODELS_BY_DISPLAY_NAME.keys()))
    model_spec = SAM_MODELS_BY_DISPLAY_NAME[model_name]
    resolved_paths = {
        "encoder": Path("/tmp/model.encoder.onnx"),
        "decoder": Path("/tmp/model.decoder.onnx"),
    }
    lifecycle_calls: dict[str, object] = {}

    class _FakeController:
        def __init__(self, config: str, encoder_checkpoint_path: Path, decoder_checkpoint_path: Path) -> None:
            self.config = config
            self.encoder_checkpoint_path = encoder_checkpoint_path
            self.decoder_checkpoint_path = decoder_checkpoint_path
            self.model = None

    def _fake_start_init_async(window: object, controller: _FakeController, selected_spec: object) -> None:
        lifecycle_calls["window"] = window
        lifecycle_calls["controller"] = controller
        lifecycle_calls["selected_spec"] = selected_spec

    loading_events: list[str] = []
    manager.model_loading.connect(loading_events.append)

    monkeypatch.setattr(manager, "_ensure_license_accepted", lambda _window, _spec: True)
    monkeypatch.setattr(manager, "_is_model_already_loaded", lambda _spec: False)
    monkeypatch.setattr(manager, "_ensure_model_artifacts_available", lambda _window, _spec: resolved_paths)
    monkeypatch.setattr(manager, "_build_controller", lambda _spec, _paths: _FakeController(model_spec.model_id, resolved_paths["encoder"], resolved_paths["decoder"]))
    monkeypatch.setattr(manager, "_start_init_async", _fake_start_init_async)

    fake_window = object()
    assert manager.select_model(fake_window, model_name) is True

    assert manager._is_loading is True
    assert app_state.sam.sam_model == model_name
    assert loading_events == [model_name]
    assert lifecycle_calls["window"] is fake_window
    assert lifecycle_calls["selected_spec"] is model_spec
    controller = lifecycle_calls["controller"]
    assert isinstance(controller, _FakeController)
    assert controller.encoder_checkpoint_path == resolved_paths["encoder"]
    assert controller.decoder_checkpoint_path == resolved_paths["decoder"]


def test_select_model_aborts_when_required_onnx_files_unavailable(monkeypatch) -> None:
    app_state = AppState()
    manager = SAMManager(app_state)
    model_name = next(iter(SAM_MODELS_BY_DISPLAY_NAME.keys()))

    monkeypatch.setattr(manager, "_ensure_license_accepted", lambda _window, _spec: True)
    monkeypatch.setattr(manager, "_is_model_already_loaded", lambda _spec: False)
    monkeypatch.setattr(manager, "_ensure_model_artifacts_available", lambda _window, _spec: None)

    assert manager.select_model(object(), model_name) is False
    assert manager._is_loading is False
    assert manager._current_controller is None


def test_build_controller_supports_sam3_without_data_companions(tmp_path) -> None:
    app_state = AppState()
    manager = SAMManager(app_state)

    sam3_spec = next(spec for spec in MODEL_REGISTRY if spec.family == "sam3")

    config_path = tmp_path / "config.yaml"
    image_encoder_path = tmp_path / "sam3_image_encoder_mixed.onnx"
    text_encoder_path = tmp_path / "sam3_text_encoder_mixed.onnx"
    decoder_path = tmp_path / "sam3_decoder_mixed.onnx"

    config_path.write_text("model: sam3\n", encoding="utf-8")
    image_encoder_path.write_bytes(b"onnx")
    text_encoder_path.write_bytes(b"onnx")
    decoder_path.write_bytes(b"onnx")

    controller = manager._build_controller(
        sam3_spec,
        {
            "config": config_path,
            "image_encoder": image_encoder_path,
            "text_encoder": text_encoder_path,
            "decoder": decoder_path,
        },
    )

    assert controller is not None


def test_submit_text_prompt_updates_controller_before_inference(monkeypatch, tmp_path) -> None:
    app_state = AppState()
    image_path = tmp_path / "image.png"
    image_path.write_bytes(b"not-a-real-png")
    app_state.selection.selected_image_path = image_path
    app_state.sam.sam_point_prompts = [(10.0, 20.0, "pos")]

    manager = SAMManager(app_state)
    controller = _PromptAwareController()
    manager._current_controller = controller

    monkeypatch.setattr(manager, "is_model_ready", lambda: True)
    monkeypatch.setattr(
        manager,
        "_qimage_to_rgb_array",
        lambda _image: np.ones((2, 2, 3), dtype=np.uint8),
        raising=False,
    )
    critical_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        sam_manager_module.QMessageBox,
        "critical",
        lambda _parent, title, message: critical_calls.append((title, message)),
    )

    manager.submit_text_prompt("foreground tree")

    assert app_state.sam.sam_prompt == "foreground tree"
    assert controller.calls[0] == ("set_text_prompt", "foreground tree")
    assert controller.calls[1] == ("set_text_prompt", "foreground tree")
    assert controller.calls[2] == ("set_current_image", image_path)
    assert controller.calls[3] == ("perform_inference", None)
    assert critical_calls == []
    assert app_state.sam.sam_current_scores == pytest.approx([0.9])
    assert np.array_equal(
        app_state.sam.sam_current_masks,
        np.array([[[1, 0], [0, 0]]], dtype=np.uint8),
    )


def test_submit_text_prompt_runs_inference_without_geometric_prompts(monkeypatch, tmp_path) -> None:
    app_state = AppState()
    image_path = tmp_path / "image.png"
    image_path.write_bytes(b"not-a-real-png")
    app_state.selection.selected_image_path = image_path
    manager = SAMManager(app_state)
    controller = _PromptAwareController()
    manager._current_controller = controller

    monkeypatch.setattr(manager, "is_model_ready", lambda: True)
    monkeypatch.setattr(
        manager,
        "_qimage_to_rgb_array",
        lambda _image: np.ones((2, 2, 3), dtype=np.uint8),
        raising=False,
    )

    manager.submit_text_prompt("foreground tree")

    assert app_state.sam.sam_prompt == "foreground tree"
    assert controller.calls[0] == ("set_text_prompt", "foreground tree")
    assert controller.calls[1] == ("set_text_prompt", "foreground tree")
    assert controller.calls[2] == ("set_current_image", image_path)
    assert controller.calls[3] == ("perform_inference", None)
    assert app_state.sam.sam_current_scores == pytest.approx([0.9])
    assert np.array_equal(
        app_state.sam.sam_current_masks,
        np.array([[[1, 0], [0, 0]]], dtype=np.uint8),
    )


def test_submit_text_prompt_prefers_controller_owned_mask_extraction(monkeypatch, tmp_path) -> None:
    app_state = AppState()
    image_path = tmp_path / "image.png"
    image_path.write_bytes(b"not-a-real-png")
    app_state.selection.selected_image_path = image_path
    manager = SAMManager(app_state)
    controller = _ExtractAwareController()
    manager._current_controller = controller

    monkeypatch.setattr(manager, "is_model_ready", lambda: True)
    monkeypatch.setattr(
        manager,
        "_qimage_to_rgb_array",
        lambda _image: np.ones((2, 2, 3), dtype=np.uint8),
        raising=False,
    )

    manager.submit_text_prompt("foreground tree")

    assert ("extract_masks_from_prediction", None) in controller.calls
    assert app_state.sam.sam_current_scores == pytest.approx([0.7])
    assert np.array_equal(
        app_state.sam.sam_current_masks,
        np.array([[[0, 1], [0, 0]]], dtype=np.uint8),
    )


def test_add_box_prompt_passes_current_ui_label_to_controller(monkeypatch, tmp_path) -> None:
    app_state = AppState()
    image_path = tmp_path / "image.png"
    image_path.write_bytes(b"not-a-real-png")
    app_state.selection.selected_image_path = image_path
    manager = SAMManager(app_state)
    controller = _BoxAwareController()
    manager._current_controller = controller

    monkeypatch.setattr(manager, "is_model_ready", lambda: True)
    monkeypatch.setattr(
        manager,
        "_qimage_to_rgb_array",
        lambda _image: np.ones((2, 2, 3), dtype=np.uint8),
        raising=False,
    )

    manager.add_box_prompt(1.0, 2.0, 3.0, 4.0, "neg")

    assert controller.calls[0] == ("add_box_prompt", ((1.0, 2.0, 3.0, 4.0), "neg"))
    assert controller.calls[1] == ("set_text_prompt", "")
    assert controller.calls[2] == ("set_current_image", image_path)
    assert controller.calls[3] == ("perform_inference", None)


def test_select_model_tears_down_previous_controller(monkeypatch) -> None:
    class _TeardownController:
        def __init__(self) -> None:
            self.model = object()
            self.teardown_calls = 0

        def teardown(self) -> None:
            self.teardown_calls += 1

    class _NewController:
        def __init__(self) -> None:
            self.model = None

    app_state = AppState()
    manager = SAMManager(app_state)
    old_controller = _TeardownController()
    manager._current_controller = old_controller

    model_name = next(iter(SAM_MODELS_BY_DISPLAY_NAME.keys()))
    model_spec = SAM_MODELS_BY_DISPLAY_NAME[model_name]
    resolved_paths = {
        "encoder": Path("/tmp/model.encoder.onnx"),
        "decoder": Path("/tmp/model.decoder.onnx"),
    }

    monkeypatch.setattr(manager, "_ensure_license_accepted", lambda _window, _spec: True)
    monkeypatch.setattr(manager, "_is_model_already_loaded", lambda _spec: False)
    monkeypatch.setattr(manager, "_ensure_model_artifacts_available", lambda _window, _spec: resolved_paths)
    monkeypatch.setattr(manager, "_build_controller", lambda _spec, _paths: _NewController())
    monkeypatch.setattr(manager, "_start_init_async", lambda _window, _controller, _spec: None)

    assert manager.select_model(object(), model_name) is True
    assert old_controller.teardown_calls == 1
    assert manager._is_loading is True
    assert app_state.sam.sam_model == model_name
    assert model_spec.display_name == model_name


def test_shutdown_tears_down_current_controller() -> None:
    class _TeardownController:
        def __init__(self) -> None:
            self.model = object()
            self.teardown_calls = 0

        def teardown(self) -> None:
            self.teardown_calls += 1

    app_state = AppState()
    manager = SAMManager(app_state)
    controller = _TeardownController()
    manager._current_controller = controller
    manager._loaded_model_id = "sam2.1_hiera_tiny"

    manager.shutdown()

    assert controller.teardown_calls == 1
    assert manager._current_controller is None
    assert manager._loaded_model_id is None
