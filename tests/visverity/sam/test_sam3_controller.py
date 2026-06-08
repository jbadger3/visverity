from __future__ import annotations

from pathlib import Path

import numpy as np

from visverity.sam.sam3_controller import SAM3Controller


def _make_controller() -> SAM3Controller:
    repo_root = Path(__file__).resolve().parents[3]
    placeholder = repo_root / "README.md"
    return SAM3Controller(
        config_path=placeholder,
        image_encoder_checkpoint_path=placeholder,
        image_encoder_data_path=placeholder,
        language_encoder_checkpoint_path=placeholder,
        language_encoder_data_path=placeholder,
        decoder_checkpoint_path=placeholder,
        decoder_data_path=placeholder,
    )


def test_build_decoder_box_inputs_allows_text_only_prompting() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((64, 128, 3), dtype=np.uint8)
    controller.set_text_prompt("foreground tree")

    box_coords, box_labels, box_masks = controller._build_decoder_box_inputs()

    assert box_coords.shape == (10, 1, 4)
    assert box_labels.shape == (10, 1)
    assert box_masks.shape == (1, 10)
    assert np.array_equal(box_coords, np.zeros((10, 1, 4), dtype=np.float32))
    assert np.array_equal(box_labels, np.ones((10, 1), dtype=np.int64))
    assert np.array_equal(box_masks, np.ones((1, 10), dtype=bool))


def test_build_decoder_point_inputs_allows_text_only_prompting() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((64, 128, 3), dtype=np.uint8)
    controller.set_text_prompt("foreground tree")

    point_coords, point_labels, point_masks = controller._build_decoder_point_inputs()

    assert point_coords.shape == (20, 1, 2)
    assert point_labels.shape == (20, 1)
    assert point_masks.shape == (1, 20)
    assert np.array_equal(point_coords, np.zeros((20, 1, 2), dtype=np.float32))
    assert np.array_equal(point_labels, np.zeros((20, 1), dtype=np.int64))
    assert np.array_equal(point_masks, np.ones((1, 20), dtype=bool))


def test_build_decoder_point_inputs_maps_pos_and_neg_labels() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((100, 200, 3), dtype=np.uint8)
    controller.add_point_prompt((100.0, 50.0), "pos")
    controller.add_point_prompt((0.0, 0.0), "negative")

    point_coords, point_labels, point_masks = controller._build_decoder_point_inputs()

    assert point_coords.shape == (20, 1, 2)
    assert point_labels.shape == (20, 1)
    assert point_masks.shape == (1, 20)
    assert np.allclose(point_coords[0, 0], np.asarray([0.5, 0.5], dtype=np.float32))
    assert np.allclose(point_coords[1, 0], np.asarray([0.0, 0.0], dtype=np.float32))
    assert np.array_equal(point_labels[0:2], np.asarray([[1], [0]], dtype=np.int64))
    assert np.array_equal(point_labels[2:], np.zeros((18, 1), dtype=np.int64))
    assert np.array_equal(point_masks[:, 0:2], np.zeros((1, 2), dtype=bool))
    assert np.array_equal(point_masks[:, 2:], np.ones((1, 18), dtype=bool))


def test_build_decoder_point_inputs_can_cap_to_single_recent_prompt() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((100, 200, 3), dtype=np.uint8)
    controller.add_point_prompt((10.0, 10.0), "pos")
    controller.add_point_prompt((40.0, 20.0), "neg")

    point_coords, point_labels, point_masks = controller._build_decoder_point_inputs(max_points=1)

    assert point_coords.shape == (20, 1, 2)
    assert point_labels.shape == (20, 1)
    assert point_masks.shape == (1, 20)
    assert np.allclose(point_coords[0, 0], np.asarray([0.2, 0.2], dtype=np.float32))
    assert np.array_equal(point_labels[0:1], np.asarray([[0]], dtype=np.int64))
    assert np.array_equal(point_labels[1:], np.zeros((19, 1), dtype=np.int64))
    assert np.array_equal(point_masks[:, 0:1], np.zeros((1, 1), dtype=bool))
    assert np.array_equal(point_masks[:, 1:], np.ones((1, 19), dtype=bool))


def test_build_decoder_box_inputs_can_cap_to_single_recent_prompt() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((100, 200, 3), dtype=np.uint8)
    controller.add_box_prompt((0.0, 0.0, 20.0, 20.0))
    controller.add_box_prompt((50.0, 25.0, 150.0, 75.0))

    box_coords, box_labels, box_masks = controller._build_decoder_box_inputs(max_boxes=1)

    assert box_coords.shape == (10, 1, 4)
    assert box_labels.shape == (10, 1)
    assert box_masks.shape == (1, 10)
    assert np.allclose(
        box_coords[0, 0],
        np.asarray([0.5, 0.5, 0.5, 0.5], dtype=np.float32),
    )
    assert np.array_equal(box_labels, np.ones((10, 1), dtype=np.int64))
    assert np.array_equal(box_masks[:, 0:1], np.zeros((1, 1), dtype=bool))
    assert np.array_equal(box_masks[:, 1:], np.ones((1, 9), dtype=bool))


def test_build_decoder_point_inputs_can_pad_to_fixed_budget() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((100, 200, 3), dtype=np.uint8)
    controller.add_point_prompt((100.0, 50.0), "pos")

    point_coords, point_labels, point_masks = controller._build_decoder_point_inputs(fixed_points=3)

    assert point_coords.shape == (3, 1, 2)
    assert point_labels.shape == (3, 1)
    assert point_masks.shape == (1, 3)
    assert np.allclose(point_coords[0, 0], np.asarray([0.5, 0.5], dtype=np.float32))
    assert np.array_equal(point_coords[1:, 0], np.zeros((2, 2), dtype=np.float32))
    assert np.array_equal(point_labels, np.asarray([[1], [0], [0]], dtype=np.int64))
    assert np.array_equal(point_masks, np.asarray([[False, True, True]], dtype=bool))


def test_build_decoder_box_inputs_can_pad_to_fixed_budget() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((100, 200, 3), dtype=np.uint8)

    box_coords, box_labels, box_masks = controller._build_decoder_box_inputs(fixed_boxes=1)

    assert box_coords.shape == (1, 1, 4)
    assert box_labels.shape == (1, 1)
    assert box_masks.shape == (1, 1)
    assert np.array_equal(box_coords, np.zeros((1, 1, 4), dtype=np.float32))
    assert np.array_equal(box_labels, np.ones((1, 1), dtype=np.int64))
    assert np.array_equal(box_masks, np.ones((1, 1), dtype=bool))


def test_normalize_decoder_masks_to_original_keeps_original_shape() -> None:
    controller = _make_controller()
    controller.current_image = np.zeros((64, 128, 3), dtype=np.uint8)

    masks = np.zeros((2, 64, 128), dtype=np.uint8)
    masks[0, 10:20, 30:40] = 1

    normalized = controller._normalize_decoder_masks_to_original(masks)

    assert normalized.shape == (2, 64, 128)
    assert normalized.dtype == bool
    assert bool(normalized[0, 15, 35]) is True


def test_normalize_decoder_masks_to_original_handles_letterboxed_encoder_shape() -> None:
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