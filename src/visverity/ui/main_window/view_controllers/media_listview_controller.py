from __future__ import annotations
import logging

import importlib
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

import shiboken6
from PySide6.QtCore import QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QContextMenuEvent, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QListView, QMenu, QWidget

from visverity.dataset.domain import DatasetMediaItem, DatasetQuery
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.projects.media_roots import MediaRoots
from visverity.projects.project import Project
from visverity.services.runtime_jobs import BaseWorker, RuntimeJobsService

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


class _MediaPageWorker(BaseWorker):
    def __init__(
        self,
        provider: ProjectWorkspaceDatasetProvider,
        query: DatasetQuery,
        limit: int,
        offset: int,
    ) -> None:
        super().__init__()
        self._provider = provider
        self._query = query
        self._limit = limit
        self._offset = offset

    def run(self) -> None:
        self.check_interruption_points()
        page = self._provider.get_media_page(
            limit=self._limit, offset=self._offset, query=self._query
        )
        self.check_interruption_points()
        total_count = None
        dataset_count = None
        if self._offset == 0:
            total_count = self._provider.count_media(query=self._query)
            self.check_interruption_points()
            dataset_count = self._provider.count_media(query=DatasetQuery())
        self.check_interruption_points()
        self.finished.emit(
            {"page": page, "total_count": total_count, "dataset_count": dataset_count}
        )


class MediaListViewController(QListView):
    """Provides paginated media loading into the media list view."""

    deleteSelectedImage = Signal(str)
    deleteSelectedMedia = Signal(int)
    selectedImageChanged = Signal(object)  # Path | None
    unmappedMediaSelected = Signal(int)
    relinkSourceRequested = Signal(int)
    restoreDeletedMedia = Signal(int)
    loadingChanged = Signal(bool, str)
    loadFailed = Signal(str)
    editTagsRequested = Signal(int)
    mediaCountChanged = Signal(
        object, object
    )  # matching, dataset; None while refreshing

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
        self._offset = 0
        self._is_loading = False
        self._has_more = True
        self._total_media_count: int | None = 0
        self._tag_editing_enabled = False
        self._dataset_media_count: int | None = 0
        self._runtime_jobs = RuntimeJobsService()
        self._job_id: str | None = None
        self._generation = 0
        self._pending_page: (
            tuple[int, ProjectWorkspaceDatasetProvider, DatasetQuery, int] | None
        ) = None
        self._loading_message = ""
        self._refresh_after_suspend = False
        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.timeout.connect(self._resume_after_suspend)
        self._media_errors: dict[int, tuple[str, str]] = {}
        self._connect_query_signal(self._workspace_dataset_view)

        def release_view() -> None:
            view = self._workspace_dataset_view
            if shiboken6.isValid(view):
                view.set_media_page_refresh_managed(False)

        self.destroyed.connect(release_view)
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
        self._resume_timer.stop()
        self._refresh_after_suspend = False
        self._cancel_page()
        self._project = None
        self._offset = 0
        self._is_loading = False
        self._has_more = False
        self._media_errors.clear()
        self.clearSelection()
        self.setCurrentIndex(QModelIndex())
        self._model.clear()
        self._set_media_count(0, 0)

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
        view.set_media_page_refresh_managed(True)
        view.mediaPageRefreshRequested.connect(self._on_media_refresh_requested)
        view.suspendedChanged.connect(self._on_suspended_changed)

    def _disconnect_query_signal(self, view: Any) -> None:
        view.mediaPageRefreshRequested.disconnect(self._on_media_refresh_requested)
        view.suspendedChanged.disconnect(self._on_suspended_changed)
        view.set_media_page_refresh_managed(False)

    def _on_media_refresh_requested(self) -> None:
        if self._project is not None:
            self.refresh()
        elif not isinstance(
            self._workspace_dataset_view.provider, ProjectWorkspaceDatasetProvider
        ):
            self._set_media_count(
                self._workspace_dataset_view.count_media(),
                self._workspace_dataset_view.provider.count_media(query=DatasetQuery()),
            )
            self._workspace_dataset_view.refresh_media_page()

    def set_runtime_jobs(self, runtime_jobs: RuntimeJobsService) -> None:
        """Use the application job manager for project media reads."""
        if self._job_id is not None:
            raise RuntimeError("Cannot change job manager while media is loading")
        self._runtime_jobs = runtime_jobs

    def _on_suspended_changed(self, suspended: bool) -> None:
        if suspended:
            self._resume_timer.stop()
            self._refresh_after_suspend = self._project is not None
            self._cancel_page()
        elif self._refresh_after_suspend:
            self._resume_timer.start(0)

    def _resume_after_suspend(self) -> None:
        if self._refresh_after_suspend and not self._workspace_dataset_view.suspended:
            self.refresh()

    def _set_loading_message(self, message: str) -> None:
        if self._loading_message != message:
            self._loading_message = message
            self.loadingChanged.emit(bool(message), message)

    def _set_media_count(self, count: int | None, dataset_count: int | None) -> None:
        self._total_media_count = count
        self._dataset_media_count = dataset_count
        self.mediaCountChanged.emit(count, dataset_count)

    def _cancel_page(self, *, clear_loading: bool = True) -> None:
        self._generation += 1
        self._pending_page = None
        self._is_loading = False
        if self._job_id is not None:
            self._runtime_jobs.cancel_job(self._job_id)
        if clear_loading:
            self._set_loading_message("")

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
        self._cancel_page(clear_loading=False)
        self._refresh_after_suspend = False
        self._offset = 0
        self._is_loading = True
        self._has_more = True
        self._model.clear()
        self._is_loading = False
        self._set_media_count(None, None)
        if self._workspace_dataset_view.suspended:
            self._refresh_after_suspend = True
            self._set_loading_message("")
            return
        provider = self._workspace_dataset_view.provider
        if (
            isinstance(provider, ProjectWorkspaceDatasetProvider)
            and provider.project is not self._project
        ):
            self._set_loading_message("")
            return
        self.load_next_page()

    @property
    def show_deleted(self) -> bool:
        """Return whether the current query includes deleted media."""
        query = self._workspace_dataset_view.active_query
        return query.include_deleted or query.deleted_only

    def load_next_page(self) -> None:
        if self._project is None or not self._has_more or self._is_loading:
            return

        self._is_loading = True
        provider = self._workspace_dataset_view.provider
        if type(provider) is ProjectWorkspaceDatasetProvider:
            query = self._workspace_dataset_view.active_query
            message = (
                "Loading more media..."
                if self._offset
                else "Loading media..."
                if query == DatasetQuery()
                else "Filtering media..."
            )
            self._pending_page = (self._generation, provider, query, self._offset)
            self._set_loading_message(message)
            self._start_pending_page()
        else:
            generation = self._generation
            offset = self._offset
            page = self._workspace_dataset_view.get_media_page(
                limit=self._page_size, offset=offset
            )
            if offset == 0:
                self._set_media_count(
                    self._workspace_dataset_view.count_media(),
                    provider.count_media(query=DatasetQuery()),
                )
            if generation == self._generation:
                self._apply_page(page, offset)
                self._set_loading_message("")

    def _start_pending_page(self) -> None:
        if self._job_id is not None or self._pending_page is None:
            return
        generation, provider, query, offset = self._pending_page
        self._pending_page = None
        worker = _MediaPageWorker(provider, query, self._page_size, offset)

        def finished(payload: dict[str, Any]) -> None:
            if not shiboken6.isValid(self):
                return
            self._job_id = None
            if generation == self._generation:
                page = payload["page"]
                if offset == 0:
                    self._set_media_count(
                        payload["total_count"], payload["dataset_count"]
                    )
                if generation == self._generation:
                    self._apply_page(page, offset)
                if generation == self._generation:
                    self._set_loading_message("")
            self._start_pending_page()

        def failed(message: str) -> None:
            if not shiboken6.isValid(self):
                return
            self._job_id = None
            if generation == self._generation:
                self._is_loading = False
                self._has_more = False
                self._set_loading_message("")
                self.loadFailed.emit(message)
            self._start_pending_page()

        self._job_id = self._runtime_jobs.submit_worker(
            worker=worker,
            category="media_query",
            on_finished=finished,
            on_failed=failed,
        )

    def _apply_page(self, media_items: list[DatasetMediaItem], offset: int) -> None:
        if not media_items:
            self._has_more = False
            self._is_loading = False
            if offset == 0:
                generation = self._generation
                self._workspace_dataset_view.publish_media_page(media_items)
                if generation == self._generation:
                    self.setCurrentIndex(QModelIndex())
            return

        for media_item in media_items:
            item = self._create_item_from_media_item(media_item)
            self._model.appendRow(item)

        loaded_count = len(media_items)
        self._offset += loaded_count
        self._has_more = loaded_count == self._page_size
        self._is_loading = False
        if offset == 0:
            generation = self._generation
            self._workspace_dataset_view.publish_media_page(media_items)
            if generation == self._generation:
                first_index = self._model.index(0, 0)
                if first_index.isValid():
                    self.setCurrentIndex(first_index)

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

    def set_tag_editing_enabled(self, enabled: bool) -> None:
        """Enable the tag context-menu entry for editable project views."""
        self._tag_editing_enabled = enabled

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
        tags = (
            menu.addAction("Edit tags...")
            if self._tag_editing_enabled and not index.data(IS_DELETED_ROLE)
            else None
        )
        if restore is None and relink is None and tags is None:
            return
        selected = menu.exec(event.globalPos())
        if restore is not None and selected is restore:
            self.restoreDeletedMedia.emit(media_id)
        elif relink is not None and selected is relink:
            self.relinkSourceRequested.emit(media_id)
        elif tags is not None and selected is tags:
            self.editTagsRequested.emit(media_id)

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
        if self._total_media_count is not None:
            self._set_media_count(
                self._total_media_count - 1,
                self._dataset_media_count - 1
                if self._dataset_media_count is not None
                else None,
            )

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
        if self._total_media_count is not None:
            self._set_media_count(
                self._total_media_count + 1,
                self._dataset_media_count + 1
                if self._dataset_media_count is not None
                else None,
            )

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
