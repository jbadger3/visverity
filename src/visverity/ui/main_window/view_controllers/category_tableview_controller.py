from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QItemSelectionModel, QModelIndex, Qt
from PySide6.QtGui import QColor, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QAbstractItemView, QColorDialog, QHeaderView, QTableView

from visverity.annotation.shared.category_colors import default_category_color, normalize_category_color
from visverity.annotation.shared.category_helpers import category_id_value, category_label
from visverity.ui.main_window.view_controllers._shared import CATEGORY_COLOR_ROLE, CATEGORY_ID_ROLE, _CategorySortProxyModel


class CategoryTableViewController:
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
            category_id = category_id_value(category)
            if category_id is None:
                continue

            visible_item = QStandardItem()
            visible_item.setEditable(False)
            visible_item.setCheckable(True)
            visible = visibility_by_id.get(category_id, True)
            visible_item.setCheckState(Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked)

            id_item = QStandardItem(str(category_id))
            id_item.setEditable(False)

            name_item = QStandardItem(category_label(category, category_id))
            name_item.setEditable(True)

            color_hex = colors_by_id.get(
                category_id,
                normalize_category_color(category.get("color"), category_id),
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
            current_color = default_category_color(category_id)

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
