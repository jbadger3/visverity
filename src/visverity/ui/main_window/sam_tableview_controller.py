from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QHeaderView, QTableView

from visverity.annotation.annotation_workflow_controller import (
    AnnotationWorkflowController,
)
from visverity.sam.sam_manager import SAM_MODELS_BY_SELECTION
from visverity.state.sam_state import SAMState
from visverity.ui.main_window.sam_dock_controller import SamDockController


class SamTableViewController(QTableView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._sam_state: SAMState | None = None
        self._sam_dock_controller: SamDockController | None = None
        self._model = QStandardItemModel(0, 3, self)
        self._syncing_rows = False
        self._mask_index_role = int(Qt.ItemDataRole.UserRole) + 1
        self._sort_role = int(Qt.ItemDataRole.UserRole) + 2
        self._wired = False

    def wire_review_table(
        self,
        *,
        sam_state: SAMState,
        workflow_controller: AnnotationWorkflowController,
        sam_dock_controller: SamDockController | None,
    ) -> None:
        self._sam_state = sam_state
        self._sam_dock_controller = sam_dock_controller
        if self._wired:
            return

        self._model.setHorizontalHeaderLabels(["accept", "sam annotation id", "score"])
        self._model.setSortRole(self._sort_role)
        self.setModel(self._model)
        self.setSortingEnabled(True)

        header = self.horizontalHeader()
        if isinstance(header, QHeaderView):
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

        self.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)

        if sam_dock_controller is not None:
            if sam_dock_controller.accept_push_button is not None:
                sam_dock_controller.accept_push_button.clicked.connect(
                    workflow_controller.commit_sam_preview_annotations
                )
            if sam_dock_controller.select_all_push_button is not None:
                sam_dock_controller.select_all_push_button.clicked.connect(
                    lambda: self._set_all_checked(True)
                )
            if sam_dock_controller.deselect_all_push_button is not None:
                sam_dock_controller.deselect_all_push_button.clicked.connect(
                    lambda: self._set_all_checked(False)
                )
            if sam_dock_controller.score_threshold_slider is not None:
                sam_dock_controller.score_threshold_slider.valueChanged.connect(
                    lambda *_args: self._apply_score_threshold_from_slider()
                )

        self._model.itemChanged.connect(self._on_model_item_changed)
        selection_model = self.selectionModel()
        if selection_model is not None:
            selection_model.selectionChanged.connect(self._on_row_selection_changed)
            selection_model.currentRowChanged.connect(
                lambda *_args: self._on_row_selection_changed()
            )

        sam_state.currentMasksChanged.connect(self._on_masks_changed)
        sam_state.currentScoresChanged.connect(self._on_scores_changed)
        sam_state.modelChanged.connect(self._sync_rows)
        sam_state.variantChanged.connect(self._sync_rows)
        self._sync_rows()
        self._wired = True

    def _on_masks_changed(self, *_args: object) -> None:
        self._sync_rows()

    def _on_scores_changed(self, *_args: object) -> None:
        self._sync_rows()
        # Scores can arrive after masks; force threshold application so initial
        # SAM review selection reflects the score slider on first population.
        self._apply_score_threshold_from_slider()

    def _require_sam_state(self) -> SAMState:
        sam_state = self._sam_state
        if sam_state is None:
            raise RuntimeError("SamTableViewController SAM state is not bound")
        return sam_state

    def _is_sam3_model_selected(self) -> bool:
        sam_state = self._require_sam_state()
        model_spec = (
            getattr(self._sam_dock_controller, "selected_model_spec", None)
            or (
                SAM_MODELS_BY_SELECTION.get(
                    (sam_state.sam_model_id, sam_state.sam_variant_id)
                )
                or (None, None)
            )[0]
        )
        return model_spec is not None and model_spec.architecture_id == "sam3"

    def _is_sam2_model_selected(self) -> bool:
        sam_state = self._require_sam_state()
        model_spec = (
            getattr(self._sam_dock_controller, "selected_model_spec", None)
            or (
                SAM_MODELS_BY_SELECTION.get(
                    (sam_state.sam_model_id, sam_state.sam_variant_id)
                )
                or (None, None)
            )[0]
        )
        return model_spec is not None and model_spec.architecture_id == "sam2"

    def _current_mask_indices(self) -> list[int]:
        masks = self._require_sam_state().sam_current_masks
        if not isinstance(masks, np.ndarray):
            return []
        if masks.ndim == 2:
            return [0] if np.any(masks > 0) else []
        if masks.ndim != 3 or masks.shape[0] == 0:
            return []
        indices: list[int] = []
        for mask_index, mask in enumerate(masks):
            if isinstance(mask, np.ndarray) and mask.ndim == 2 and np.any(mask > 0):
                indices.append(mask_index)
        return indices

    def _score_for_index(self, mask_index: int) -> float | None:
        scores = self._require_sam_state().sam_current_scores
        if mask_index < 0 or mask_index >= len(scores):
            return None
        score = float(scores[mask_index])
        if not np.isfinite(score):
            return None
        return score

    def _score_threshold(self) -> float:
        if self._sam_dock_controller is not None:
            return self._sam_dock_controller.score_threshold()
        return 0.0

    def _best_score_mask_index(self, mask_indices: list[int]) -> int | None:
        best_index: int | None = None
        best_score = float("-inf")
        for mask_index in mask_indices:
            score = self._score_for_index(mask_index)
            if score is None:
                continue
            if score > best_score:
                best_score = score
                best_index = mask_index
        return best_index

    def _best_score_mask_index_at_or_above_threshold(
        self,
        mask_indices: list[int],
        *,
        threshold: float,
    ) -> int | None:
        best_index: int | None = None
        best_score = float("-inf")
        for mask_index in mask_indices:
            score = self._score_for_index(mask_index)
            if score is None or score < threshold:
                continue
            if score > best_score:
                best_score = score
                best_index = mask_index
        return best_index

    def _mask_index_for_row(self, row_index: int) -> int | None:
        item = self._model.item(row_index, 0)
        if item is None:
            return None
        value = item.data(self._mask_index_role)
        return int(value) if isinstance(value, int) else None

    def _sync_review_selection_from_rows(self, mask_indices: list[int]) -> None:
        checked_by_mask_index: dict[int, bool] = {}
        for row_index in range(self._model.rowCount()):
            mask_index = self._mask_index_for_row(row_index)
            item = self._model.item(row_index, 0)
            if mask_index is None or item is None:
                continue
            checked_by_mask_index[mask_index] = bool(
                item.checkState() == Qt.CheckState.Checked
            )
        self._require_sam_state().sam_review_selection = [
            checked_by_mask_index.get(mask_index, False) for mask_index in mask_indices
        ]

    def _sync_active_mask_index_from_selection(self) -> None:
        index = self.currentIndex()
        if not index.isValid():
            self._require_sam_state().sam_review_active_mask_index = None
            return
        self._require_sam_state().sam_review_active_mask_index = (
            self._mask_index_for_row(index.row())
        )

    def _restore_active_row(self, active_mask_index: int | None) -> None:
        sam_state = self._require_sam_state()
        if not isinstance(active_mask_index, int):
            self.clearSelection()
            sam_state.sam_review_active_mask_index = None
            return
        for row_index in range(self._model.rowCount()):
            if self._mask_index_for_row(row_index) != active_mask_index:
                continue
            target_index = self._model.index(row_index, 0)
            if target_index.isValid():
                self.setCurrentIndex(target_index)
            return
        self.clearSelection()
        sam_state.sam_review_active_mask_index = None

    def _sync_rows(self, *_args: object) -> None:
        sam_state = self._require_sam_state()
        mask_indices = self._current_mask_indices()
        score_threshold = self._score_threshold()
        prior_selection = sam_state.sam_review_selection
        prior_active_mask_index = sam_state.sam_review_active_mask_index
        self._model.removeRows(0, self._model.rowCount())
        self._syncing_rows = True
        if not mask_indices:
            sam_state.sam_review_selection = []
            sam_state.sam_review_active_mask_index = None
            self._syncing_rows = False
            return

        is_sam3_model = self._is_sam3_model_selected()
        is_sam2_model = self._is_sam2_model_selected()
        best_sam2_index = self._best_score_mask_index(mask_indices)
        best_sam2_index_at_or_above_threshold = (
            self._best_score_mask_index_at_or_above_threshold(
                mask_indices,
                threshold=score_threshold,
            )
        )
        prior_selection_by_mask_index = {
            mask_index: bool(prior_selection[position])
            for position, mask_index in enumerate(mask_indices)
            if position < len(prior_selection)
        }

        for row_index, mask_index in enumerate(mask_indices):
            accept_item = QStandardItem("")
            accept_item.setCheckable(True)
            accept_item.setEditable(False)
            if len(prior_selection) == len(mask_indices) and not is_sam2_model:
                is_checked = prior_selection_by_mask_index.get(mask_index, False)
                accept_item.setCheckState(
                    Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked
                )
            else:
                score_value_for_threshold = self._score_for_index(mask_index)
                if is_sam3_model and score_value_for_threshold is not None:
                    default_checked = score_value_for_threshold >= score_threshold
                elif is_sam2_model:
                    default_checked = (
                        best_sam2_index_at_or_above_threshold is not None
                        and mask_index == best_sam2_index_at_or_above_threshold
                    )
                else:
                    default_checked = (
                        best_sam2_index == mask_index
                        if best_sam2_index is not None
                        else row_index == 0
                    )
                accept_item.setCheckState(
                    Qt.CheckState.Checked
                    if default_checked
                    else Qt.CheckState.Unchecked
                )
            accept_item.setData(mask_index, self._mask_index_role)
            accept_item.setData(
                1 if accept_item.checkState() == Qt.CheckState.Checked else 0,
                self._sort_role,
            )

            annotation_id_item = QStandardItem(str(mask_index + 1))
            annotation_id_item.setEditable(False)
            annotation_id_item.setData(mask_index, self._mask_index_role)
            annotation_id_item.setData(mask_index + 1, self._sort_role)

            score_value = self._score_for_index(mask_index)
            score_text = "" if score_value is None else f"{score_value:.4f}"
            score_item = QStandardItem(score_text)
            score_item.setEditable(False)
            score_item.setData(mask_index, self._mask_index_role)
            score_item.setData(
                score_value if score_value is not None else float("-inf"),
                self._sort_role,
            )

            self._model.appendRow([accept_item, annotation_id_item, score_item])

        self._sync_review_selection_from_rows(mask_indices)
        self._restore_active_row(prior_active_mask_index)
        self._syncing_rows = False
        if not self.isSortingEnabled():
            self.setSortingEnabled(True)
        self.sortByColumn(1, Qt.SortOrder.AscendingOrder)

    def _apply_score_threshold_from_slider(self) -> None:
        threshold = self._score_threshold()
        mask_indices = self._current_mask_indices()
        is_sam2_model = self._is_sam2_model_selected()
        best_sam2_index_at_or_above_threshold = (
            self._best_score_mask_index_at_or_above_threshold(
                mask_indices,
                threshold=threshold,
            )
            if is_sam2_model
            else None
        )
        self._syncing_rows = True
        for row_index in range(self._model.rowCount()):
            mask_index = self._mask_index_for_row(row_index)
            item = self._model.item(row_index, 0)
            if item is None or mask_index is None:
                continue
            score_value = self._score_for_index(mask_index)
            if score_value is None:
                continue
            if is_sam2_model:
                is_checked = (
                    best_sam2_index_at_or_above_threshold is not None
                    and mask_index == best_sam2_index_at_or_above_threshold
                )
            else:
                is_checked = score_value >= threshold
            item.setCheckState(
                Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked
            )
            item.setData(1 if is_checked else 0, self._sort_role)
        self._syncing_rows = False
        self._sync_review_selection_from_rows(mask_indices)

    def _on_model_item_changed(self, item: QStandardItem) -> None:
        if self._syncing_rows:
            return
        if item.column() != 0:
            return
        item.setData(
            1 if item.checkState() == Qt.CheckState.Checked else 0,
            self._sort_role,
        )
        self._sync_review_selection_from_rows(self._current_mask_indices())

    def _set_all_checked(self, checked: bool) -> None:
        self._syncing_rows = True
        target_state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for row_index in range(self._model.rowCount()):
            item = self._model.item(row_index, 0)
            if item is None:
                continue
            item.setCheckState(target_state)
            item.setData(1 if checked else 0, self._sort_role)
        self._syncing_rows = False
        self._sync_review_selection_from_rows(self._current_mask_indices())

    def _on_row_selection_changed(self, *_args: object) -> None:
        if self._syncing_rows:
            return
        self._sync_active_mask_index_from_selection()
