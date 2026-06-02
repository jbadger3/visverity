from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView


class ModalityTableViewController:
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
