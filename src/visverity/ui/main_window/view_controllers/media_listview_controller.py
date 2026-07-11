from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QListView, QWidget

from visverity.projects.project import Project
from visverity.state.app_state import app_state
from visverity.state.selection_state import SelectionState
from visverity.ui.main_window.view_controllers._shared import IMAGE_LIST_PAGE_SIZE, IMAGE_PATH_ROLE, _debug_trace


class MediaListViewController(QListView):
    """Provides paginated media loading into the media list view."""
    deleteSelectedImage = Signal(str)
    selectedImageChanged = Signal(object) # Path | None

    def __init__(
        self,
        parent: QWidget | None = None,
        page_size: int = IMAGE_LIST_PAGE_SIZE,
    ) -> None:
        super().__init__(parent)
    
        self._page_size = page_size
        self._model = QStandardItemModel(self)
        self._project: Project | None = None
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
        self.setCurrentIndex(first_index)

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

    def keyPressEvent(self, event) -> None:
        super().keyPressEvent(event)
        if event.key() == Qt.Key.Key_Delete:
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
            self.selectedImageChanged.emit(None)

    def _on_scroll(self, value: int) -> None:
        scrollbar = self.verticalScrollBar()
        threshold = max(0, scrollbar.maximum() - 2)
        if value >= threshold:
            self.load_next_page()

    def _on_current_changed(self, current, previous) -> None:
        del previous
        _debug_trace(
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
        _debug_trace(f"MediaListViewController._on_current_changed path_value={path_value!s}")

        if path_value:
            selected_image_path = Path(path_value)
            self.selectedImageChanged.emit(selected_image_path)
            return

        self.selectedImageChanged.emit(None)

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