from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image
from PIL.Image import Resampling

from visverity.app_support import performance_trace as perf
from visverity.sam.sam2_controller import SAM2Controller


class _FakeOutputMeta:
    def __init__(self, name: str) -> None:
        self.name = name


class _FakeDecoderSession:
    def __init__(self, outputs: list[np.ndarray], output_names: list[str]) -> None:
        self._outputs = outputs
        self._output_names = output_names
        self.inputs_received: dict[str, np.ndarray] | None = None

    def run(self, _unused: Any, inputs: dict[str, np.ndarray]) -> list[np.ndarray]:
        self.inputs_received = inputs
        return self._outputs

    def get_outputs(self) -> list[_FakeOutputMeta]:
        return [_FakeOutputMeta(name) for name in self._output_names]


def _new_controller() -> SAM2Controller:
    return SAM2Controller(
        config="sam2_test",
        encoder_checkpoint_path=Path("/tmp/encoder.onnx"),
        decoder_checkpoint_path=Path("/tmp/decoder.onnx"),
    )


def test_prompt_helpers_add_and_clear() -> None:
    controller = _new_controller()

    controller.add_point_prompt((10.0, 20.0), "pos")
    controller.add_point_prompt((20.0, 30.0), "neg")
    controller.add_box_prompt((1.0, 2.0, 3.0, 4.0))

    assert controller.point_prompts == [(10.0, 20.0), (20.0, 30.0)]
    assert controller.point_prompt_labels == ["pos", "neg"]
    assert controller.box_prompts == [(1.0, 2.0, 3.0, 4.0)]

    controller.clear_prompts()
    assert controller.point_prompts == []
    assert controller.point_prompt_labels == []
    assert controller.box_prompts == []


def test_add_point_prompt_rejects_unknown_label() -> None:
    controller = _new_controller()

    with pytest.raises(ValueError, match="Point prompt label"):
        controller.add_point_prompt((10.0, 20.0), "maybe")


def test_set_model_returns_none_when_config_and_paths_are_unchanged() -> None:
    controller = _new_controller()
    result = controller.set_model(
        "sam2_test", Path("/tmp/encoder.onnx"), Path("/tmp/decoder.onnx")
    )
    assert result is None


def test_build_decoder_inputs_includes_points_and_latest_box(
    monkeypatch, tmp_path
) -> None:
    controller = _new_controller()
    controller.decoder_model = object()
    monkeypatch.setattr(
        controller,
        "load_image_from_path",
        lambda _image_path: np.zeros((16, 32, 3), dtype=np.uint8),
    )
    image_path = tmp_path / "frame.png"
    image_path.write_bytes(b"frame")
    controller.set_current_image(str(image_path))
    controller._preprocess_scale = 2.0
    controller._preprocess_pad_x = 3
    controller._preprocess_pad_y = 5

    controller.add_point_prompt((10.0, 20.0), "pos")
    controller.add_point_prompt((11.0, 21.0), "neg")
    controller.add_box_prompt((1.0, 2.0, 3.0, 4.0))

    encoder_outputs = {
        "image_embed": np.zeros((1, 256, 64, 64), dtype=np.float32),
        "high_res_feats_0": np.zeros((1, 32, 256, 256), dtype=np.float32),
        "high_res_feats_1": np.zeros((1, 64, 128, 128), dtype=np.float32),
    }

    inputs = controller._build_decoder_inputs(encoder_outputs)

    assert tuple(inputs["point_coords"].shape) == (1, 4, 2)
    assert tuple(inputs["point_labels"].shape) == (1, 4)
    # point labels (pos/neg) then box corner labels (2,3)
    assert np.array_equal(
        inputs["point_labels"], np.array([[1.0, 0.0, 2.0, 3.0]], dtype=np.float32)
    )


def test_select_decoder_output_prefers_exact_name() -> None:
    controller = _new_controller()
    output_by_name = {
        "iou_predictions": np.array([[0.9]], dtype=np.float32),
        "other": np.array([1], dtype=np.float32),
    }

    selected = controller._select_decoder_output(
        output_by_name=output_by_name,
        session_outputs=[output_by_name["other"], output_by_name["iou_predictions"]],
        exact_names=("iou_predictions",),
        fuzzy_tokens=("score",),
        predicate=lambda _value: True,
        fallback_index=1,
    )

    assert selected is output_by_name["iou_predictions"]


def test_predict_requires_image_and_prompts(monkeypatch, tmp_path) -> None:
    controller = _new_controller()
    controller.decoder_model = object()

    with pytest.raises(RuntimeError, match="No current image"):
        controller.predict()

    monkeypatch.setattr(
        controller,
        "load_image_from_path",
        lambda _image_path: np.zeros((10, 10, 3), dtype=np.uint8),
    )
    image_path = tmp_path / "frame.png"
    image_path.write_bytes(b"frame")
    controller.set_current_image(str(image_path))
    with pytest.raises(ValueError, match="At least one point or box prompt"):
        controller.predict()


def test_predict_returns_masks_scores_and_outputs(
    monkeypatch, tmp_path, caplog
) -> None:
    controller = _new_controller()
    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")

    fake_decoder = _FakeDecoderSession(
        outputs=[
            np.array([[[[0.0, 1.0], [1.0, 0.0]]]], dtype=np.float32),
            np.array([[0.25]], dtype=np.float32),
        ],
        output_names=["masks", "iou_predictions"],
    )
    controller.decoder_model = fake_decoder

    monkeypatch.setattr(
        controller,
        "load_image_from_path",
        lambda _image_path: np.zeros((10, 10, 3), dtype=np.uint8),
    )
    image_path = tmp_path / "frame.png"
    image_path.write_bytes(b"frame")
    controller.set_current_image(str(image_path))
    controller.add_point_prompt((1.0, 2.0), "pos")

    monkeypatch.setattr(
        controller,
        "_run_encoder",
        lambda: {
            "image_embed": np.zeros((1, 256, 64, 64), dtype=np.float32),
            "high_res_feats_0": np.zeros((1, 32, 256, 256), dtype=np.float32),
            "high_res_feats_1": np.zeros((1, 64, 128, 128), dtype=np.float32),
        },
    )
    monkeypatch.setattr(
        controller, "_resize_masks_to_original", lambda masks_raw: masks_raw
    )

    with (
        caplog.at_level(logging.INFO, logger="visverity.performance"),
        perf.request_context(42),
    ):
        result = controller.predict()

    assert set(result.keys()) == {"masks", "scores", "outputs"}
    assert isinstance(result["masks"], np.ndarray)
    assert isinstance(result["scores"], np.ndarray)
    assert "masks" in result["outputs"]
    named_outputs = controller.get_prediction_outputs(result)
    assert {"masks", "scores", "decoder:masks", "decoder:iou_predictions"} <= set(
        named_outputs
    )
    assert np.array_equal(
        named_outputs["masks"], controller.extract_masks_from_prediction(result)[0]
    )
    assert fake_decoder.inputs_received is not None
    assert "point_coords" in fake_decoder.inputs_received
    timings = {
        record.fields["event"]: record.fields
        for record in caplog.records
        if hasattr(record, "fields")
    }
    for event in ("sam2.mask_morphology", "sam2.mask_resize"):
        assert timings[event]["request_id"] == 42
        assert timings[event]["status"] == "ok"
        assert timings[event]["duration_ms"] >= 0


@pytest.mark.parametrize("image_shape", [(19, 26), (3, 4), (12, 4)])
def test_resize_masks_uses_bilinear_after_removing_letterbox(
    monkeypatch, tmp_path, image_shape: tuple[int, int]
) -> None:
    controller = _new_controller()
    monkeypatch.setattr(
        controller,
        "load_image_from_path",
        lambda _path: np.zeros((*image_shape, 3), dtype=np.uint8),
    )
    controller.set_current_image(str(tmp_path / "frame.png"))
    controller._original_image_height, controller._original_image_width = image_shape
    controller._preprocess_pad_y = 256
    controller._preprocess_resized_width = 1024
    controller._preprocess_resized_height = 512
    masks = np.linspace(-1, 1, 128, dtype=np.float32).reshape(1, 2, 8, 8)

    resized = controller._resize_masks_to_original(masks)

    for index in range(2):
        expected = np.asarray(
            Image.fromarray(masks[0, index, 2:6]).resize(
                (image_shape[1], image_shape[0]), Resampling.BILINEAR
            )
        )
        np.testing.assert_array_equal(resized[0, index], expected)


def test_image_path_controls_encoder_cache(monkeypatch, tmp_path) -> None:
    controller = _new_controller()
    controller.encoder_model = object()
    first_path = str(tmp_path / "first.png")
    second_path = str(tmp_path / "second.png")
    encoder_runs = []
    monkeypatch.setattr(
        controller,
        "load_image_from_path",
        lambda _path: np.zeros((2, 2, 3), dtype=np.uint8),
    )
    monkeypatch.setattr(
        controller, "_run_encoder", lambda: encoder_runs.append(True) or {}
    )

    controller.set_current_image(first_path)
    first_outputs = controller._encoder_outputs
    controller.set_current_image(first_path)
    assert controller._encoder_outputs is first_outputs
    assert len(encoder_runs) == 1

    controller.set_current_image(second_path)
    assert len(encoder_runs) == 2


def test_extract_masks_from_prediction_normalizes_dict_payload() -> None:
    controller = _new_controller()

    masks, scores = controller.extract_masks_from_prediction(
        {
            "masks": np.asarray([[[1.0, -1.0], [0.5, -0.25]]], dtype=np.float32),
            "scores": np.asarray([0.8], dtype=np.float32),
        }
    )

    assert masks is not None
    assert masks.shape == (1, 2, 2)
    assert masks.dtype == np.uint8
    assert np.array_equal(masks, np.asarray([[[1, 0], [1, 0]]], dtype=np.uint8))
    assert scores is not None
    assert np.array_equal(scores, np.asarray([0.8], dtype=np.float32))
