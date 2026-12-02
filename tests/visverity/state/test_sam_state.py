from __future__ import annotations

import subprocess
import sys

import numpy as np

from visverity.state.sam_state import SAMState


def test_app_state_imports_in_fresh_process() -> None:
    subprocess.run(
        [sys.executable, "-c", "from visverity.state.app_state import AppState"],
        check=True,
        capture_output=True,
        text=True,
    )


def test_sam_state_initializes_with_expected_defaults() -> None:
    state = SAMState()

    assert state.sam_model_id == ""
    assert state.sam_variant_id == ""
    assert state.sam_input_mode == "point"
    assert state.sam_point_label == "pos"
    assert state.sam_point_prompts == []
    assert state.sam_box_prompt is None
    assert state.sam_box_prompts == []
    assert state.sam_current_masks is None
    assert state.sam_current_scores == []
    assert state.sam_review_selection == []
    assert state.sam_review_active_mask_index is None
    assert state.sam_prompt == ""


def test_sam_model_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    model_changed_emitted = False
    test_model_name = "sam2.1"
    changed_emitted = False

    def on_model_changed(value: str) -> None:
        nonlocal model_changed_emitted
        model_changed_emitted = True
        assert value == test_model_name

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_model_id"

    state.modelChanged.connect(on_model_changed)
    state.changed.connect(on_changed)

    state.sam_model_id = test_model_name

    assert model_changed_emitted
    assert changed_emitted


def test_sam_variant_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    emitted: list[str] = []
    changed: list[str] = []
    state.variantChanged.connect(emitted.append)
    state.changed.connect(changed.append)

    state.sam_variant_id = "tiny"

    assert emitted == ["tiny"]
    assert changed == ["sam_variant_id"]


def test_sam_input_mode_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    input_mode_changed_emitted = False
    test_input_mode = "box"
    changed_emitted = False

    def on_input_mode_changed(value: str) -> None:
        nonlocal input_mode_changed_emitted
        input_mode_changed_emitted = True
        assert value == test_input_mode

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_input_mode"

    state.inputModeChanged.connect(on_input_mode_changed)
    state.changed.connect(on_changed)

    state.sam_input_mode = test_input_mode

    assert input_mode_changed_emitted
    assert changed_emitted


def test_sam_point_label_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    point_label_changed_emitted = False
    test_point_label = "neg"
    changed_emitted = False

    def on_point_label_changed(value: str) -> None:
        nonlocal point_label_changed_emitted
        point_label_changed_emitted = True
        assert value == test_point_label

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_point_label"

    state.pointLabelChanged.connect(on_point_label_changed)
    state.changed.connect(on_changed)

    state.sam_point_label = test_point_label

    assert point_label_changed_emitted
    assert changed_emitted


def test_sam_point_prompts_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    point_prompts_changed_emitted = False
    test_point_prompts = [(10.0, 20.0, "pos"), (30.0, 40.0, "neg")]
    changed_emitted = False

    def on_point_prompts_changed(value: list[tuple[float, float, str]]) -> None:
        nonlocal point_prompts_changed_emitted
        point_prompts_changed_emitted = True
        assert value == test_point_prompts

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_point_prompts"

    state.pointPromptsChanged.connect(on_point_prompts_changed)
    state.changed.connect(on_changed)

    state.sam_point_prompts = test_point_prompts

    assert point_prompts_changed_emitted
    assert changed_emitted


def test_sam_point_prompts_setter_overwrites_previous_points() -> None:
    state = SAMState()
    test_point_prompts_1 = [(10.0, 20.0, "pos")]
    test_point_prompts_2 = [(30.0, 40.0, "neg")]

    state.sam_point_prompts = test_point_prompts_1
    assert state.sam_point_prompts == test_point_prompts_1

    state.sam_point_prompts = test_point_prompts_2
    assert state.sam_point_prompts == test_point_prompts_2


def test_sam_box_prompt_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    box_prompt_changed_emitted = False
    test_box_prompt = (10.0, 20.0, 30.0, 40.0)
    changed_emitted = False

    def on_box_prompt_changed(value: tuple[float, float, float, float] | None) -> None:
        nonlocal box_prompt_changed_emitted
        box_prompt_changed_emitted = True
        assert value == test_box_prompt

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_box_prompt"

    state.boxPromptChanged.connect(on_box_prompt_changed)
    state.changed.connect(on_changed)

    state.sam_box_prompt = test_box_prompt

    assert box_prompt_changed_emitted
    assert changed_emitted


def test_sam_box_prompt_setter_overwrites_previous_box() -> None:
    state = SAMState()
    test_box_prompt_1 = (10.0, 20.0, 30.0, 40.0)
    test_box_prompt_2 = (50.0, 60.0, 70.0, 80.0)

    state.sam_box_prompt = test_box_prompt_1
    assert state.sam_box_prompt == test_box_prompt_1

    state.sam_box_prompt = test_box_prompt_2
    assert state.sam_box_prompt == test_box_prompt_2


def test_multiple_box_prompts_keep_latest_box_and_clear_together() -> None:
    state = SAMState()
    boxes = [(1.0, 2.0, 3.0, 4.0, "pos"), (5.0, 6.0, 7.0, 8.0, "neg")]
    emitted = []
    state.boxPromptChanged.connect(emitted.append)

    state.sam_box_prompts = boxes

    assert state.sam_box_prompts == boxes
    assert state.sam_box_prompt == (5.0, 6.0, 7.0, 8.0)
    assert emitted == [(5.0, 6.0, 7.0, 8.0)]
    boxes.clear()
    assert len(state.sam_box_prompts) == 2
    state.sam_box_prompts.clear()
    assert len(state.sam_box_prompts) == 2

    state.sam_box_prompt = None

    assert state.sam_box_prompts == []
    assert emitted[-1] is None


def test_sam_current_masks_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    current_mask_changed_emitted = False
    test_mask = np.array([[[0, 1], [1, 0]]], dtype=np.uint8)
    changed_emitted = False

    def on_current_masks_changed(value: np.ndarray | None) -> None:
        nonlocal current_mask_changed_emitted
        current_mask_changed_emitted = True
        assert np.array_equal(value, test_mask)

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_current_masks"

    state.currentMasksChanged.connect(on_current_masks_changed)
    state.changed.connect(on_changed)

    state.sam_current_masks = test_mask

    assert current_mask_changed_emitted
    assert changed_emitted


def test_sam_current_masks_setter_overwrites_previous_mask() -> None:
    state = SAMState()
    test_mask_1 = np.array([[[0, 1], [1, 0]]], dtype=np.uint8)
    test_mask_2 = np.array([[[1, 1], [0, 0]]], dtype=np.uint8)

    state.sam_current_masks = test_mask_1
    assert np.array_equal(state.sam_current_masks, test_mask_1)

    state.sam_current_masks = test_mask_2
    assert np.array_equal(state.sam_current_masks, test_mask_2)


def test_sam_current_scores_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    current_scores_changed_emitted = False
    test_scores = [0.75, 0.25]
    changed_emitted = False

    def on_current_scores_changed(value: list[float]) -> None:
        nonlocal current_scores_changed_emitted
        current_scores_changed_emitted = True
        assert value == test_scores

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_current_scores"

    state.currentScoresChanged.connect(on_current_scores_changed)
    state.changed.connect(on_changed)

    state.sam_current_scores = test_scores

    assert current_scores_changed_emitted
    assert changed_emitted


def test_sam_current_scores_setter_overwrites_previous_scores() -> None:
    state = SAMState()
    test_scores_1 = [0.85]
    test_scores_2 = [0.95, 0.65]

    state.sam_current_scores = test_scores_1
    assert state.sam_current_scores == test_scores_1

    state.sam_current_scores = test_scores_2
    assert state.sam_current_scores == test_scores_2


def test_sam_review_selection_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    review_selection_changed_emitted = False
    test_selection = [True, False, True]
    changed_emitted = False

    def on_review_selection_changed(value: list[bool]) -> None:
        nonlocal review_selection_changed_emitted
        review_selection_changed_emitted = True
        assert value == test_selection

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_review_selection"

    state.reviewSelectionChanged.connect(on_review_selection_changed)
    state.changed.connect(on_changed)

    state.sam_review_selection = test_selection

    assert review_selection_changed_emitted
    assert changed_emitted


def test_sam_review_selection_setter_overwrites_previous_values() -> None:
    state = SAMState()
    selection_1 = [True]
    selection_2 = [False, True]

    state.sam_review_selection = selection_1
    assert state.sam_review_selection == selection_1

    state.sam_review_selection = selection_2
    assert state.sam_review_selection == selection_2


def test_sam_review_active_mask_index_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    active_mask_changed_emitted = False
    changed_emitted = False

    def on_active_mask_changed(value: int | None) -> None:
        nonlocal active_mask_changed_emitted
        active_mask_changed_emitted = True
        assert value == 3

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_review_active_mask_index"

    state.reviewActiveMaskIndexChanged.connect(on_active_mask_changed)
    state.changed.connect(on_changed)

    state.sam_review_active_mask_index = 3

    assert state.sam_review_active_mask_index == 3
    assert active_mask_changed_emitted
    assert changed_emitted


def test_sam_review_active_mask_index_setter_normalizes_non_int_to_none() -> None:
    state = SAMState(sam_review_active_mask_index=5)
    assert state.sam_review_active_mask_index == 5

    state.sam_review_active_mask_index = None
    assert state.sam_review_active_mask_index is None


def test_sam_prompt_emits_signal_and_changed() -> None:
    state = SAMState()
    prompt_changed_emitted = False
    test_prompt = "Test prompt"
    changed_emitted = False

    def on_prompt_changed(value: str) -> None:
        nonlocal prompt_changed_emitted
        prompt_changed_emitted = True
        assert value == test_prompt

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_prompt"

    state.promptChanged.connect(on_prompt_changed)
    state.changed.connect(on_changed)

    state.sam_prompt = test_prompt

    assert prompt_changed_emitted
    assert changed_emitted


def test_sam_prompt_setter_overwrites_previous_prompt() -> None:
    state = SAMState()
    test_prompt_1 = "Test prompt 1"
    test_prompt_2 = "Test prompt 2"

    state.sam_prompt = test_prompt_1
    assert state.sam_prompt == test_prompt_1

    state.sam_prompt = test_prompt_2
    assert state.sam_prompt == test_prompt_2
