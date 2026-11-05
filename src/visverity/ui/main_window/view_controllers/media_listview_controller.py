from __future__ import annotations
import logging

_logger = logging.getLogger(__name__)

import importlib
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel, QPalette
from PySide6.QtWidgets import QListView, QWidget

from visverity.dataset.domain import DatasetQuery
from visverity.projects.project import Project
from visverity.state.app_state import app_state
from visverity.state.selection_state import SelectionState
from visverity.ui.main_window.view_controllers._shared import IMAGE_LIST_PAGE_SIZE, IMAGE_PATH_ROLE

if TYPE_CHECKING:
    from visverity.projects.project_index import MediaRecord


MEDIA_ID_ROLE = Qt.ItemDataRole.UserRole + 110


class MediaListViewController(QListView):
    """Provides paginated media loading into the media list view."""
    deleteSelectedImage = Signal(str)
    selectedImageChanged = Signal(object) # Path | None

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
        self._workspace_dataset_view = workspace_dataset_view or self._create_workspace_dataset_view()
        self._connect_query_signal(self._workspace_dataset_view)
        self._offset = 0
        self._is_loading = False
        self._has_more = True

        self.setModel(self._model)
        scrollbar = self.verticalScrollBar()
        scrollbar.valueChanged.connect(self._on_scroll)




    def setModel(self, model) -> None:
        previous_selection_model = self.selectionModel()
        if previous_selection_model is not None:
            try:
                previous_selection_model.currentChanged.disconnect(self._on_current_changed)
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
            self._reload()

    def _is_default_query(self) -> bool:
        return self._workspace_dataset_view.active_query == DatasetQuery()

    def set_project(self, project: Project | None) -> None:
        if project is None:
            self.clear()
            return

        self._project = project
        self._reload()

    def _reload(self) -> None:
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
            if path_value is None:
                return
            self.deleteSelectedImage.emit(path_value)
            event.accept()
            return
        super().keyPressEvent(event)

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
        resolved_path = self._resolve_asset_path(media.rel_path)
        if resolved_path is not None:
            label = resolved_path.name
            tooltip = str(resolved_path)
            path_value = str(resolved_path)
        else:
            label = f"media:{media.id}"
            tooltip = label
            path_value = None

        item = QStandardItem(label)
        item.setEditable(False)
        item.setToolTip(tooltip)
        item.setData(path_value, IMAGE_PATH_ROLE)
        item.setData(media.id, MEDIA_ID_ROLE)
        return item

    def _create_item_from_media_item(self, media_item: Any) -> QStandardItem:
        resolved_path = media_item.absolute_path
        label = media_item.display_name or resolved_path.name
        tooltip = str(resolved_path)

        item = QStandardItem(label)
        item.setEditable(False)
        item.setToolTip(tooltip)
        item.setData(str(resolved_path), IMAGE_PATH_ROLE)
        item.setData(media_item.media_id, MEDIA_ID_ROLE)
        return item

    def _create_workspace_dataset_view(self) -> Any:
        module = importlib.import_module("visverity.dataset.workspace_dataset_view")
        view_cls = getattr(module, "WorkspaceDatasetView")
        return view_cls(provider=self._new_empty_provider(), parent=self)

    @staticmethod
    def _new_empty_provider() -> Any:
        module = importlib.import_module("visverity.dataset.empty_workspace_dataset_provider")
        provider_cls = getattr(module, "EmptyWorkspaceDatasetProvider")
        return provider_cls()

    def _find_media_for_path(self, path_value: str) -> MediaRecord | None:
        if self._project is None:
            return None

        normalized = self._normalize_path(path_value)
        project_root = self._normalize_path(self._project.path)

        rel_path: str | None
        try:
            rel_path = normalized.relative_to(project_root).as_posix()
        except ValueError:
            rel_path = None

        index = self._project.get_index()
        try:
            return index.find_media_by_rel_path(rel_path) if rel_path else None
        finally:
            index.close()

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

        model = self.model()
        if model is None:
            self.selectedImageChanged.emit(None)
            return

        path_value = model.data(current, IMAGE_PATH_ROLE)
        _logger.debug(f"MediaListViewController._on_current_changed path_value={path_value!s}")

        if path_value:
            selected_image_path = Path(path_value)
            self.selectedImageChanged.emit(selected_image_path)
            return

        self.selectedImageChanged.emit(None)

    def _resolve_asset_path(self, rel_path: str | None) -> Path | None:
        if self._project is None:
            return None
        if rel_path:
            return self._project.path / rel_path
        return None