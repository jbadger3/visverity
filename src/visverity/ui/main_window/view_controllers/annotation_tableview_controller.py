from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QItemSelectionModel, QModelIndex, Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QHeaderView, QTableView, QAbstractItemView, QApplication

from visverity.ui.main_window.view_controllers._shared import ANNOTATION_KEY_ROLE, _AnnotationSortProxyModel, _debug_trace


class AnnotationTableViewController:
    def __init__(
        self,
        table_view: QTableView,
        on_visibility_changed: Callable[[str, bool], None] | None = None,
        on_selection_changed: Callable[[str | None], None] | None = None,
    ) -> None:
        self._table_view = table_view
        self._model = QStandardItemModel(0, 4, self._table_view)
        self._proxy_model = _AnnotationSortProxyModel(self._table_view)
        self._on_visibility_changed = on_visibility_changed
        self._on_selection_changed = on_selection_changed
        self._suppress_changes = False
        self._suppress_selection_changes = False
        self._pressed_selected_keys: list[str] = []
        self._pressed_clicked_key: str | None = None
        self._pressed_modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier
        self._sort_section = 1
        self._sort_order = Qt.SortOrder.AscendingOrder
        self._model.setHorizontalHeaderLabels(["Visibility", "ID", "Category", "Type"])
        self._proxy_model.setSourceModel(self._model)
        self._proxy_model.setDynamicSortFilter(True)
        self._table_view.setModel(self._proxy_model)
        self._table_view.setAlternatingRowColors(True)
        self._table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table_view.verticalHeader().setVisible(False)
        selection_model = self._table_view.selectionModel()
        if selection_model is not None:
            selection_model.selectionChanged.connect(self._on_selection_changed_internal)
        self._table_view.pressed.connect(self._on_table_pressed)
        self._table_view.clicked.connect(self._on_table_clicked)

        header = self._table_view.horizontalHeader()
        if header is not None:
            header.setHighlightSections(False)
            header.setSectionsClickable(True)
            header.setSortIndicatorShown(True)
            header.setSortIndicator(self._sort_section, self._sort_order)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
            header.sectionClicked.connect(self._on_header_clicked)

        self._model.itemChanged.connect(self._on_item_changed)

    def _clear_selection_model_state(self) -> None:
        selection_model = self._table_view.selectionModel()
        if selection_model is not None:
            selection_model.clear()

    def clear(self) -> None:
        if self._model.rowCount() <= 0:
            return

        previous_suppression = self._suppress_selection_changes
        self._suppress_selection_changes = True
        try:
            self._clear_selection_model_state()
            self._model.removeRows(0, self._model.rowCount())
        finally:
            self._suppress_selection_changes = previous_suppression

    def set_rows(
        self,
        rows: list[tuple[str, bool, str, str, str]],
        selected_annotation_keys: list[str] | None = None,
    ) -> None:
        self._suppress_changes = True
        self._suppress_selection_changes = True
        self.clear()
        for annotation_key, visible, row_id, category, annotype in rows:
            visible_item = QStandardItem()
            visible_item.setEditable(False)
            visible_item.setCheckable(True)
            visible_item.setCheckState(Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked)
            visible_item.setData(annotation_key, ANNOTATION_KEY_ROLE)

            id_item = QStandardItem(row_id)
            id_item.setEditable(False)
            category_item = QStandardItem(category)
            category_item.setEditable(False)
            type_item = QStandardItem(annotype)
            type_item.setEditable(False)
            self._model.appendRow([visible_item, id_item, category_item, type_item])
        self._suppress_changes = False
        self._table_view.sortByColumn(self._sort_section, self._sort_order)

        selection_model = self._table_view.selectionModel()
        if selection_model is not None:
            self._clear_selection_model_state()
            requested_keys = [key for key in (selected_annotation_keys or []) if isinstance(key, str)]
            if requested_keys:
                requested_key_set = set(requested_keys)
                for row in range(self._model.rowCount()):
                    source_index = self._model.index(row, 0)
                    row_key = self._model.data(source_index, ANNOTATION_KEY_ROLE)
                    if row_key not in requested_key_set:
                        continue
                    proxy_index = self._proxy_model.mapFromSource(source_index)
                    if proxy_index.isValid():
                        selection_model.select(
                            proxy_index,
                            QItemSelectionModel.SelectionFlag.Select
                            | QItemSelectionModel.SelectionFlag.Rows,
                        )

        self._suppress_selection_changes = False

    def _on_item_changed(self, item: QStandardItem) -> None:
        if self._suppress_changes or item.column() != 0:
            return

        annotation_key = item.data(ANNOTATION_KEY_ROLE)
        if not isinstance(annotation_key, str):
            return

        visible = item.checkState() == Qt.CheckState.Checked
        if self._on_visibility_changed is not None:
            self._on_visibility_changed(annotation_key, visible)

    def _on_header_clicked(self, section: int) -> None:
        if section not in (1, 2, 3):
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

        header = self._table_view.horizontalHeader()
        if header is not None:
            header.setSortIndicator(self._sort_section, self._sort_order)

        self._table_view.sortByColumn(self._sort_section, self._sort_order)

    def _on_selection_changed_internal(self, *_: Any) -> None:
        _debug_trace(
            f"AnnotationTableViewController._on_selection_changed_internal suppress={self._suppress_selection_changes}"
        )
        if self._suppress_selection_changes:
            return

        if self._on_selection_changed is None:
            return

        selected_key = self._selected_annotation_key()
        _debug_trace(
            f"AnnotationTableViewController._on_selection_changed_internal selected_key={selected_key!s}"
        )
        self._on_selection_changed(selected_key)

    def _selected_annotation_key(self) -> str | None:
        keys = self.selected_annotation_keys()
        return keys[0] if keys else None

    def selected_annotation_keys(self) -> list[str]:
        selection_model = self._table_view.selectionModel()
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
            key_index = self._model.index(source_index.row(), 0)
            annotation_key = self._model.data(key_index, ANNOTATION_KEY_ROLE)
            if isinstance(annotation_key, str):
                keys.append(annotation_key)
        return keys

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
        key_index = self._model.index(source_index.row(), 0)
        key_value = self._model.data(key_index, ANNOTATION_KEY_ROLE)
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
        for row in range(self._model.rowCount()):
            source_index = self._model.index(row, 0)
            row_key = self._model.data(source_index, ANNOTATION_KEY_ROLE)
            if row_key != annotation_key:
                continue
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
        selection_model = self._table_view.selectionModel()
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
        has_ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        has_shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        _debug_trace(
            f"AnnotationTableViewController.apply_click_selection selected_keys_before={selected_keys!r} has_ctrl={has_ctrl} has_shift={has_shift}"
        )

        if not has_ctrl and not has_shift:
            if len(selected_keys) == 1 and selected_keys[0] == annotation_key:
                _debug_trace("AnnotationTableViewController.apply_click_selection toggling off single-selected row")
                self._clear_selection_model_state()
                return
            _debug_trace("AnnotationTableViewController.apply_click_selection replacing selection")
            self._clear_selection_model_state()
            selection_model.select(
                proxy_index,
                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
            )
            self._table_view.scrollTo(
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
        self._table_view.scrollTo(
            proxy_index,
            QAbstractItemView.ScrollHint.PositionAtTop,
        )
