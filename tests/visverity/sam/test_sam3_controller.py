from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image
from PIL.Image import Resampling

from visverity.sam.sam3_controller import SAM3Controller
from visverity.state.sam_preview_masks import CroppedPreviewMasks


class _FakeTextEncoderSession:
    def __init__(self) -> None:
        self.last_feed: dict[str, np.ndarray] | None = None

    def get_outputs(self) -> list[SimpleNamespace]:
        return [
            SimpleNamespace(name="text_features"),
            SimpleNamespace(name="text_mask"),
        ]

    def run(self, _outputs: None, feed: dict[str, np.ndarray]) -> list[np.ndarray]:
        self.last_feed = dict(feed)
        return [
            np.asarray([[[1.0, 2.0], [3.0, 4.0]]], dtype=np.float32),
            np.asarray([[True, False]], dtype=bool),
        ]


class _FakeDecoderSession:
    def __init__(self, input_names: list[str], box_slots: int | str = "N") -> None:
        self._input_names = list(input_names)
        self._box_slots = box_slots
        self.last_feed: dict[str, np.ndarray] | None = None

    def get_inputs(self) -> list[SimpleNamespace]:
        return [
            SimpleNamespace(name=name, shape=[1, self._box_slots, 4])
            if name == "input_boxes"
            else SimpleNamespace(name=name, shape=[1, self._box_slots])
            for name in self._input_names
        ]

    def get_outputs(self) -> list[SimpleNamespace]:
        return [SimpleNamespace(name="pred_masks")]

    def run(self, _outputs: None, feed: dict[str, np.ndarray]) -> list[np.ndarray]:
        self.last_feed = dict(feed)
        return [np.zeros((1, 1, 4, 4), dtype=np.float32)]


def _make_controller() -> SAM3Controller:
    repo_root = Path(__file__).resolve().parents[3]
    placeholder = repo_root / "README.md"
    return SAM3Controller(
        image_encoder_checkpoint_path=placeholder,
        image_encoder_data_path=placeholder,
        language_encoder_checkpoint_path=placeholder,
        language_encoder_data_path=placeholder,
        decoder_checkpoint_path=placeholder,
        decoder_data_path=placeholder,
    )


def test_image_path_controls_encoder_cache(monkeypatch, tmp_path) -> None:
    controller = _make_controller()
    controller.image_encoder_model = object()
    first_path = str(tmp_path / "first.png")
    second_path = str(tmp_path / "second.png")
    encoder_runs = []
    monkeypatch.setattr(
        controller,
        "load_image_from_path",
        lambda _path: np.zeros((2, 2, 3), dtype=np.uint8),
    )
    monkeypatch.setattr(
        controller, "_run_image_encoder", lambda: encoder_runs.append(True) or {}
    )

    controller.set_current_image(first_path)
    first_outputs = controller._image_encoder_outputs
    controller.set_current_image(first_path)
    assert controller._image_encoder_outputs is first_outputs
    assert len(encoder_runs) == 1

    controller.set_current_image(second_path)
    assert len(encoder_runs) == 2


def test_build_decoder_box_inputs_uses_no_box_token_when_no_prompts() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((64, 128, 3), dtype=np.uint8)

    input_boxes, input_boxes_labels = controller._build_decoder_box_inputs()

    assert input_boxes.shape == (1, 1, 4)
    assert input_boxes_labels.shape == (1, 1)
    assert np.array_equal(input_boxes, np.zeros((1, 1, 4), dtype=np.float32))
    assert np.array_equal(input_boxes_labels, np.asarray([[-10]], dtype=np.int64))


def test_build_decoder_box_inputs_keeps_dynamic_box_count() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((100, 200, 3), dtype=np.uint8)
    controller.add_box_prompt((0.0, 0.0, 20.0, 20.0))
    controller.add_box_prompt((50.0, 25.0, 150.0, 75.0))

    input_boxes, input_boxes_labels = controller._build_decoder_box_inputs()

    assert input_boxes.shape == (1, 2, 4)
    assert input_boxes_labels.shape == (1, 2)
    assert np.array_equal(input_boxes_labels, np.asarray([[1, 1]], dtype=np.int64))
    assert np.allclose(
        input_boxes[0, 1],
        np.asarray([0.5, 0.5, 0.5, 0.5], dtype=np.float32),
    )


def test_build_decoder_box_inputs_maps_negative_box_label_to_zero() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((100, 200, 3), dtype=np.uint8)
    controller.add_box_prompt((10.0, 10.0, 40.0, 40.0), "neg")

    input_boxes, input_boxes_labels = controller._build_decoder_box_inputs()

    assert input_boxes.shape == (1, 1, 4)
    assert input_boxes_labels.shape == (1, 1)
    assert np.array_equal(input_boxes_labels, np.asarray([[0]], dtype=np.int64))


def test_build_decoder_box_inputs_can_cap_to_single_recent_prompt() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((100, 200, 3), dtype=np.uint8)
    controller.add_box_prompt((0.0, 0.0, 20.0, 20.0))
    controller.add_box_prompt((50.0, 25.0, 150.0, 75.0))

    input_boxes, input_boxes_labels = controller._build_decoder_box_inputs(max_boxes=1)

    assert input_boxes.shape == (1, 1, 4)
    assert input_boxes_labels.shape == (1, 1)
    assert np.array_equal(input_boxes_labels, np.asarray([[1]], dtype=np.int64))
    assert np.allclose(
        input_boxes[0, 0],
        np.asarray([0.5, 0.5, 0.5, 0.5], dtype=np.float32),
    )


@pytest.mark.parametrize("box_slots", [1, 20, "N"])
@pytest.mark.parametrize("prompt_count", [0, 1, 2, 20, 21])
def test_run_decoder_matches_box_slots_and_pads_unused_labels(
    box_slots: int | str, prompt_count: int
) -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((100, 200, 3), dtype=np.uint8)
    decoder = _FakeDecoderSession(
        ["input_boxes", "input_boxes_labels"], box_slots=box_slots
    )
    controller.decoder_model = decoder
    for prompt_index in range(prompt_count):
        controller.add_box_prompt(
            (float(prompt_index), 10.0, float(prompt_index + 10), 30.0),
            "pos" if prompt_index % 2 == 0 else "neg",
        )

    controller._run_decoder({}, {})

    assert decoder.last_feed is not None
    boxes = decoder.last_feed["input_boxes"]
    labels = decoder.last_feed["input_boxes_labels"]
    slots = box_slots if isinstance(box_slots, int) else max(1, min(20, prompt_count))
    used = min(prompt_count, slots)
    assert boxes.shape == (1, slots, 4)
    assert labels.shape == (1, slots)
    assert boxes.dtype == np.float32
    assert labels.dtype == np.int64
    assert labels[0, :used].tolist() == [
        1 if prompt_index % 2 == 0 else 0
        for prompt_index in range(prompt_count - used, prompt_count)
    ]
    assert np.all(labels[0, used:] == -10)
    assert np.all(boxes[0, used:] == 0)
    if used:
        first_prompt = controller.box_prompts[-used][0]
        assert np.allclose(
            boxes[0, 0], controller._normalize_xyxy_box(first_prompt, 200, 100)
        )


@pytest.mark.parametrize("box_slots,label_slots", [(20, 10), (0, 0), (-1, -1)])
def test_run_decoder_rejects_incompatible_box_slot_counts(
    box_slots: int, label_slots: int
) -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((100, 200, 3), dtype=np.uint8)
    controller.decoder_model = SimpleNamespace(
        get_inputs=lambda: [
            SimpleNamespace(name="input_boxes", shape=[1, box_slots, 4]),
            SimpleNamespace(name="input_boxes_labels", shape=[1, label_slots]),
        ]
    )

    with pytest.raises(RuntimeError, match="incompatible slot counts"):
        controller._run_decoder({}, {})


def test_run_language_encoder_transforms_text_prompt_into_input_ids_and_mask() -> None:
    controller = _make_controller()
    fake_session = _FakeTextEncoderSession()
    controller.language_encoder_model = fake_session
    controller.set_text_prompt("foreground tree")

    outputs = controller._run_language_encoder()

    assert fake_session.last_feed is not None
    assert "input_ids" in fake_session.last_feed
    assert "attention_mask" in fake_session.last_feed
    assert fake_session.last_feed["input_ids"].shape == (1, 32)
    assert fake_session.last_feed["input_ids"].dtype == np.int64
    assert fake_session.last_feed["attention_mask"].shape == (1, 32)
    assert fake_session.last_feed["attention_mask"].dtype == np.int64
    assert set(outputs.keys()) == {"text_features", "text_mask"}


def test_run_decoder_passes_text_and_box_inputs_to_decoder() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((64, 128, 3), dtype=np.uint8)
    decoder = _FakeDecoderSession(
        [
            "fpn_feat_0",
            "fpn_feat_1",
            "fpn_feat_2",
            "fpn_pos_2",
            "text_features",
            "text_mask",
            "input_boxes",
            "input_boxes_labels",
        ]
    )
    controller.decoder_model = decoder

    image_outputs = {
        "fpn_feat_0": np.zeros((1, 256, 288, 288), dtype=np.float64),
        "fpn_feat_1": np.zeros((1, 256, 144, 144), dtype=np.float64),
        "fpn_feat_2": np.zeros((1, 256, 72, 72), dtype=np.float64),
        "fpn_pos_2": np.zeros((1, 256, 72, 72), dtype=np.float64),
    }
    language_outputs = {
        "text_features": np.asarray([[[1.0, 2.0], [3.0, 4.0]]], dtype=np.float64),
        "text_mask": np.asarray([[1, 0]], dtype=np.int64),
    }

    controller._run_decoder(image_outputs, language_outputs)

    assert decoder.last_feed is not None
    assert "input_boxes" in decoder.last_feed
    assert "input_boxes_labels" in decoder.last_feed
    assert "text_features" in decoder.last_feed
    assert "text_mask" in decoder.last_feed
    assert decoder.last_feed["input_boxes"].shape == (1, 1, 4)
    assert decoder.last_feed["input_boxes_labels"].shape == (1, 1)
    assert decoder.last_feed["input_boxes_labels"][0, 0] == -10
    assert decoder.last_feed["text_features"].dtype == np.float32
    assert decoder.last_feed["text_mask"].dtype == bool


def test_normalize_decoder_masks_to_original_keeps_original_shape() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((64, 128, 3), dtype=np.uint8)

    masks = np.zeros((2, 64, 128), dtype=np.uint8)
    masks[0, 10:20, 30:40] = 1

    normalized = controller._normalize_decoder_masks_to_original(masks)

    assert normalized.shape == (2, 64, 128)
    assert normalized.dtype == bool
    assert bool(normalized[0, 15, 35]) is True


def test_normalize_decoder_masks_to_original_handles_letterboxed_encoder_shape() -> (
    None
):
    controller = _make_controller()
    controller.current_image = np.zeros((100, 200, 3), dtype=np.uint8)

    controller._preprocess_pad_x = 0
    controller._preprocess_pad_y = 252
    controller._preprocess_resized_width = 1008
    controller._preprocess_resized_height = 504

    masks = np.zeros((1, 1008, 1008), dtype=np.uint8)
    masks[0, 252:756, 0:1008] = 1

    normalized = controller._normalize_decoder_masks_to_original(masks)

    assert normalized.shape == (1, 100, 200)
    assert normalized.dtype == bool
    assert np.array_equal(normalized[0], np.ones((100, 200), dtype=bool))


def test_extract_masks_from_prediction_applies_sigmoid_and_presence_score() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((8, 12, 3), dtype=np.uint8)
    controller._POSTPROCESS_CONF_THRESHOLD = 0.6

    prediction = {
        "pred_masks": np.asarray(
            [
                [
                    [[2.0, -2.0], [-2.0, 2.0]],
                    [[-2.0, -2.0], [-2.0, -2.0]],
                ]
            ],
            dtype=np.float32,
        ),
        "pred_boxes": np.tile(np.asarray([0.5, 0.5, 1.0, 1.0]), (1, 2, 1)),
        "pred_logits": np.asarray([[2.0, -4.0]], dtype=np.float32),
        "presence_logits": np.asarray([[2.0]], dtype=np.float32),
    }

    masks, scores = controller.extract_masks_from_prediction(prediction)

    assert masks is not None
    assert scores is not None
    assert masks.shape == (1, 8, 12)
    assert masks.dtype == np.uint8
    assert scores.shape == (1,)
    assert float(scores[0]) > 0.6
    assert int(masks.sum()) > 0
    compact = CroppedPreviewMasks.from_outputs(
        controller.get_prediction_outputs(prediction)
    )
    np.testing.assert_array_equal(masks[0], compact.full_mask(0))


def test_default_crops_preserve_candidate_order_and_letterbox_coordinates() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((40, 80, 3), dtype=np.uint8)
    controller._preprocess_pad_y = 252
    controller._preprocess_resized_width = 1008
    controller._preprocess_resized_height = 504
    prediction = {
        "pred_masks": np.asarray(
            [[np.ones((8, 8)), np.ones((8, 8)), -np.ones((8, 8))]],
            dtype=np.float32,
        ),
        "pred_logits": np.asarray([[-4.0, 2.0, 2.0]], dtype=np.float32),
        "pred_boxes": np.asarray(
            [[[0.1, 0.1, 0.1, 0.1], [0.5, 0.5, 0.25, 0.25], [0.5, 0.5, 0.25, 0.25]]],
            dtype=np.float32,
        ),
    }

    outputs = controller.get_prediction_outputs(prediction)
    previews = CroppedPreviewMasks.from_outputs(outputs)

    assert len(previews) == 2
    assert previews.image_shape == (40, 80)
    assert previews.origins[0] == (0, 0)
    assert previews.crops[0].shape == (40, 80)
    assert np.all(previews.crops[0] == 1)
    assert previews.crops[1].size == 0
    assert outputs["scores"].shape == (2,)
    assert "masks" not in outputs
    assert "decoder:pred_masks" not in outputs


def test_default_crops_do_not_depend_on_predicted_boxes() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((8, 8, 3), dtype=np.uint8)
    prediction = {"pred_masks": np.ones((1, 1, 4, 4), dtype=np.float32)}
    without_box = controller.get_prediction_outputs(prediction)
    prediction["pred_boxes"] = np.asarray([[[0.5, 0.5, 0.0, 0.2]]], dtype=np.float32)
    with_box = controller.get_prediction_outputs(prediction)
    np.testing.assert_array_equal(
        CroppedPreviewMasks.from_outputs(without_box).full_mask(0),
        CroppedPreviewMasks.from_outputs(with_box).full_mask(0),
    )


def test_default_crops_preserve_order_and_foreground_bounds() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((4, 4, 3), dtype=np.uint8)
    masks = np.asarray(
        [
            [[1, -1, 0, -1], [-1, -1, -1, -1], [-1, -1, 1, -1], [-1] * 4],
            [[-1] * 4] * 4,
            [[1] * 4] * 4,
            [[-1] * 4, [-1] * 4, [-1] * 4, [-1, -1, -1, 1]],
        ],
        dtype=np.float32,
    )
    prediction = {
        "pred_masks": masks[None, ...],
        "pred_boxes": np.tile(np.asarray([0.5, 0.5, 1.0, 1.0]), (1, 4, 1)),
        "pred_logits": np.full((1, 4), 2.0, dtype=np.float32),
    }

    previews = CroppedPreviewMasks.from_outputs(
        controller.get_prediction_outputs(prediction)
    )

    assert previews.origins == ((0, 0), (0, 0), (0, 0), (3, 3))
    assert previews.crops[1].size == 0
    for index, mask in enumerate(masks):
        np.testing.assert_array_equal(previews.full_mask(index), mask > 0)


@pytest.mark.parametrize("legacy_setting", [None, "0"])
def test_sam3_uses_cropped_interpolation_without_an_opt_in(
    monkeypatch, legacy_setting
) -> None:
    if legacy_setting is None:
        monkeypatch.delenv("VISVERITY_SAM3_CROPPED_INTERPOLATION", raising=False)
    else:
        monkeypatch.setenv("VISVERITY_SAM3_CROPPED_INTERPOLATION", legacy_setting)
    controller = _make_controller()
    controller.current_image = np.zeros((10, 10, 3), dtype=np.uint8)
    prediction = {
        "pred_masks": np.ones((1, 1, 4, 4), dtype=np.float32),
        "pred_boxes": np.asarray([[[0.5, 0.5, 0.2, 0.2]]], dtype=np.float32),
    }

    outputs = controller.get_prediction_outputs(prediction)
    previews = CroppedPreviewMasks.from_outputs(outputs)
    assert previews.origins == ((0, 0),)
    assert previews.crops[0].shape == (10, 10)
    assert previews.full_mask(0).sum() == 100
    assert "masks" not in outputs


@pytest.mark.parametrize("image_shape", [(48, 80), (3, 5), (8, 8)])
def test_mask_derived_crops_preserve_disconnected_foreground(
    image_shape: tuple[int, int],
) -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((*image_shape, 3), dtype=np.uint8)
    masks = np.full((3, 8, 8), -2.0, dtype=np.float32)
    masks[0, 0:2, 0:2] = 4
    masks[0, 6:8, 6:8] = 4
    masks[1, 3:5, 4:6] = 4
    prediction = {
        "pred_masks": masks[None],
        "pred_boxes": np.tile(np.asarray([0.5, 0.5, 0.1, 0.1]), (1, 3, 1)),
        "pred_logits": np.asarray([[2.0, -4.0, 1.0]], dtype=np.float32),
    }

    outputs = controller.get_prediction_outputs(prediction)
    previews = CroppedPreviewMasks.from_outputs(outputs)

    assert len(previews) == 2
    assert previews.crops[1].size == 0
    assert outputs["scores"][0] > outputs["scores"][1]
    for index, mask in enumerate(masks[[0, 2]]):
        expected = (
            np.asarray(
                Image.fromarray(mask).resize(
                    (image_shape[1], image_shape[0]), Resampling.BILINEAR
                )
            )
            > 0
        )
        np.testing.assert_array_equal(previews.full_mask(index), expected)


def test_mask_derived_crop_excludes_letterbox_padding() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((40, 80, 3), dtype=np.uint8)
    controller._preprocess_pad_y = 252
    controller._preprocess_resized_width = 1008
    controller._preprocess_resized_height = 504
    mask = np.full((8, 8), -2.0, dtype=np.float32)
    mask[0, :] = 4
    mask[3:5, 1:3] = 4
    mask[5, 7] = 4

    previews = CroppedPreviewMasks.from_outputs(
        controller.get_prediction_outputs({"pred_masks": mask[None, None]})
    )
    expected = (
        np.asarray(Image.fromarray(mask[2:6]).resize((80, 40), Resampling.BILINEAR)) > 0
    )
    np.testing.assert_array_equal(previews.full_mask(0), expected)


def test_mask_derived_crop_interpolates_logits_before_thresholding() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((1, 12, 3), dtype=np.uint8)
    mask = np.asarray([[[[1.0, -0.1]]]], dtype=np.float32)

    previews = CroppedPreviewMasks.from_outputs(
        controller.get_prediction_outputs({"pred_masks": mask})
    )

    np.testing.assert_array_equal(
        previews.full_mask(0), [[1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0]]
    )


def test_prediction_candidates_avoid_copy_when_all_masks_kept() -> None:
    controller = _make_controller()
    masks = np.arange(48, dtype=np.float32).reshape(1, 3, 4, 4)
    prediction = {
        "pred_masks": masks,
        "pred_logits": np.asarray([[2.0, 2.0, 2.0]], dtype=np.float32),
    }

    candidates = controller._prediction_candidates(prediction)
    assert candidates is not None
    kept, _, keep = candidates
    assert np.all(keep)
    assert np.shares_memory(kept, masks)
    np.testing.assert_array_equal(kept, masks[0])

    prediction["pred_logits"] = np.asarray([[2.0, -4.0, 1.0]], dtype=np.float32)
    candidates = controller._prediction_candidates(prediction)
    assert candidates is not None
    kept, _, keep = candidates
    np.testing.assert_array_equal(keep, [True, False, True])
    np.testing.assert_array_equal(kept, masks[0, [0, 2]])


def test_prediction_without_scores_above_threshold_returns_empty_outputs(
    monkeypatch,
) -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((8, 12, 3), dtype=np.uint8)
    controller._POSTPROCESS_CONF_THRESHOLD = 0.5
    prediction = {
        "pred_masks": np.ones((1, 3, 4, 4), dtype=np.float32),
        "pred_logits": np.asarray([[-4.0, -1.0, 0.0]], dtype=np.float32),
    }
    monkeypatch.setattr(
        Image,
        "fromarray",
        lambda *_args, **_kwargs: pytest.fail("No mask should be interpolated"),
    )

    outputs = controller.get_prediction_outputs(prediction)

    assert len(CroppedPreviewMasks.from_outputs(outputs)) == 0
    assert outputs["mask_crop_pixels"].shape == (0,)
    assert outputs["mask_crop_bounds"].shape == (0, 4)
    assert outputs["scores"].shape == (0,)
    assert controller.extract_masks_from_prediction(prediction) == (None, None)


def test_predict_skips_runtime_when_no_box_or_text_prompts(monkeypatch) -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((8, 12, 3), dtype=np.uint8)
    controller.image_encoder_model = object()
    controller.language_encoder_model = object()
    controller.decoder_model = object()

    monkeypatch.setattr(
        controller,
        "_run_image_encoder",
        lambda: (_ for _ in ()).throw(RuntimeError("encoder should not run")),
    )
    monkeypatch.setattr(
        controller,
        "_run_language_encoder",
        lambda: (_ for _ in ()).throw(RuntimeError("text encoder should not run")),
    )
    monkeypatch.setattr(
        controller,
        "_run_decoder",
        lambda _img, _txt: (_ for _ in ()).throw(
            RuntimeError("decoder should not run")
        ),
    )

    prediction = controller.predict()

    assert isinstance(prediction, dict)
    assert np.asarray(prediction["pred_masks"]).shape == (1, 0, 8, 12)
    assert np.asarray(prediction["pred_boxes"]).shape == (1, 0, 4)
    assert np.asarray(prediction["pred_logits"]).shape == (1, 0)
    outputs = controller.get_prediction_outputs(prediction)
    assert len(CroppedPreviewMasks.from_outputs(outputs)) == 0
    assert outputs["scores"].size == 0
