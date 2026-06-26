from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable

import numpy as np
from PySide6.QtCore import QFile, QIODevice, Qt
from PySide6.QtGui import QKeySequence, QShortcut, QStandardItem, QStandardItemModel
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QHeaderView
from PySide6.QtWidgets import QDockWidget, QGroupBox, QMainWindow, QPushButton, QTableView, QWidget

from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.sam.sam_manager import SAM_MODELS_BY_DISPLAY_NAME
from visverity.state.app_state import AppState
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import AnnotationTableViewController
from visverity.ui.main_window.view_controllers.category_tableview_controller import CategoryTableViewController
from visverity.ui.main_window.view_controllers.media_listview_controller import MediaListViewController
from visverity.ui.main_window.view_controllers.view_controllers_wiring import (
    create_annotations_tableview_controller,
    create_categories_tableview_controller,
    create_media_listview_controller,
)

if TYPE_CHECKING:
    from visverity.annotation.shared.annotation_view_controller import AnnotationViewController
    from visverity.services.app_services import AppServices


def create_main_window(annotation_view_type: type) -> QMainWindow:
    ui_path = Path(__file__).resolve().parent / "main_window.ui"
    loader = QUiLoader()
    loader.registerCustomWidget(annotation_view_type)
    loader.registerCustomWidget(MediaListViewController)
    loader.registerCustomWidget(AnnotationTableViewController)
    loader.registerCustomWidget(CategoryTableViewController)
    ui_file = QFile(str(ui_path))

    if not ui_file.open(QIODevice.ReadOnly):
        raise RuntimeError(f"Unable to open UI file: {ui_path}")

    try:
        window = loader.load(ui_file)
    finally:
        ui_file.close()

    if window is None:
        raise RuntimeError(f"Unable to load UI file: {ui_path}")

    if not isinstance(window, QMainWindow):
        raise TypeError("Loaded UI root widget is not a QMainWindow")

    return window


def wire_annotation_buttons(
    window: QMainWindow,
    services: AppServices,
    workflow_controller: AnnotationWorkflowController,
) -> None:
    show_all_button = window.findChild(QPushButton, "showAllAnnotationsButton")
    if show_all_button is not None:
        show_all_button.clicked.connect(services.show_all_annotations)

    hide_all_button = window.findChild(QPushButton, "hideAllAnnotationsButton")
    if hide_all_button is not None:
        hide_all_button.clicked.connect(services.hide_all_annotations)

    change_category_button = window.findChild(QPushButton, "changeAnnotationCategoryButton")
    if change_category_button is not None:
        change_category_button.clicked.connect(workflow_controller.change_selected_annotation_category)

    services.category_controller.update_change_annotation_category_button_state()


def wire_sam_review_widgets_visibility(
    window: QMainWindow,
    app_state: AppState,
) -> None:
    sam_dock_widget = window.findChild(QDockWidget, "samDockWidget")
    sam_group_box = window.findChild(QGroupBox, "samGroupBox")
    sam_table = window.findChild(QTableView, "samTableView")
    accept_button = window.findChild(QPushButton, "acceptSamPushButton")
    select_all_button = window.findChild(QPushButton, "selectAllSamPushButton")
    deselect_all_button = window.findChild(QPushButton, "deselectAllSamPushButton")
    widgets = [sam_table, accept_button, select_all_button, deselect_all_button]

    def _has_pending_sam_review_masks() -> bool:
        masks = app_state.sam.sam_current_masks
        if not isinstance(masks, np.ndarray):
            return False
        if masks.ndim == 2:
            return bool(np.any(masks > 0))
        if masks.ndim != 3 or masks.shape[0] == 0:
            return False
        for mask in masks:
            if isinstance(mask, np.ndarray) and mask.ndim == 2 and np.any(mask > 0):
                return True
        return False

    def _sync_visibility(*_args: object) -> None:
        show_review_widgets = _has_pending_sam_review_masks()
        for widget in widgets:
            if widget is not None:
                widget.setVisible(show_review_widgets)

        if sam_dock_widget is None:
            return

        content_widget = sam_dock_widget.widget()
        if not isinstance(content_widget, QWidget):
            return

        content_widget.adjustSize()
        reference_widget = sam_group_box if isinstance(sam_group_box, QGroupBox) else content_widget
        target_height = int(reference_widget.sizeHint().height())
        if target_height <= 0:
            return

        if sam_dock_widget.isFloating():
            sam_dock_widget.resize(sam_dock_widget.width(), target_height)
            return

        # Resize dock area allocation so the SAM panel collapses/expands with review widgets.
        window.resizeDocks([sam_dock_widget], [target_height], Qt.Orientation.Vertical)

    app_state.sam.currentMasksChanged.connect(_sync_visibility)
    _sync_visibility()


def wire_sam_review_table(
    window: QMainWindow,
    app_state: AppState,
    workflow_controller: AnnotationWorkflowController,
) -> None:
    sam_table = window.findChild(QTableView, "samTableView")
    accept_button = window.findChild(QPushButton, "acceptSamPushButton")
    select_all_button = window.findChild(QPushButton, "selectAllSamPushButton")
    deselect_all_button = window.findChild(QPushButton, "deselectAllSamPushButton")
    if sam_table is None:
        return

    mask_index_role = int(Qt.ItemDataRole.UserRole) + 1
    sort_role = int(Qt.ItemDataRole.UserRole) + 2

    model = QStandardItemModel(0, 3, sam_table)
    model.setHorizontalHeaderLabels(["accept", "sam annotation id", "score"])
    model.setSortRole(sort_role)
    sam_table.setModel(model)
    sam_table.setSortingEnabled(True)

    header = sam_table.horizontalHeader()
    if isinstance(header, QHeaderView):
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

    sam_table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
    sam_table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
    sam_table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
    syncing_rows = {"active": False}

    def _is_sam3_model_selected() -> bool:
        model_spec = SAM_MODELS_BY_DISPLAY_NAME.get(app_state.sam.sam_model.strip())
        return model_spec is not None and model_spec.family == "sam3"

    def _current_mask_indices() -> list[int]:
        masks = app_state.sam.sam_current_masks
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

    def _score_for_index(mask_index: int) -> float | None:
        scores = app_state.sam.sam_current_scores
        if mask_index < 0 or mask_index >= len(scores):
            return None
        score = float(scores[mask_index])
        if not np.isfinite(score):
            return None
        return score

    def _best_score_mask_index(mask_indices: list[int]) -> int | None:
        best_index: int | None = None
        best_score = float("-inf")
        for mask_index in mask_indices:
            score = _score_for_index(mask_index)
            if score is None:
                continue
            if score > best_score:
                best_score = score
                best_index = mask_index
        return best_index

    def _mask_index_for_row(row_index: int) -> int | None:
        item = model.item(row_index, 0)
        if item is None:
            return None
        value = item.data(mask_index_role)
        return int(value) if isinstance(value, int) else None

    def _sync_review_selection_from_rows(mask_indices: list[int]) -> None:
        checked_by_mask_index: dict[int, bool] = {}
        for row_index in range(model.rowCount()):
            mask_index = _mask_index_for_row(row_index)
            item = model.item(row_index, 0)
            if mask_index is None or item is None:
                continue
            checked_by_mask_index[mask_index] = bool(item.checkState() == Qt.CheckState.Checked)
        app_state.sam.sam_review_selection = [
            checked_by_mask_index.get(mask_index, False)
            for mask_index in mask_indices
        ]

    def _sync_active_mask_index_from_selection() -> None:
        index = sam_table.currentIndex()
        if not index.isValid():
            app_state.sam.sam_review_active_mask_index = None
            return
        app_state.sam.sam_review_active_mask_index = _mask_index_for_row(index.row())

    def _restore_active_row(active_mask_index: int | None) -> None:
        if not isinstance(active_mask_index, int):
            sam_table.clearSelection()
            app_state.sam.sam_review_active_mask_index = None
            return
        for row_index in range(model.rowCount()):
            if _mask_index_for_row(row_index) != active_mask_index:
                continue
            target_index = model.index(row_index, 0)
            if target_index.isValid():
                sam_table.setCurrentIndex(target_index)
            return
        sam_table.clearSelection()
        app_state.sam.sam_review_active_mask_index = None

    def _sync_rows(*_args: object) -> None:
        mask_indices = _current_mask_indices()
        prior_selection = app_state.sam.sam_review_selection
        prior_active_mask_index = app_state.sam.sam_review_active_mask_index
        model.removeRows(0, model.rowCount())
        syncing_rows["active"] = True
        if not mask_indices:
            app_state.sam.sam_review_selection = []
            app_state.sam.sam_review_active_mask_index = None
            syncing_rows["active"] = False
            return

        use_all_default_checked = _is_sam3_model_selected()
        best_sam2_index = _best_score_mask_index(mask_indices)
        prior_selection_by_mask_index = {
            mask_index: bool(prior_selection[position])
            for position, mask_index in enumerate(mask_indices)
            if position < len(prior_selection)
        }

        for row_index, mask_index in enumerate(mask_indices):
            accept_item = QStandardItem("")
            accept_item.setCheckable(True)
            accept_item.setEditable(False)
            if len(prior_selection) == len(mask_indices):
                is_checked = prior_selection_by_mask_index.get(mask_index, False)
                accept_item.setCheckState(
                    Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked
                )
            elif use_all_default_checked:
                accept_item.setCheckState(Qt.CheckState.Checked)
            else:
                default_checked = (
                    best_sam2_index == mask_index
                    if best_sam2_index is not None
                    else row_index == 0
                )
                accept_item.setCheckState(
                    Qt.CheckState.Checked if default_checked else Qt.CheckState.Unchecked
                )
            accept_item.setData(mask_index, mask_index_role)
            accept_item.setData(
                1 if accept_item.checkState() == Qt.CheckState.Checked else 0,
                sort_role,
            )

            annotation_id_item = QStandardItem(str(mask_index + 1))
            annotation_id_item.setEditable(False)
            annotation_id_item.setData(mask_index, mask_index_role)
            annotation_id_item.setData(mask_index + 1, sort_role)

            score_value = _score_for_index(mask_index)
            score_text = "" if score_value is None else f"{score_value:.4f}"
            score_item = QStandardItem(score_text)
            score_item.setEditable(False)
            score_item.setData(mask_index, mask_index_role)
            score_item.setData(score_value if score_value is not None else float("-inf"), sort_role)

            model.appendRow([accept_item, annotation_id_item, score_item])

        _sync_review_selection_from_rows(mask_indices)
        _restore_active_row(prior_active_mask_index)
        syncing_rows["active"] = False
        if not sam_table.isSortingEnabled():
            sam_table.setSortingEnabled(True)
        sam_table.sortByColumn(1, Qt.SortOrder.AscendingOrder)

    def _on_model_item_changed(item: QStandardItem) -> None:
        if syncing_rows["active"]:
            return
        if item.column() != 0:
            return
        item.setData(
            1 if item.checkState() == Qt.CheckState.Checked else 0,
            sort_role,
        )
        _sync_review_selection_from_rows(_current_mask_indices())

    def _set_all_checked(checked: bool) -> None:
        syncing_rows["active"] = True
        target_state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for row_index in range(model.rowCount()):
            item = model.item(row_index, 0)
            if item is None:
                continue
            item.setCheckState(target_state)
            item.setData(1 if checked else 0, sort_role)
        syncing_rows["active"] = False
        _sync_review_selection_from_rows(_current_mask_indices())

    def _on_row_selection_changed(*_args: object) -> None:
        if syncing_rows["active"]:
            return
        _sync_active_mask_index_from_selection()

    if accept_button is not None:
        accept_button.clicked.connect(workflow_controller.commit_sam_preview_annotations)
    if select_all_button is not None:
        select_all_button.clicked.connect(lambda: _set_all_checked(True))
    if deselect_all_button is not None:
        deselect_all_button.clicked.connect(lambda: _set_all_checked(False))

    model.itemChanged.connect(_on_model_item_changed)
    selection_model = sam_table.selectionModel()
    if selection_model is not None:
        selection_model.selectionChanged.connect(_on_row_selection_changed)
        selection_model.currentRowChanged.connect(lambda *_args: _on_row_selection_changed())
    app_state.sam.currentMasksChanged.connect(_sync_rows)
    app_state.sam.currentScoresChanged.connect(_sync_rows)
    app_state.sam.modelChanged.connect(_sync_rows)
    _sync_rows()


def wire_sam_commit_shortcuts(window: QMainWindow, workflow_controller: AnnotationWorkflowController) -> None:
    space_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), window)
    space_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
    space_shortcut.activated.connect(workflow_controller.commit_sam_preview_annotations)


def wire_annotation_delete_shortcuts(
    window: QMainWindow,
    workflow_controller: AnnotationWorkflowController,
) -> None:
    delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), window)
    delete_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
    delete_shortcut.activated.connect(workflow_controller.delete_selected_annotations)

    backspace_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Backspace), window)
    backspace_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
    backspace_shortcut.activated.connect(workflow_controller.delete_selected_annotations)


def wire_reactive_state_bindings(
    annotation_view_controller: AnnotationViewController,
    app_state: AppState,
    refresh_annotation_visibility: Callable[[], None],
) -> None:
    # Route tool/sam state updates through controller so it drives view presentation.
    app_state.tool.brushSizeChanged.connect(annotation_view_controller.set_brush_size)
    app_state.tool.eraserSizeChanged.connect(annotation_view_controller.set_eraser_size)
    app_state.sam.inputModeChanged.connect(annotation_view_controller.set_sam_input_mode)
    app_state.sam.pointLabelChanged.connect(annotation_view_controller.set_sam_point_label)

    # Refresh overlays when selected image or SAM preview/prompt state changes.
    # Annotation selection changes already trigger refresh through AnnotationSyncService.
    def _on_overlay_relevant_state_changed(*_args: object) -> None:
        refresh_annotation_visibility()

    app_state.selection.selectedImagePathChanged.connect(_on_overlay_relevant_state_changed)
    app_state.sam.pointPromptsChanged.connect(_on_overlay_relevant_state_changed)
    app_state.sam.boxPromptChanged.connect(_on_overlay_relevant_state_changed)
    app_state.sam.currentMasksChanged.connect(_on_overlay_relevant_state_changed)
    app_state.sam.currentScoresChanged.connect(_on_overlay_relevant_state_changed)
    app_state.sam.reviewSelectionChanged.connect(_on_overlay_relevant_state_changed)
    app_state.sam.reviewActiveMaskIndexChanged.connect(_on_overlay_relevant_state_changed)
