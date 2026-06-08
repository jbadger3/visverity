from __future__ import annotations

import numpy as np

from visverity.state.sam_state import SAMState

def test_sam_state_initializes_with_expected_defaults() -> None:
    state = SAMState()

    assert state.sam_model == "No model selected"
    assert state.sam_input_mode == "point"
    assert state.sam_point_label == "pos"
    assert state.sam_point_prompts == []
    assert state.sam_box_prompt is None
    assert state.sam_current_masks is None
    assert state.sam_current_score is None
    assert state.sam_prompt == ""

def test_sam_model_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    model_changed_emitted = False
    test_model_name = "Test Model"
    changed_emitted = False

    def on_model_changed(value: str) -> None:
        nonlocal model_changed_emitted
        model_changed_emitted = True
        assert value == test_model_name

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_model"

    state.modelChanged.connect(on_model_changed)
    state.changed.connect(on_changed)

    state.sam_model = test_model_name

    assert model_changed_emitted
    assert changed_emitted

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

def test_sam_current_masks_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    current_mask_changed_emitted = False
    test_mask = np.array([[0, 1], [1, 0]], dtype=np.uint8)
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
    test_mask_1 = np.array([[0, 1], [1, 0]], dtype=np.uint8)
    test_mask_2 = np.array([[1, 1], [0, 0]], dtype=np.uint8)

    state.sam_current_masks = test_mask_1
    assert np.array_equal(state.sam_current_masks, test_mask_1)

    state.sam_current_masks = test_mask_2
    assert np.array_equal(state.sam_current_masks, test_mask_2)

def test_sam_current_score_setter_emits_signal_and_changed() -> None:
    state = SAMState()
    current_score_changed_emitted = False
    test_score = 0.85
    changed_emitted = False

    def on_current_score_changed(value: float | None) -> None:
        nonlocal current_score_changed_emitted
        current_score_changed_emitted = True
        assert value == test_score

    def on_changed(key: str) -> None:
        nonlocal changed_emitted
        changed_emitted = True
        assert key == "sam_current_score"

    state.currentScoreChanged.connect(on_current_score_changed)
    state.changed.connect(on_changed)

    state.sam_current_score = test_score

    assert current_score_changed_emitted
    assert changed_emitted

def test_sam_current_score_setter_overwrites_previous_score() -> None:
    state = SAMState()
    test_score_1 = 0.85
    test_score_2 = 0.90

    state.sam_current_score = test_score_1
    assert state.sam_current_score == test_score_1

    state.sam_current_score = test_score_2
    assert state.sam_current_score == test_score_2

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