from __future__ import annotations

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QSortFilterProxyModel, Qt


IMAGE_LIST_PAGE_SIZE = 200
IMAGE_PATH_ROLE = Qt.ItemDataRole.UserRole + 1
CLASS_ID_ROLE = Qt.ItemDataRole.UserRole + 2
CLASS_COLOR_ROLE = Qt.ItemDataRole.UserRole + 3
ANNOTATION_KEY_ROLE = Qt.ItemDataRole.UserRole + 4


class _ClassSortProxyModel(QSortFilterProxyModel):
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


class _AnnotationSortProxyModel(QSortFilterProxyModel):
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

        if left.column() in (2, 3):
            left_value = str(left.data(Qt.ItemDataRole.DisplayRole) or "").casefold()
            right_value = str(right.data(Qt.ItemDataRole.DisplayRole) or "").casefold()
            return left_value < right_value

        return left.row() < right.row()
