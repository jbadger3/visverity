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

    assert box_coords.shape == (1, 1, 4)
    assert box_labels.shape == (1, 1)
    assert box_masks.shape == (1, 1)
    assert np.array_equal(box_coords, np.zeros((1, 1, 4), dtype=np.float32))
    assert np.array_equal(box_labels, np.zeros((1, 1), dtype=np.int64))
    assert np.array_equal(box_masks, np.ones((1, 1), dtype=bool))