from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QItemSelectionModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QColorDialog,
    QHeaderView,
    QListView,
    QTableView,
)

from visverity.annotation.annotation import (
    _category_id_value,
    _category_label,
    _default_category_color,
    _normalize_category_color,
)
from visverity.debug_trace import is_enabled as is_debug_trace_enabled
from visverity.projects.project import Project

IMAGE_LIST_PAGE_SIZE = 200
IMAGE_PATH_ROLE = Qt.ItemDataRole.UserRole + 1
CATEGORY_ID_ROLE = Qt.ItemDataRole.UserRole + 2
CATEGORY_COLOR_ROLE = Qt.ItemDataRole.UserRole + 3
ANNOTATION_KEY_ROLE = Qt.ItemDataRole.UserRole + 4
_DEBUG_TRACE_COUNTER = 0


def _debug_trace(message: str) -> None:
    if not is_debug_trace_enabled():
        return
    global _DEBUG_TRACE_COUNTER
    _DEBUG_TRACE_COUNTER += 1
    print(f"[TRACE list {_DEBUG_TRACE_COUNTER:05d}] {message}", flush=True)


class ImageListController:
    """Provides paginated image loading into the left-panel list view."""

    def __init__(
        self,
        list_view: QListView,
        page_size: int = IMAGE_LIST_PAGE_SIZE,
        on_selection_changed: Callable[[Path | None], None] | None = None,
    ) -> None:
        self._list_view = list_view
        self._page_size = page_size
        self._model = QStandardItemModel(self._list_view)
        self._project: Project | None = None
        self._on_selection_changed = on_selection_changed
        self._offset = 0
        self._is_loading = False
        self._has_more = True

        self._list_view.setModel(self._model)
        scrollbar = self._list_view.verticalScrollBar()
        scrollbar.valueChanged.connect(self._on_scroll)
        self._list_view.selectionModel().currentChanged.connect(self._on_current_changed)

    def clear(self) -> None:
        self._project = None
        self._offset = 0
        self._is_loading = False
        self._has_more = False
        self._list_view.clearSelection()
        self._list_view.setCurrentIndex(QModelIndex())
        self._model.clear()
        if self._on_selection_changed is not None:
            self._on_selection_changed(None)

    def set_project(self, project: Project | None) -> None:
        if project is None:
            self.clear()
            return

        self._project = project
        self._offset = 0
        self._is_loading = False
        self._has_more = True
        self._model.clear()
        self.load_next_page()
        if self._model.rowCount() <= 0:
            return
        first_index = self._model.index(0, 0)
        if not first_index.isValid():
            return
        self._list_view.setCurrentIndex(first_index)

    def load_next_page(self) -> None:
        if self._project is None or not self._has_more or self._is_loading:
            return

        self._is_loading = True
        index = self._project.get_index()
        try:
            assets = index.list_assets(limit=self._page_size, offset=self._offset)
        finally:
            index.close()

        if not assets:
            self._has_more = False
            self._is_loading = False
            return

        for asset in assets:
            resolved_path = self._resolve_asset_path(asset.rel_path, asset.source_path)
            if resolved_path is not None:
                label = resolved_path.name
                tooltip = str(resolved_path)
            else:
                label = f"asset:{asset.id}"
                tooltip = label

            item = QStandardItem(label)
            item.setEditable(False)
            item.setToolTip(tooltip)
            item.setData(str(resolved_path) if resolved_path is not None else None, IMAGE_PATH_ROLE)
            self._model.appendRow(item)

        loaded_count = len(assets)
        self._offset += loaded_count
        self._has_more = loaded_count == self._page_size
        self._is_loading = False

    def _on_scroll(self, value: int) -> None:
        scrollbar = self._list_view.verticalScrollBar()
        threshold = max(0, scrollbar.maximum() - 2)
        if value >= threshold:
            self.load_next_page()

    def _on_current_changed(self, current, previous) -> None:
        del previous
        _debug_trace(
            f"ImageListController._on_current_changed valid={current.isValid() if current is not None else False} row={current.row() if current is not None and current.isValid() else -1}"
        )
        if self._on_selection_changed is None:
            return

        if not current.isValid():
            self._on_selection_changed(None)
            return

        path_value = self._model.data(current, IMAGE_PATH_ROLE)
        _debug_trace(f"ImageListController._on_current_changed path_value={path_value!s}")
        if path_value:
            self._on_selection_changed(Path(path_value))
            return

        self._on_selection_changed(None)

    def _resolve_asset_path(
        self,
        rel_path: str | None,
        source_path: str | None,
    ) -> Path | None:
        if self._project is None:
            return None
        if rel_path:
            return self._project.path / rel_path
        if source_path:
            return Path(source_path)
        return None


class _CategorySortProxyModel(QSortFilterProxyModel):
    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        if left.column() == 1:
            left_value = left.data(Qt.ItemDataRole.DisplayRole)
            right_value = right.data(Qt.ItemDataRole.DisplayRole)
            try:
                return int(left_value) < int(right_value)
            except (TypeError, ValueError):
                return str(left_value or "") < str(right_value or "")

        if left.column() == 2:
            left_value = str(left.data(Qt.ItemDataRole.DisplayRole) or "").casefold()
            right_value = str(right.data(Qt.ItemDataRole.DisplayRole) or "").casefold()
            return left_value < right_value

        return left.row() < right.row()


class _AnnotationSortProxyModel(QSortFilterProxyModel):
    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        if left.column() == 1:
            left_value = left.data(Qt.ItemDataRole.DisplayRole)
            right_value = right.data(Qt.ItemDataRole.DisplayRole)
            try:
                return int(left_value) < int(right_value)
            except (TypeError, ValueError):
                return str(left_value or "") < str(right_value or "")

        if left.column() in (2, 3):
            left_value = str(left.data(Qt.ItemDataRole.DisplayRole) or "").casefold()
            right_value = str(right.data(Qt.ItemDataRole.DisplayRole) or "").casefold()
            return left_value < right_value

        return left.row() < right.row()


class ModalityListController:
    """Renders project modalities as a visibility table."""

    def __init__(
        self,
        table_view: QTableView,
        on_visibility_changed: Callable[[str, bool], None] | None = None,
    ) -> None:
        self._table_view = table_view
        self._model = QStandardItemModel(0, 2, self._table_view)
        self._on_visibility_changed = on_visibility_changed
        self._suppress_changes = False

        self._model.setHorizontalHeaderLabels(["Visible", "Modality"])
        self._table_view.setModel(self._model)
        self._table_view.setAlternatingRowColors(True)
        self._table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table_view.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._table_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table_view.verticalHeader().setVisible(False)
        self._table_view.setWordWrap(False)

        header = self._table_view.horizontalHeader()
        if header is not None:
            header.setHighlightSections(False)
            header.setSectionsClickable(False)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)

        self._model.itemChanged.connect(self._on_item_changed)

    def clear(self) -> None:
        if self._model.rowCount() <= 0:
            return

        previous_suppression = self._suppress_changes
        self._suppress_changes = True
        try:
            selection_model = self._table_view.selectionModel()
            if selection_model is not None:
                selection_model.clearSelection()
            self._model.removeRows(0, self._model.rowCount())
        finally:
            self._suppress_changes = previous_suppression

    def set_modalities(self, modalities: list[str], visibility_by_name: dict[str, bool]) -> None:
        self._suppress_changes = True
        self.clear()

        for modality in modalities:
            visible_item = QStandardItem()
            visible_item.setEditable(False)
            visible_item.setCheckable(True)
            visible_item.setCheckState(
                Qt.CheckState.Checked
                if visibility_by_name.get(modality, True)
                else Qt.CheckState.Unchecked
            )
            visible_item.setData(modality, Qt.ItemDataRole.UserRole)

            modality_item = QStandardItem(modality)
            modality_item.setEditable(False)
            modality_item.setData(modality, Qt.ItemDataRole.UserRole)

            self._model.appendRow([visible_item, modality_item])

        self._suppress_changes = False

    def _on_item_changed(self, item: QStandardItem) -> None:
        if self._suppress_changes or item.column() != 0:
            return

        modality = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(modality, str):
            return

        visible = item.checkState() == Qt.CheckState.Checked
        if self._on_visibility_changed is not None:
            self._on_visibility_changed(modality, visible)


class CategoryListController:
    """Renders categories as a table and emits visibility/color changes."""

    def __init__(
        self,
        table_view: QTableView,
        on_visibility_changed: Callable[[int, bool], None] | None = None,
        on_name_changed: Callable[[int, str], None] | None = None,
        on_color_changed: Callable[[int, str], None] | None = None,
    ) -> None:
        self._table_view = table_view
        self._model = QStandardItemModel(0, 4, self._table_view)
        self._proxy_model = _CategorySortProxyModel(self._table_view)
        self._on_visibility_changed = on_visibility_changed
        self._on_name_changed = on_name_changed
        self._on_color_changed = on_color_changed
        self._suppress_changes = False
        self._sort_section = 1
        self._sort_order = Qt.SortOrder.AscendingOrder

        self._model.setHorizontalHeaderLabels(["Visibility", "ID", "Name", "Color"])
        self._proxy_model.setSourceModel(self._model)
        self._proxy_model.setDynamicSortFilter(True)
        self._table_view.setModel(self._proxy_model)
        self._table_view.setAlternatingRowColors(True)
        self._table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table_view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table_view.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.SelectedClicked
        )
        self._table_view.verticalHeader().setVisible(False)
        self._table_view.setWordWrap(False)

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
        self._table_view.doubleClicked.connect(self._on_index_double_clicked)

    def clear(self) -> None:
        if self._model.rowCount() > 0:
            self._model.removeRows(0, self._model.rowCount())

    def set_categories(
        self,
        categories: list[dict[str, Any]],
        visibility_by_id: dict[int, bool],
        colors_by_id: dict[int, str],
    ) -> None:
        self._suppress_changes = True
        self.clear()

        for category in categories:
            category_id = _category_id_value(category)
            if category_id is None:
                continue

            visible_item = QStandardItem()
            visible_item.setEditable(False)
            visible_item.setCheckable(True)
            visible = visibility_by_id.get(category_id, True)
            visible_item.setCheckState(Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked)

            id_item = QStandardItem(str(category_id))
            id_item.setEditable(False)

            name_item = QStandardItem(_category_label(category, category_id))
            name_item.setEditable(True)

            color_hex = colors_by_id.get(
                category_id,
                _normalize_category_color(category.get("color"), category_id),
            )
            color_item = QStandardItem("")
            color_item.setEditable(False)
            self._apply_color_item_style(color_item, color_hex)

            for item in (visible_item, id_item, name_item, color_item):
                item.setData(category_id, CATEGORY_ID_ROLE)

            self._model.appendRow([visible_item, id_item, name_item, color_item])

        self._suppress_changes = False
        self._table_view.sortByColumn(self._sort_section, self._sort_order)

    def _on_item_changed(self, item: QStandardItem) -> None:
        if self._suppress_changes:
            return

        category_id = item.data(CATEGORY_ID_ROLE)
        if not isinstance(category_id, int):
            return

        if item.column() == 0:
            visible = item.checkState() == Qt.CheckState.Checked
            if self._on_visibility_changed is not None:
                self._on_visibility_changed(category_id, visible)
            return

        if item.column() == 2:
            cleaned_name = item.text().strip()
            if not cleaned_name:
                cleaned_name = f"Category {category_id}"
                self._suppress_changes = True
                item.setText(cleaned_name)
                self._suppress_changes = False
            if self._on_name_changed is not None:
                self._on_name_changed(category_id, cleaned_name)

    def _on_index_double_clicked(self, index: QModelIndex) -> None:
        if not index.isValid() or index.column() != 3:
            return

        source_index = self._proxy_model.mapToSource(index)
        if not source_index.isValid():
            return

        category_id = self._category_id_for_row(source_index.row())
        if category_id is None:
            return

        color_item = self._model.item(source_index.row(), 3)
        if color_item is None:
            return

        current_color = QColor(color_item.text())
        if not current_color.isValid():
            current_color = _default_category_color(category_id)

        selected = QColorDialog.getColor(
            current_color,
            self._table_view.window(),
            "Select Category Color",
        )
        if not selected.isValid():
            return

        color_hex = selected.name(QColor.NameFormat.HexRgb).upper()

        self._suppress_changes = True
        color_item.setText("")
        self._apply_color_item_style(color_item, color_hex)
        self._suppress_changes = False

        if self._on_color_changed is not None:
            self._on_color_changed(category_id, color_hex)

    def _category_id_for_row(self, row: int) -> int | None:
        item = self._model.item(row, 0)
        if item is None:
            return None
        category_id = item.data(CATEGORY_ID_ROLE)
        if isinstance(category_id, int):
            return category_id
        return None

    def selected_category_id(self) -> int | None:
        selection_model = self._table_view.selectionModel()
        if selection_model is None:
            return None

        selected_rows = selection_model.selectedRows()
        if not selected_rows:
            return None

        source_index = self._proxy_model.mapToSource(selected_rows[0])
        if not source_index.isValid():
            return None

        return self._category_id_for_row(source_index.row())

    def select_category_id(self, category_id: int) -> bool:
        source_row = -1
        for row in range(self._model.rowCount()):
            if self._category_id_for_row(row) == category_id:
                source_row = row
                break

        if source_row < 0:
            return False

        source_index = self._model.index(source_row, 0)
        if not source_index.isValid():
            return False

        proxy_index = self._proxy_model.mapFromSource(source_index)
        if not proxy_index.isValid():
            return False

        selection_model = self._table_view.selectionModel()
        if selection_model is None:
            return False

        self._table_view.setFocus(Qt.FocusReason.ShortcutFocusReason)
        selection_model.setCurrentIndex(
            proxy_index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows
            | QItemSelectionModel.SelectionFlag.Current,
        )
        self._table_view.selectRow(proxy_index.row())
        self._table_view.scrollTo(proxy_index)
        return True

    def _on_header_clicked(self, section: int) -> None:
        if section not in (1, 2):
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

    def _apply_color_item_style(self, item: QStandardItem, color_hex: str) -> None:
        color = QColor(color_hex)
        if not color.isValid():
            color = QColor("#808080")
        normalized_hex = color.name(QColor.NameFormat.HexRgb).upper()
        item.setData(normalized_hex, CATEGORY_COLOR_ROLE)
        item.setBackground(color)
        item.setForeground(QColor("#000000") if color.lightness() > 140 else QColor("#FFFFFF"))
        item.setToolTip(f"Double-click to customize this category color ({normalized_hex})")


class AnnotationListController:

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
            f"AnnotationListController._on_selection_changed_internal suppress={self._suppress_selection_changes}"
        )
        if self._suppress_selection_changes:
            return

        if self._on_selection_changed is None:
            return

        selected_key = self._selected_annotation_key()
        _debug_trace(
            f"AnnotationListController._on_selection_changed_internal selected_key={selected_key!s}"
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
            f"AnnotationListController._on_table_pressed selected_keys={self._pressed_selected_keys!r} modifiers={self._pressed_modifiers!s}"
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
            f"AnnotationListController._on_table_pressed clicked_key={self._pressed_clicked_key!s}"
        )

    def _on_table_clicked(self, _index: QModelIndex) -> None:
        clicked_key = self._pressed_clicked_key
        _debug_trace(f"AnnotationListController._on_table_clicked clicked_key={clicked_key!s}")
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
            f"AnnotationListController.apply_click_selection start key={annotation_key!s} modifiers={modifiers!s}"
        )
        selection_model = self._table_view.selectionModel()
        if selection_model is None:
            _debug_trace("AnnotationListController.apply_click_selection selection_model missing")
            return

        if annotation_key is None:
            _debug_trace("AnnotationListController.apply_click_selection clear selection")
            self._clear_selection_model_state()
            return

        proxy_index = self._proxy_index_for_annotation_key(annotation_key)
        if not proxy_index.isValid():
            _debug_trace("AnnotationListController.apply_click_selection invalid proxy index")
            return

        selected_keys = self.selected_annotation_keys()
        has_ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        has_shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        _debug_trace(
            f"AnnotationListController.apply_click_selection selected_keys_before={selected_keys!r} has_ctrl={has_ctrl} has_shift={has_shift}"
        )

        if not has_ctrl and not has_shift:
            if len(selected_keys) == 1 and selected_keys[0] == annotation_key:
                _debug_trace("AnnotationListController.apply_click_selection toggling off single-selected row")
                self._clear_selection_model_state()
                return
            _debug_trace("AnnotationListController.apply_click_selection replacing selection")
            self._clear_selection_model_state()
            selection_model.select(
                proxy_index,
                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
            )
            return

        if has_ctrl and annotation_key in selected_keys:
            _debug_trace("AnnotationListController.apply_click_selection ctrl-deselect")
            selection_model.select(
                proxy_index,
                QItemSelectionModel.SelectionFlag.Deselect | QItemSelectionModel.SelectionFlag.Rows,
            )
            return

        _debug_trace("AnnotationListController.apply_click_selection additive select")
        selection_model.select(
            proxy_index,
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )
