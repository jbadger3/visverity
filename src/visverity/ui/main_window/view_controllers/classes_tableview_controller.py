from __future__ import annotations

from typing import Any
from PySide6.QtCore import (
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QColorDialog,
    QHeaderView,
    QStyledItemDelegate,
    QTableView,
    QWidget,
)

from visverity.annotation.shared.class_colors import (
    default_class_color,
    normalize_class_color,
)
from visverity.annotation.shared.class_helpers import class_id_value, class_label
from visverity.services.settings import settings_defaults as defaults


CLASS_ID_ROLE = Qt.ItemDataRole.UserRole + 2
CLASS_COLOR_ROLE = Qt.ItemDataRole.UserRole + 3
CLASS_ARCHIVED_ROLE = Qt.ItemDataRole.UserRole + 5


class _ClassSortProxyModel(QSortFilterProxyModel):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.show_archived = False

    def set_show_archived(self, show: bool) -> None:
        if show == self.show_archived:
            return
        self.beginFilterChange()
        self.show_archived = show
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def filterAcceptsRow(
        self,
        source_row: int,
        source_parent: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        model = self.sourceModel()
        if model is None:
            return False
        index = model.index(source_row, 0, source_parent)
        return self.show_archived or not bool(index.data(CLASS_ARCHIVED_ROLE))

    def lessThan(
        self,
        left: QModelIndex | QPersistentModelIndex,
        right: QModelIndex | QPersistentModelIndex,
    ) -> bool:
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


class ClassesTableModel(QStandardItemModel):
    def __init__(self, parent: Any = None) -> None:
        super().__init__(0, 4, parent)
        self.setHorizontalHeaderLabels(["Visibility", "ID", "Name", "Color"])


class _ClassColorDelegate(QStyledItemDelegate):
    def paint(
        self, painter: QPainter, option: Any, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        super().paint(painter, option, index)

        color = QColor(index.data(CLASS_COLOR_ROLE))
        if not color.isValid():
            return

        painter.save()
        painter.fillRect(option.rect, color)
        painter.restore()


class ClassesTableViewController(QTableView):
    classNameChanged = Signal(int, str)
    classColorChanged = Signal(int, str)
    classVisibilityChanged = Signal(int, bool)
    """Renders classes as a table and emits visibility/color changes."""

    def __init__(
        self,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.class_table_model = ClassesTableModel(self)
        self._proxy_model = _ClassSortProxyModel(self)
        self._suppress_changes = False
        self._classes_editable = True
        self._sort_section = 1
        self._sort_order = Qt.SortOrder.AscendingOrder
        self._color_palette = defaults.COLOR_PALETTE

        self._proxy_model.setSourceModel(self.class_table_model)
        self._proxy_model.setDynamicSortFilter(True)
        self.setModel(self._proxy_model)
        self.setItemDelegateForColumn(3, _ClassColorDelegate(self))
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.SelectedClicked
        )
        self.verticalHeader().setVisible(False)
        self.setWordWrap(False)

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
            header.sectionClicked.connect(self._on_header_clicked)

        self.class_table_model.itemChanged.connect(self._on_item_changed)
        self.doubleClicked.connect(self._on_index_double_clicked)

    def clear(self) -> None:
        if self.class_table_model.rowCount() > 0:
            self.class_table_model.removeRows(0, self.class_table_model.rowCount())

    def set_color_palette(self, palette_name: str) -> None:
        if palette_name not in defaults.COLOR_PALETTES:
            raise ValueError(f"Unsupported color palette: {palette_name}")
        self._color_palette = palette_name

    def set_classes_editable(self, editable: bool) -> None:
        """Enable class name and color editing without disabling selection."""
        self._classes_editable = editable
        self._suppress_changes = True
        try:
            for row in range(self.class_table_model.rowCount()):
                item = self.class_table_model.item(row, 2)
                if item is not None:
                    item.setEditable(editable and not item.data(CLASS_ARCHIVED_ROLE))
        finally:
            self._suppress_changes = False

    def set_show_archived(self, show: bool) -> None:
        """Show or hide archived classes in the table."""
        self._proxy_model.set_show_archived(show)

    def set_classes(
        self,
        classes: list[dict[str, Any]],
        visibility_by_id: dict[int, bool],
        colors_by_id: dict[int, str],
    ) -> None:
        self._suppress_changes = True
        self.clear()

        for class_def in classes:
            class_id = class_id_value(class_def)
            if class_id is None:
                continue
            archived = bool(class_def.get("is_archived", False))

            visible_item = QStandardItem()
            visible_item.setEditable(False)
            visible_item.setCheckable(True)
            visible = visibility_by_id.get(class_id, True)
            visible_item.setCheckState(
                Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked
            )

            id_item = QStandardItem(str(class_id))
            id_item.setEditable(False)

            name = class_label(class_def, class_id)
            name_item = QStandardItem(f"{name} (archived)" if archived else name)
            name_item.setEditable(self._classes_editable and not archived)

            color_hex = colors_by_id.get(
                class_id,
                normalize_class_color(
                    class_def.get("color"), class_id, self._color_palette
                ),
            )
            color_item = QStandardItem("")
            color_item.setEditable(False)
            self._apply_color_item_style(color_item, color_hex)

            for item in (visible_item, id_item, name_item, color_item):
                item.setData(class_id, CLASS_ID_ROLE)
                item.setData(archived, CLASS_ARCHIVED_ROLE)

            self.class_table_model.appendRow(
                [visible_item, id_item, name_item, color_item]
            )

        self._suppress_changes = False
        self.sortByColumn(self._sort_section, self._sort_order)

    def update_class_colors(self, colors_by_id: dict[int, str]) -> None:
        self._suppress_changes = True
        try:
            for row in range(self.class_table_model.rowCount()):
                class_id = self._class_id_for_row(row)
                color_hex = colors_by_id.get(class_id) if class_id is not None else None
                color_item = self.class_table_model.item(row, 3)
                if color_hex is not None and color_item is not None:
                    if color_item.data(CLASS_COLOR_ROLE) != color_hex:
                        self._apply_color_item_style(color_item, color_hex)
        finally:
            self._suppress_changes = False

    def update_class_name(self, class_id: int, name: str) -> None:
        """Restore or update a displayed class name without emitting an edit."""
        self._suppress_changes = True
        try:
            for row in range(self.class_table_model.rowCount()):
                if self._class_id_for_row(row) == class_id:
                    item = self.class_table_model.item(row, 2)
                    if item is not None:
                        item.setText(name)
                    break
        finally:
            self._suppress_changes = False

    def _on_item_changed(self, item: QStandardItem) -> None:
        if self._suppress_changes:
            return

        class_id = item.data(CLASS_ID_ROLE)
        if not isinstance(class_id, int):
            return

        if item.column() == 0:
            visible = item.checkState() == Qt.CheckState.Checked
            self.classVisibilityChanged.emit(class_id, visible)
            return

        if item.column() == 2:
            cleaned_name = item.text().strip()
            if not cleaned_name:
                cleaned_name = f"Class {class_id}"
                self._suppress_changes = True
                item.setText(cleaned_name)
                self._suppress_changes = False
            self.classNameChanged.emit(class_id, cleaned_name)

    def _on_index_double_clicked(self, index: QModelIndex) -> None:
        if not self._classes_editable or not index.isValid() or index.column() != 3:
            return

        source_index = self._proxy_model.mapToSource(index)
        if not source_index.isValid():
            return
        if source_index.data(CLASS_ARCHIVED_ROLE):
            return

        class_id = self._class_id_for_row(source_index.row())
        if class_id is None:
            return

        color_item = self.class_table_model.item(source_index.row(), 3)
        if color_item is None:
            return

        current_color = QColor(color_item.data(CLASS_COLOR_ROLE))
        if not current_color.isValid():
            current_color = default_class_color(class_id, self._color_palette)

        selected = QColorDialog.getColor(
            current_color,
            self.window(),
            "Select Class Color",
        )
        if not selected.isValid():
            return

        color_hex = selected.name(QColor.NameFormat.HexRgb).upper()

        self._suppress_changes = True
        color_item.setText("")
        self._apply_color_item_style(color_item, color_hex)
        self._suppress_changes = False

        self.classColorChanged.emit(class_id, color_hex)

    def _class_id_for_row(self, row: int) -> int | None:
        item = self.class_table_model.item(row, 0)
        if item is None:
            return None
        class_id = item.data(CLASS_ID_ROLE)
        if isinstance(class_id, int):
            return class_id
        return None

    def selected_class_id(self) -> int | None:
        selection_model = self.selectionModel()
        if selection_model is None:
            return None

        selected_rows = selection_model.selectedRows()
        if not selected_rows:
            return None

        source_index = self._proxy_model.mapToSource(selected_rows[0])
        if not source_index.isValid():
            return None

        return self._class_id_for_row(source_index.row())

    def selected_assignable_class_id(self) -> int | None:
        """Return the selected class only if it can receive new annotations."""
        selection_model = self.selectionModel()
        if selection_model is None:
            return None
        rows = selection_model.selectedRows()
        if not rows or rows[0].data(CLASS_ARCHIVED_ROLE):
            return None
        return self.selected_class_id()

    def select_class_id(self, class_id: int) -> bool:
        source_row = -1
        for row in range(self.class_table_model.rowCount()):
            if self._class_id_for_row(row) == class_id:
                source_row = row
                break

        if source_row < 0:
            return False

        source_index = self.class_table_model.index(source_row, 0)
        if not source_index.isValid():
            return False

        proxy_index = self._proxy_model.mapFromSource(source_index)
        if not proxy_index.isValid():
            return False

        selection_model = self.selectionModel()
        if selection_model is None:
            return False

        self.setFocus(Qt.FocusReason.ShortcutFocusReason)
        selection_model.setCurrentIndex(
            proxy_index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows
            | QItemSelectionModel.SelectionFlag.Current,
        )
        self.selectRow(proxy_index.row())
        self.scrollTo(proxy_index)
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

        header = self.horizontalHeader()
        if header is not None:
            header.setSortIndicator(self._sort_section, self._sort_order)

        self.sortByColumn(self._sort_section, self._sort_order)

    def _apply_color_item_style(self, item: QStandardItem, color_hex: str) -> None:
        color = QColor(color_hex)
        if not color.isValid():
            color = QColor("#808080")
        normalized_hex = color.name(QColor.NameFormat.HexRgb).upper()
        item.setData(normalized_hex, CLASS_COLOR_ROLE)
        item.setBackground(color)
        item.setForeground(
            QColor("#000000") if color.lightness() > 140 else QColor("#FFFFFF")
        )
        item.setToolTip(
            f"Double-click to customize this class color ({normalized_hex})"
        )
