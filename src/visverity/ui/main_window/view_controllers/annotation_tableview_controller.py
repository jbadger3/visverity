from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable

from PySide6.QtCore import QItemSelectionModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QApplication, QAbstractItemView, QHeaderView, QTableView, QWidget

from visverity.ui.main_window.view_controllers._shared import ANNOTATION_KEY_ROLE, _AnnotationSortProxyModel, _debug_trace


@dataclass(frozen=True, slots=True)
class AnnotationTableRow:
    annotation_key: str
    visible: bool
    row_id: str
    category: str
    annotype: str
    score: str


class AnnotationTableModel(QStandardItemModel):
    rowsAboutToBeReplaced: Signal = Signal()
    rowsReplaced: Signal = Signal(object)
    annotationVisibilityChanged: Signal = Signal(str, bool)

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self._suppress_visibility_changes = False
        self.setColumnCount(5)
        self.setHorizontalHeaderLabels(["Visibility", "ID", "Category", "Type", "Score"])
        self.itemChanged.connect(self._on_item_changed)
        self.rowsAboutToBeReplaced.connect(self._on_model_rows_about_to_be_replaced)
        self.rowsReplaced.connect(self._on_model_rows_replaced)

    def set_visibility_changes_suppressed(self, suppressed: bool) -> None:
        self._suppress_visibility_changes = suppressed

    def clear_rows(self) -> None:
        if self.rowCount() > 0:
            self.removeRows(0, self.rowCount())

    def set_annotation_rows(self, rows: Iterable[AnnotationTableRow]) -> None:
        self.clear_rows()
        for row in rows:
            self.append_annotation_row(row)

    def set_rows(
        self,
        rows: list[tuple[str, bool, str, str, str, str]],
        selected_annotation_keys: list[str] | None = None,
    ) -> None:
        self.rowsAboutToBeReplaced.emit()
        model_rows = [
            AnnotationTableRow(
                annotation_key=annotation_key,
                visible=visible,
                row_id=row_id,
                category=category,
                annotype=annotype,
                score=score,
            )
            for annotation_key, visible, row_id, category, annotype, score in rows
        ]
        self.set_annotation_rows(model_rows)
        self.rowsReplaced.emit(selected_annotation_keys)

    def append_annotation_row(self, row: AnnotationTableRow) -> None:
        visible_item = QStandardItem()
        visible_item.setEditable(False)
        visible_item.setCheckable(True)
        visible_item.setCheckState(Qt.CheckState.Checked if row.visible else Qt.CheckState.Unchecked)
        visible_item.setData(row.annotation_key, ANNOTATION_KEY_ROLE)

        id_item = QStandardItem(row.row_id)
        id_item.setEditable(False)
        category_item = QStandardItem(row.category)
        category_item.setEditable(False)
        type_item = QStandardItem(row.annotype)
        type_item.setEditable(False)
        score_item = QStandardItem(row.score)
        score_item.setEditable(False)
        self.appendRow([visible_item, id_item, category_item, type_item, score_item])

    def annotation_key_for_source_index(self, source_index: QModelIndex) -> str | None:
        if not source_index.isValid():
            return None
        key_index = self.index(source_index.row(), 0)
        annotation_key = self.data(key_index, ANNOTATION_KEY_ROLE)
        return annotation_key if isinstance(annotation_key, str) else None

    def source_row_for_annotation_key(self, annotation_key: str) -> int | None:
        for row in range(self.rowCount()):
            source_index = self.index(row, 0)
            row_key = self.data(source_index, ANNOTATION_KEY_ROLE)
            if row_key == annotation_key:
                return row
        return None

    def _on_item_changed(self, item: QStandardItem) -> None:
        if self._suppress_visibility_changes or item.column() != 0:
            return
        annotation_key = item.data(ANNOTATION_KEY_ROLE)
        if isinstance(annotation_key, str):
            visible = item.checkState() == Qt.CheckState.Checked
            self.annotationVisibilityChanged.emit(annotation_key, visible)

    def _on_model_rows_about_to_be_replaced(self) -> None:
        self.set_visibility_changes_suppressed(True)

    def _on_model_rows_replaced(self, _selected_annotation_keys: list[str] | None) -> None:
        self.set_visibility_changes_suppressed(False)


class AnnotationTableViewController(QTableView):
    selectedAnnotationChanged: Signal = Signal(object)
    
    def __init__(
        self,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.annotation_table_model = AnnotationTableModel(self)
        self._proxy_model = _AnnotationSortProxyModel(self)
        self._suppress_selection_changes = False
        self._pressed_selected_keys: list[str] = []
        self._pressed_clicked_key: str | None = None
        self._pressed_modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier
        self._last_emitted_selected_key: str | None = None
        self._sort_section = 1
        self._sort_order = Qt.SortOrder.AscendingOrder
        self._proxy_model.setSourceModel(self.annotation_table_model)
        self._proxy_model.setDynamicSortFilter(True)
        self.setModel(self._proxy_model)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.verticalHeader().setVisible(False)

        self.selectionModel().selectionChanged.connect(self._on_selection_changed_internal)
        self.pressed.connect(self._on_table_pressed)
        self.clicked.connect(self._on_table_clicked)

        header = self.horizontalHeader()
        if header is not None:
            header.setHighlightSections(False)
            header.setSectionsClickable(True)
            header.setSortIndicatorShown(True)
            header.setSortIndicator(self._sort_section, self._sort_order)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
            header.sectionClicked.connect(self._on_header_clicked)

        self.annotation_table_model.rowsReplaced.connect(self._sync_view_after_rows_replaced)

    def set_annotations(
        self,
        rows: list[tuple[str, bool, str, str, str, str]],
        selected_annotation_keys: list[str] | None = None,
    ) -> None:
        self.annotation_table_model.set_rows(rows, selected_annotation_keys)

    def _clear_selection_model_state(self) -> None:
        selection_model = self.selectionModel()
        if selection_model is not None:
            selection_model.clear()

    def clear(self) -> None:
        if self.annotation_table_model.rowCount() <= 0:
            return

        previous_suppression = self._suppress_selection_changes
        self._suppress_selection_changes = True
        try:
            self._clear_selection_model_state()
            self.annotation_table_model.removeRows(0, self.annotation_table_model.rowCount())
        finally:
            self._suppress_selection_changes = previous_suppression

    def _sync_view_after_rows_replaced(self, selected_annotation_keys: list[str] | None) -> None:
        previous_selection_suppression = self._suppress_selection_changes
        self._suppress_selection_changes = True
        self.sortByColumn(self._sort_section, self._sort_order)

        selection_model = self.selectionModel()
        if selection_model is not None:
            self._clear_selection_model_state()
            requested_keys = [key for key in (selected_annotation_keys or []) if isinstance(key, str)]
            if requested_keys:
                requested_key_set = set(requested_keys)
                for row in range(self.annotation_table_model.rowCount()):
                    source_index = self.annotation_table_model.index(row, 0)
                    row_key = self.annotation_table_model.annotation_key_for_source_index(source_index)
                    if row_key not in requested_key_set:
                        continue
                    proxy_index = self._proxy_model.mapFromSource(source_index)
                    if proxy_index.isValid():
                        selection_model.select(
                            proxy_index,
                            QItemSelectionModel.SelectionFlag.Select
                            | QItemSelectionModel.SelectionFlag.Rows,
                        )

        self._suppress_selection_changes = previous_selection_suppression


    def _on_header_clicked(self, section: int) -> None:
        if section not in (1, 2, 3, 4):
            return

        if self._sort_section == section:
            self._sort_order = (
                Qt.SortOrder.DescendingOrder
                if self._sort_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            self._sort_section = section
            self._sort_order = Qt.SortOrder.AscendingOrder

        header = self.horizontalHeader()
        if header is not None:
            header.setSortIndicator(self._sort_section, self._sort_order)

        self.sortByColumn(self._sort_section, self._sort_order)

    def _on_selection_changed_internal(self, *_: Any) -> None:
        _debug_trace(
            f"AnnotationTableViewController._on_selection_changed_internal suppress={self._suppress_selection_changes}"
        )
        if self._suppress_selection_changes:
            return

        selected_key = self._selected_annotation_key()
        if selected_key == self._last_emitted_selected_key:
            return
        self._last_emitted_selected_key = selected_key
        _debug_trace(
            f"AnnotationTableViewController._on_selection_changed_internal selected_key={selected_key!s}"
        )
        self.selectedAnnotationChanged.emit(selected_key)

    def _selected_annotation_key(self) -> str | None:
        keys = self.selected_annotation_keys()
        return keys[0] if keys else None

    def selected_annotation_keys(self) -> list[str]:
        selection_model = self.selectionModel()
        if selection_model is None:
            return []

        selected_rows = selection_model.selectedRows()
        if not selected_rows:
            return []

        keys: list[str] = []
        for proxy_index in selected_rows:
            source_index = self._proxy_model.mapToSource(proxy_index)
            if not source_index.isValid():
                continue
            annotation_key = self.annotation_table_model.annotation_key_for_source_index(source_index)
            if annotation_key is not None:
                keys.append(annotation_key)
        return keys

    def toggle_selected_annotations_visibility(self) -> bool:
        selection_model = self.selectionModel()
        if selection_model is None:
            return False

        toggled_any = False
        for proxy_index in selection_model.selectedRows():
            source_index = self._proxy_model.mapToSource(proxy_index)
            if not source_index.isValid():
                continue
            visible_item = self.annotation_table_model.item(source_index.row(), 0)
            if visible_item is None:
                continue
            next_state = (
                Qt.CheckState.Unchecked
                if visible_item.checkState() == Qt.CheckState.Checked
                else Qt.CheckState.Checked
            )
            visible_item.setCheckState(next_state)
            toggled_any = True

        return toggled_any

    def _on_table_pressed(self, index: QModelIndex) -> None:
        self._pressed_selected_keys = self.selected_annotation_keys()
        self._pressed_modifiers = QApplication.keyboardModifiers()
        self._pressed_clicked_key = None
        _debug_trace(
            f"AnnotationTableViewController._on_table_pressed selected_keys={self._pressed_selected_keys!r} modifiers={self._pressed_modifiers!s}"
        )
        if not index.isValid():
            return
        source_index = self._proxy_model.mapToSource(index)
        if not source_index.isValid():
            return
        key_value = self.annotation_table_model.annotation_key_for_source_index(source_index)
        if isinstance(key_value, str):
            self._pressed_clicked_key = key_value
        _debug_trace(
            f"AnnotationTableViewController._on_table_pressed clicked_key={self._pressed_clicked_key!s}"
        )

    def _on_table_clicked(self, _index: QModelIndex) -> None:
        clicked_key = self._pressed_clicked_key
        _debug_trace(f"AnnotationTableViewController._on_table_clicked clicked_key={clicked_key!s}")
        if not isinstance(clicked_key, str):
            return
        self.apply_click_selection(clicked_key, self._pressed_modifiers)

    def _proxy_index_for_annotation_key(self, annotation_key: str) -> QModelIndex:
        source_row = self.annotation_table_model.source_row_for_annotation_key(annotation_key)
        if source_row is not None:
            source_index = self.annotation_table_model.index(source_row, 0)
            proxy_index = self._proxy_model.mapFromSource(source_index)
            if proxy_index.isValid():
                return proxy_index
        return QModelIndex()

    def clear_selection(self) -> None:
        self._clear_selection_model_state()

    def apply_click_selection(self, annotation_key: str | None, modifiers: Qt.KeyboardModifier) -> None:
        _debug_trace(
            f"AnnotationTableViewController.apply_click_selection start key={annotation_key!s} modifiers={modifiers!s}"
        )
        selection_model = self.selectionModel()
        if selection_model is None:
            _debug_trace("AnnotationTableViewController.apply_click_selection selection_model missing")
            return

        if annotation_key is None:
            _debug_trace("AnnotationTableViewController.apply_click_selection clear selection")
            self._clear_selection_model_state()
            return

        proxy_index = self._proxy_index_for_annotation_key(annotation_key)
        if not proxy_index.isValid():
            _debug_trace("AnnotationTableViewController.apply_click_selection invalid proxy index")
            return

        selected_keys = self.selected_annotation_keys()
        is_table_click_context = self._pressed_clicked_key == annotation_key
        selected_keys_before_click = (
            self._pressed_selected_keys
            if is_table_click_context
            else selected_keys
        )
        has_ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        has_shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        _debug_trace(
            f"AnnotationTableViewController.apply_click_selection selected_keys_before={selected_keys_before_click!r} has_ctrl={has_ctrl} has_shift={has_shift}"
        )

        if not has_ctrl and not has_shift:
            if len(selected_keys_before_click) == 1 and selected_keys_before_click[0] == annotation_key:
                _debug_trace("AnnotationTableViewController.apply_click_selection toggling off single-selected row")
                self._clear_selection_model_state()
                return
            _debug_trace("AnnotationTableViewController.apply_click_selection replacing selection")
            self._clear_selection_model_state()
            selection_model.select(
                proxy_index,
                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
            )
            self.scrollTo(
                proxy_index,
                QAbstractItemView.ScrollHint.PositionAtTop,
            )
            return

        if has_ctrl and annotation_key in selected_keys:
            _debug_trace("AnnotationTableViewController.apply_click_selection ctrl-deselect")
            selection_model.select(
                proxy_index,
                QItemSelectionModel.SelectionFlag.Deselect | QItemSelectionModel.SelectionFlag.Rows,
            )
            return

        _debug_trace("AnnotationTableViewController.apply_click_selection additive select")
        selection_model.select(
            proxy_index,
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )
        self.scrollTo(
            proxy_index,
            QAbstractItemView.ScrollHint.PositionAtTop,
        )
