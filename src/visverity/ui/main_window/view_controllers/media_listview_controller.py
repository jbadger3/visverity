from __future__ import annotations
import logging

import importlib
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtGui import QContextMenuEvent, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QListView, QMenu, QWidget

from visverity.dataset.domain import DatasetQuery
from visverity.projects.media_roots import MediaRoots
from visverity.projects.project import Project

if TYPE_CHECKING:
    from visverity.projects.project_index import MediaRecord

_logger = logging.getLogger(__name__)


IMAGE_LIST_PAGE_SIZE = 200
IMAGE_PATH_ROLE = Qt.ItemDataRole.UserRole + 1
MEDIA_ID_ROLE = Qt.ItemDataRole.UserRole + 2
IMPORT_ID_ROLE = Qt.ItemDataRole.UserRole + 3
IS_LINKED_ROLE = Qt.ItemDataRole.UserRole + 4
BASE_LABEL_ROLE = Qt.ItemDataRole.UserRole + 5
BASE_TOOLTIP_ROLE = Qt.ItemDataRole.UserRole + 6
IS_DELETED_ROLE = Qt.ItemDataRole.UserRole + 7
_UNMAPPED_MESSAGE = "Linked media source is not mapped on this machine."


class MediaListViewController(QListView):
    """Provides paginated media loading into the media list view."""

    deleteSelectedImage = Signal(str)
    deleteSelectedMedia = Signal(int)
    selectedImageChanged = Signal(object)  # Path | None
    unmappedMediaSelected = Signal(int)
    relinkSourceRequested = Signal(int)
    restoreDeletedMedia = Signal(int)

    def __init__(
        self,
        parent: QWidget | None = None,
        page_size: int = IMAGE_LIST_PAGE_SIZE,
        workspace_dataset_view: Any | None = None,
    ) -> None:
        super().__init__(parent)

        self._page_size = page_size
        self._model = QStandardItemModel(self)
        self._project: Project | None = None
        self._workspace_dataset_view = (
            workspace_dataset_view or self._create_workspace_dataset_view()
        )
        self._connect_query_signal(self._workspace_dataset_view)
        self._offset = 0
        self._is_loading = False
        self._has_more = True
        self._media_errors: dict[int, tuple[str, str]] = {}

        self.setModel(self._model)
        scrollbar = self.verticalScrollBar()
        scrollbar.valueChanged.connect(self._on_scroll)

    def setModel(self, model) -> None:
        previous_selection_model = self.selectionModel()
        if previous_selection_model is not None:
            try:
                previous_selection_model.currentChanged.disconnect(
                    self._on_current_changed
                )
            except (TypeError, RuntimeError):
                pass

        super().setModel(model)

        current_selection_model = self.selectionModel()
        if current_selection_model is not None:
            current_selection_model.currentChanged.connect(self._on_current_changed)

    def clear(self) -> None:
        self._project = None
        self._offset = 0
        self._is_loading = False
        self._has_more = False
        self._media_errors.clear()
        self.clearSelection()
        self.setCurrentIndex(QModelIndex())
        self._model.clear()

    def set_workspace_dataset_view(self, workspace_dataset_view: Any) -> None:
        if workspace_dataset_view is self._workspace_dataset_view:
            return
        self._disconnect_query_signal(self._workspace_dataset_view)
        self._workspace_dataset_view = workspace_dataset_view
        self._connect_query_signal(workspace_dataset_view)

        # If a project is already active, reload rows from the newly bound seam.
        if self._project is not None:
            self.set_project(self._project)

    def _connect_query_signal(self, view: Any) -> None:
        view.activeQueryChanged.connect(self._on_active_query_changed)

    def _disconnect_query_signal(self, view: Any) -> None:
        view.activeQueryChanged.disconnect(self._on_active_query_changed)

    def _on_active_query_changed(self, query: Any) -> None:
        del query
        if self._project is not None:
            self.refresh()

    def _is_default_query(self) -> bool:
        return self._workspace_dataset_view.active_query == DatasetQuery()

    def set_project(self, project: Project | None) -> None:
        if project is None:
            self.clear()
            return

        if project is not self._project:
            self._media_errors.clear()
        self._project = project
        self.refresh()

    def refresh(self) -> None:
        """Reload the current media query."""
        self._offset = 0
        self._is_loading = False
        self._has_more = True
        self._model.clear()
        self.load_next_page()
        if self._model.rowCount() <= 0:
            self.setCurrentIndex(QModelIndex())
            return
        first_index = self._model.index(0, 0)
        if not first_index.isValid():
            return
        self.setCurrentIndex(first_index)

    @property
    def show_deleted(self) -> bool:
        """Return whether the current query includes deleted media."""
        return self._workspace_dataset_view.active_query.include_deleted

    def load_next_page(self) -> None:
        if self._project is None or not self._has_more or self._is_loading:
            return

        self._is_loading = True
        media_items = self._workspace_dataset_view.get_media_page(
            limit=self._page_size,
            offset=self._offset,
        )

        if not media_items:
            self._has_more = False
            self._is_loading = False
            return

        for media_item in media_items:
            item = self._create_item_from_media_item(media_item)
            self._model.appendRow(item)

        loaded_count = len(media_items)
        self._offset += loaded_count
        self._has_more = loaded_count == self._page_size
        self._is_loading = False

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Delete or event.key() == Qt.Key.Key_Backspace:
            current_index = self.currentIndex()
            if not current_index.isValid():
                return
            model = self.model()
            if model is None:
                return
            path_value = model.data(current_index, IMAGE_PATH_ROLE)
            media_id = model.data(current_index, MEDIA_ID_ROLE)
            if model.data(current_index, IS_DELETED_ROLE):
                event.accept()
                return
            if isinstance(media_id, int):
                self.deleteSelectedMedia.emit(media_id)
            if path_value is not None:
                self.deleteSelectedImage.emit(path_value)
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        index = self.indexAt(event.pos())
        if not index.isValid() and event.reason() == QContextMenuEvent.Reason.Keyboard:
            index = self.currentIndex()
        if not index.isValid():
            return
        media_id = index.data(MEDIA_ID_ROLE)
        if not isinstance(media_id, int):
            return
        menu = QMenu(self)
        restore = (
            menu.addAction("Restore image") if index.data(IS_DELETED_ROLE) else None
        )
        relink = (
            menu.addAction("Relink image source…")
            if index.data(IS_LINKED_ROLE) and restore is None
            else None
        )
        if restore is None and relink is None:
            return
        selected = menu.exec(event.globalPos())
        if restore is not None and selected is restore:
            self.restoreDeletedMedia.emit(media_id)
        elif relink is not None and selected is relink:
            self.relinkSourceRequested.emit(media_id)

    def refresh_linked_source(self, import_id: UUID) -> bool:
        """Refresh loaded paths and return whether the selected row was affected."""
        if self._project is None:
            return False
        roots = MediaRoots(self._project.uuid).load()
        current = self.currentIndex()
        selected_row = current.row() if current.isValid() else -1
        selected_path: Path | None = None
        selected_affected = False
        index = self._project.get_index()
        try:
            for row in range(self._model.rowCount()):
                item = self._model.item(row, 0)
                if not item.data(IS_LINKED_ROLE) or item.data(IMPORT_ID_ROLE) != str(
                    import_id
                ):
                    continue
                media = index.get_media(item.data(MEDIA_ID_ROLE))
                if (
                    media is None
                    or not media.is_linked
                    or media.import_id != str(import_id)
                ):
                    raise ValueError(
                        "A linked image changed while refreshing the list."
                    )
                resolved = self._project.resolve_media_path(media, roots=roots)
                item.setData(
                    str(resolved) if resolved is not None else None, IMAGE_PATH_ROLE
                )
                item.setToolTip(
                    f"{resolved}\nRight-click to relink this image source."
                    if resolved is not None
                    else "Linked media source is not mapped on this machine. Right-click to relink."
                )
                item.setData(item.toolTip(), BASE_TOOLTIP_ROLE)
                self._update_item_warning(item)
                if row == selected_row:
                    selected_affected = True
                    selected_path = resolved
        finally:
            index.close()
        if selected_affected:
            self.selectedImageChanged.emit(selected_path)
        return selected_affected

    @staticmethod
    def _normalize_path(path: Path | str) -> Path:
        candidate = Path(path)
        try:
            return candidate.resolve()
        except OSError:
            return candidate

    def _find_row_by_path(self, path_value: str) -> int:
        target = self._normalize_path(path_value)
        for row in range(self._model.rowCount()):
            row_path = self._model.item(row, 0).data(IMAGE_PATH_ROLE)
            if not isinstance(row_path, str):
                continue
            if self._normalize_path(row_path) == target:
                return row
        return -1

    def remove_image_path(self, path_value: str) -> bool:
        row = self._find_row_by_path(path_value)
        return self._remove_row(row)

    def remove_media_id(self, media_id: int) -> bool:
        row = next(
            (
                row
                for row in range(self._model.rowCount())
                if self._model.item(row, 0).data(MEDIA_ID_ROLE) == media_id
            ),
            -1,
        )
        return self._remove_row(row)

    def _remove_row(self, row: int) -> bool:
        if row < 0:
            return False

        current_index = self.currentIndex()
        was_current = current_index.isValid() and current_index.row() == row

        self._model.removeRow(row)
        if self._offset > 0:
            self._offset -= 1

        remaining = self._model.rowCount()
        if remaining <= 0:
            self.clearSelection()
            self.setCurrentIndex(QModelIndex())
            return was_current

        if was_current:
            replacement_row = min(row, remaining - 1)
            replacement = self._model.index(replacement_row, 0)
            if replacement.isValid():
                self.setCurrentIndex(replacement)
        return was_current

    def restore_image_path(self, path_value: str) -> bool:
        if self._project is None:
            return False
        if not self._is_default_query():
            # Ordered re-insertion is only valid for the unfiltered id-ordered list.
            return False
        if self._find_row_by_path(path_value) >= 0:
            return False

        media = self._find_media_for_path(path_value)
        if media is None:
            return False
        return self._restore_media(media)

    def restore_media_id(self, media_id: int) -> bool:
        if self._project is None or not self._is_default_query():
            return False
        for row in range(self._model.rowCount()):
            if self._model.item(row, 0).data(MEDIA_ID_ROLE) == media_id:
                return False
        index = self._project.get_index()
        try:
            media = index.get_media(media_id)
        finally:
            index.close()
        return False if media is None else self._restore_media(media)

    def _restore_media(self, media: MediaRecord) -> bool:
        item = self._create_item_from_media(media)
        insert_row = self._model.rowCount()
        for row in range(self._model.rowCount()):
            existing_media_id = self._model.item(row, 0).data(MEDIA_ID_ROLE)
            if isinstance(existing_media_id, int) and existing_media_id > media.id:
                insert_row = row
                break

        self._model.insertRow(insert_row, item)
        self._offset += 1

        if not self.currentIndex().isValid():
            index = self._model.index(insert_row, 0)
            if index.isValid():
                self.setCurrentIndex(index)
                return True
        return False

    def _create_item_from_media(self, media: MediaRecord) -> QStandardItem:
        resolved_path = (
            self._project.resolve_media_path(media)
            if self._project is not None
            else None
        )
        if resolved_path is not None:
            label = resolved_path.name
            tooltip = (
                f"{resolved_path}\nRight-click to relink this image source."
                if media.is_linked
                else str(resolved_path)
            )
            path_value = str(resolved_path)
        else:
            label = Path(media.rel_path).name if media.rel_path else f"media:{media.id}"
            tooltip = "Linked media source is not mapped on this machine. Right-click to relink."
            path_value = None

        item = QStandardItem(label)
        item.setEditable(False)
        item.setToolTip(tooltip)
        item.setData(path_value, IMAGE_PATH_ROLE)
        item.setData(media.id, MEDIA_ID_ROLE)
        item.setData(media.import_id, IMPORT_ID_ROLE)
        item.setData(media.is_linked, IS_LINKED_ROLE)
        item.setData(media.is_deleted, IS_DELETED_ROLE)
        if media.is_deleted:
            label += " (deleted)"
        item.setData(label, BASE_LABEL_ROLE)
        item.setData(tooltip, BASE_TOOLTIP_ROLE)
        self._update_item_warning(item)
        return item

    def _create_item_from_media_item(self, media_item: Any) -> QStandardItem:
        resolved_path = media_item.absolute_path
        label = media_item.display_name or f"media:{media_item.media_id}"
        tooltip = (
            (
                f"{resolved_path}\nRight-click to relink this image source."
                if media_item.is_linked
                else str(resolved_path)
            )
            if resolved_path is not None
            else "Linked media source is not mapped on this machine. Right-click to relink."
        )

        item = QStandardItem(label)
        item.setEditable(False)
        item.setToolTip(tooltip)
        item.setData(
            str(resolved_path) if resolved_path is not None else None, IMAGE_PATH_ROLE
        )
        item.setData(media_item.media_id, MEDIA_ID_ROLE)
        item.setData(media_item.import_id, IMPORT_ID_ROLE)
        item.setData(media_item.is_linked, IS_LINKED_ROLE)
        item.setData(media_item.is_deleted, IS_DELETED_ROLE)
        if media_item.is_deleted:
            label += " (deleted)"
        item.setData(label, BASE_LABEL_ROLE)
        item.setData(tooltip, BASE_TOOLTIP_ROLE)
        self._update_item_warning(item)
        return item

    def _update_item_warning(self, item: QStandardItem) -> None:
        media_id = item.data(MEDIA_ID_ROLE)
        path = item.data(IMAGE_PATH_ROLE)
        cached = self._media_errors.get(media_id)
        error = (
            _UNMAPPED_MESSAGE
            if item.data(IS_LINKED_ROLE) and path is None
            else cached[1]
            if cached is not None and cached[0] == path
            else None
        )
        label = item.data(BASE_LABEL_ROLE)
        tooltip = item.data(BASE_TOOLTIP_ROLE)
        item.setText(f"{label} ⚠️" if error else label)
        item.setToolTip(
            f"{error}\n{tooltip}"
            if error and not tooltip.startswith(error)
            else tooltip
        )

    def is_unmapped_media_selected(self, media_id: int) -> bool:
        """Check that the current row still represents an unmapped linked image."""
        current = self.currentIndex()
        return bool(
            current.isValid()
            and current.data(MEDIA_ID_ROLE) == media_id
            and current.data(IS_LINKED_ROLE)
            and current.data(IMAGE_PATH_ROLE) is None
        )

    def record_image_load_result(self, image_path: Path, error: str | None) -> None:
        """Track an encountered image-loading problem for the current project."""
        current = self.currentIndex()
        row = (
            current.row()
            if current.isValid() and current.data(IMAGE_PATH_ROLE) == str(image_path)
            else self._find_row_by_path(str(image_path))
        )
        if row < 0:
            return
        item = self._model.item(row, 0)
        media_id = item.data(MEDIA_ID_ROLE)
        if not isinstance(media_id, int):
            return
        if error is None:
            self._media_errors.pop(media_id, None)
        else:
            self._media_errors[media_id] = (str(item.data(IMAGE_PATH_ROLE)), error)
        self._update_item_warning(item)

    def _create_workspace_dataset_view(self) -> Any:
        module = importlib.import_module("visverity.dataset.workspace_dataset_view")
        view_cls = getattr(module, "WorkspaceDatasetView")
        return view_cls(provider=self._new_empty_provider(), parent=self)

    @staticmethod
    def _new_empty_provider() -> Any:
        module = importlib.import_module(
            "visverity.dataset.empty_workspace_dataset_provider"
        )
        provider_cls = getattr(module, "EmptyWorkspaceDatasetProvider")
        return provider_cls()

    def _find_media_for_path(self, path_value: str) -> MediaRecord | None:
        if self._project is None:
            return None
        return self._project.find_media_by_path(path_value)

    def _on_scroll(self, value: int) -> None:
        scrollbar = self.verticalScrollBar()
        threshold = max(0, scrollbar.maximum() - 2)
        if value >= threshold:
            self.load_next_page()

    def _on_current_changed(self, current: QModelIndex, previous: QModelIndex) -> None:
        del previous
        _logger.debug(
            f"MediaListViewController._on_current_changed valid={current.isValid() if current is not None else False} row={current.row() if current is not None and current.isValid() else -1}"
        )

        if not current.isValid():
            self.selectedImageChanged.emit(None)
            return
        if current.data(IS_DELETED_ROLE):
            self.selectedImageChanged.emit(None)
            return

        model = self.model()
        if model is None:
            self.selectedImageChanged.emit(None)
            return

        path_value = model.data(current, IMAGE_PATH_ROLE)
        _logger.debug(
            f"MediaListViewController._on_current_changed path_value={path_value!s}"
        )

        if path_value:
            selected_image_path = Path(path_value)
            self.selectedImageChanged.emit(selected_image_path)
            return

        self.selectedImageChanged.emit(None)
        media_id = model.data(current, MEDIA_ID_ROLE)
        if model.data(current, IS_LINKED_ROLE) and isinstance(media_id, int):
            self.unmappedMediaSelected.emit(media_id)
