from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QSlider

from visverity.sam.sam_manager import SAM_MODELS_BY_SELECTION
from visverity.state.sam_preview_masks import CroppedPreviewMasks
from visverity.state.sam_state import SAMState
from visverity.ui.main_window.sam_tableview_controller import SamTableViewController


def _ensure_app() -> None:
    app = QApplication.instance()
    if app is None:
        QApplication([])


def _model_selection_for_family(family: str) -> tuple[str, str]:
    for selection, (model_spec, _variant_spec) in SAM_MODELS_BY_SELECTION.items():
        if model_spec.architecture_id == family:
            return selection
    raise AssertionError(f"No SAM model found for family {family!r}")


class _FakeSamDockController:
    def __init__(self) -> None:
        self.accept_push_button = None
        self.select_all_push_button = None
        self.deselect_all_push_button = None
        self.score_threshold_slider = QSlider(Qt.Orientation.Horizontal)
        self.score_threshold_slider.setMinimum(0)
        self.score_threshold_slider.setMaximum(100)
        self.score_threshold_slider.setValue(50)

    def score_threshold(self) -> float:
        slider = self.score_threshold_slider
        minimum = int(slider.minimum())
        maximum = int(slider.maximum())
        value = int(slider.value())
        denominator = maximum - minimum
        if denominator <= 0:
            return 0.0
        return (value - minimum) / float(denominator)


def _checked_states(controller: SamTableViewController) -> list[bool]:
    states: list[bool] = []
    for row_index in range(controller._model.rowCount()):
        item = controller._model.item(row_index, 0)
        states.append(
            bool(item is not None and item.checkState() == Qt.CheckState.Checked)
        )
    return states


def test_sync_rows_unchecks_scores_below_threshold() -> None:
    _ensure_app()

    controller = SamTableViewController()
    sam_state = SAMState()
    sam_state.sam_model_id, sam_state.sam_variant_id = _model_selection_for_family(
        "sam3"
    )
    dock = _FakeSamDockController()
    workflow = SimpleNamespace(commit_sam_preview_annotations=lambda: None)
    controller.wire_review_table(
        sam_state=sam_state,
        workflow_controller=workflow,
        sam_dock_controller=dock,
    )

    sam_state.sam_current_scores = [0.8, 0.49, 0.5]
    sam_state.sam_current_masks = np.asarray(
        [
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
        ],
        dtype=np.uint8,
    )

    assert _checked_states(controller) == [True, False, True]


def test_sam2_default_selection_checks_only_top_score_above_threshold() -> None:
    _ensure_app()

    controller = SamTableViewController()
    sam_state = SAMState()
    sam_state.sam_model_id, sam_state.sam_variant_id = _model_selection_for_family(
        "sam2"
    )
    dock = _FakeSamDockController()
    workflow = SimpleNamespace(commit_sam_preview_annotations=lambda: None)
    controller.wire_review_table(
        sam_state=sam_state,
        workflow_controller=workflow,
        sam_dock_controller=dock,
    )

    sam_state.sam_current_scores = [0.65, 0.8, 0.7]
    sam_state.sam_current_masks = np.asarray(
        [
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
        ],
        dtype=np.uint8,
    )

    assert _checked_states(controller) == [False, True, False]


def test_sam2_sync_ignores_prefilled_all_true_prior_selection() -> None:
    _ensure_app()

    controller = SamTableViewController()
    sam_state = SAMState()
    sam_state.sam_model_id, sam_state.sam_variant_id = _model_selection_for_family(
        "sam2"
    )
    dock = _FakeSamDockController()
    workflow = SimpleNamespace(commit_sam_preview_annotations=lambda: None)
    controller.wire_review_table(
        sam_state=sam_state,
        workflow_controller=workflow,
        sam_dock_controller=dock,
    )

    sam_state.sam_current_scores = [0.65, 0.8, 0.7]
    sam_state.sam_review_selection = [True, True, True]
    sam_state.sam_current_masks = np.asarray(
        [
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
        ],
        dtype=np.uint8,
    )

    assert _checked_states(controller) == [False, True, False]


def test_slider_updates_accept_states_against_threshold() -> None:
    _ensure_app()

    controller = SamTableViewController()
    sam_state = SAMState()
    dock = _FakeSamDockController()
    workflow = SimpleNamespace(commit_sam_preview_annotations=lambda: None)
    controller.wire_review_table(
        sam_state=sam_state,
        workflow_controller=workflow,
        sam_dock_controller=dock,
    )

    sam_state.sam_current_scores = [0.75, 0.45, 0.15]
    sam_state.sam_current_masks = np.asarray(
        [
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
        ],
        dtype=np.uint8,
    )
    assert _checked_states(controller) == [True, False, False]

    dock.score_threshold_slider.setValue(40)
    assert _checked_states(controller) == [True, True, False]

    dock.score_threshold_slider.setValue(80)
    assert _checked_states(controller) == [False, False, False]


def test_slider_updates_compact_sam3_previews() -> None:
    _ensure_app()
    controller = SamTableViewController()
    state = SAMState()
    state.sam_model_id, state.sam_variant_id = _model_selection_for_family("sam3")
    dock = _FakeSamDockController()
    controller.wire_review_table(
        sam_state=state,
        workflow_controller=SimpleNamespace(
            commit_sam_preview_annotations=lambda: None
        ),
        sam_dock_controller=dock,
    )
    state.sam_current_scores = [0.75, 0.2, 0.45]
    state.sam_current_masks = CroppedPreviewMasks(
        (20, 20),
        (
            np.ones((2, 2), dtype=np.uint8),
            np.empty((0, 0), dtype=np.uint8),
            np.ones((1, 1), dtype=np.uint8),
        ),
        ((3, 4), (0, 0), (15, 16)),
    )
    assert _checked_states(controller) == [True, False]
    dock.score_threshold_slider.setValue(40)
    assert _checked_states(controller) == [True, True]
    assert state.sam_review_selection == [True, True]


def test_sam2_slider_keeps_only_top_above_threshold_checked() -> None:
    _ensure_app()

    controller = SamTableViewController()
    sam_state = SAMState()
    sam_state.sam_model_id, sam_state.sam_variant_id = _model_selection_for_family(
        "sam2"
    )
    dock = _FakeSamDockController()
    workflow = SimpleNamespace(commit_sam_preview_annotations=lambda: None)
    controller.wire_review_table(
        sam_state=sam_state,
        workflow_controller=workflow,
        sam_dock_controller=dock,
    )

    sam_state.sam_current_scores = [0.75, 0.65, 0.55]
    sam_state.sam_current_masks = np.asarray(
        [
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
        ],
        dtype=np.uint8,
    )
    assert _checked_states(controller) == [True, False, False]

    dock.score_threshold_slider.setValue(60)
    assert _checked_states(controller) == [True, False, False]

    dock.score_threshold_slider.setValue(80)
    assert _checked_states(controller) == [False, False, False]


def test_threshold_applies_when_masks_arrive_before_scores() -> None:
    _ensure_app()

    controller = SamTableViewController()
    sam_state = SAMState()
    dock = _FakeSamDockController()
    workflow = SimpleNamespace(commit_sam_preview_annotations=lambda: None)
    controller.wire_review_table(
        sam_state=sam_state,
        workflow_controller=workflow,
        sam_dock_controller=dock,
    )

    sam_state.sam_current_masks = np.asarray(
        [
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
            [[1, 0], [0, 0]],
        ],
        dtype=np.uint8,
    )

    sam_state.sam_current_scores = [0.8, 0.49, 0.5]

    assert _checked_states(controller) == [True, False, True]
