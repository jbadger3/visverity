"""Compact single-file tag editing and project tag management."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.projects.index_models import TagRecord
from visverity.projects.project import Project
from visverity.resources.icon_utils import load_themed_icon
from visverity.services.undo.tag_commands import (
    CreateTagCommand,
    DeleteTagCommand,
    SetMediaTagsCommand,
    TagChangeNotifier,
    TagCommand,
    TagCommandError,
    UpdateTagCommand,
)
from visverity.services.undo.undo_manager import UndoManager
from visverity.state.project_state import ProjectState
from visverity.ui.main_window.view_controllers.media_listview_controller import (
    IS_DELETED_ROLE,
    MEDIA_ID_ROLE,
    MediaListViewController,
)

_logger = logging.getLogger(__name__)
_TAG_ID_ROLE = Qt.ItemDataRole.UserRole


def _tag_item(tag: TagRecord, parent: QWidget) -> QListWidgetItem:
    color = (
        QColor(tag.color)
        if tag.color
        else parent.palette().color(QPalette.ColorRole.WindowText)
    )
    if not color.isValid():
        color = parent.palette().color(QPalette.ColorRole.WindowText)
    item = QListWidgetItem(load_themed_icon(":/icons/tag.svg", color), tag.name)
    item.setData(_TAG_ID_ROLE, tag.id)
    return item


class MediaTagsPopup(QFrame):
    """Search and immediately edit a single file's tag assignments."""

    assignmentsChanged = Signal(int, object)
    createRequested = Signal(str)
    manageRequested = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.media_id: int | None = None
        self._tags: list[TagRecord] = []
        layout = QVBoxLayout(self)
        self.title_label = QLabel(self)
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Search or create tags...")
        self.search_edit.setAccessibleName("Search or create tags")
        self.search_edit.setClearButtonEnabled(True)
        layout.addWidget(self.search_edit)
        self.tag_list = QListWidget(self)
        self.tag_list.setAccessibleName("File tags")
        self.tag_list.setMinimumHeight(140)
        self.tag_list.setMaximumHeight(240)
        layout.addWidget(self.tag_list)
        self.empty_label = QLabel("No matching tags", self)
        layout.addWidget(self.empty_label)
        self.create_button = QPushButton(self)
        self.create_button.clicked.connect(self._request_create)
        self.search_edit.returnPressed.connect(self._request_create)
        layout.addWidget(self.create_button)
        buttons = QHBoxLayout()
        self.manage_button = QPushButton("Manage tags...", self)
        self.manage_button.clicked.connect(self._manage)
        buttons.addWidget(self.manage_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.search_edit.textChanged.connect(self._filter)
        self.tag_list.itemChanged.connect(self._assignments_changed)

    def prepare(
        self,
        media_id: int,
        filename: str,
        tags: list[TagRecord],
        assigned: frozenset[int],
    ) -> None:
        """Load a snapshot of the target file's tags."""
        self.media_id = media_id
        self.title_label.setText(f"Tags for {filename}")
        self.search_edit.clear()
        self.set_tags(tags, assigned)

    def checked_ids(self) -> frozenset[int]:
        """Return checked tags, including those hidden by search."""
        return frozenset(
            item.data(_TAG_ID_ROLE)
            for row in range(self.tag_list.count())
            if (item := self.tag_list.item(row)) is not None
            and item.checkState() == Qt.CheckState.Checked
        )

    def set_tags(self, tags: list[TagRecord], assigned: frozenset[int]) -> None:
        """Refresh tag choices without writing assignments."""
        if tags == self._tags:
            self.set_checked_ids(assigned)
            self._filter()
            return
        self._tags = tags
        with QSignalBlocker(self.tag_list):
            self.tag_list.clear()
            for tag in tags:
                item = _tag_item(tag, self)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Checked
                    if tag.id in assigned
                    else Qt.CheckState.Unchecked
                )
                self.tag_list.addItem(item)
        self._filter()

    def set_checked_ids(self, assigned: frozenset[int]) -> None:
        """Sync saved assignments without emitting another edit."""
        with QSignalBlocker(self.tag_list):
            for row in range(self.tag_list.count()):
                item = self.tag_list.item(row)
                if item is not None:
                    item.setCheckState(
                        Qt.CheckState.Checked
                        if item.data(_TAG_ID_ROLE) in assigned
                        else Qt.CheckState.Unchecked
                    )

    def _filter(self) -> None:
        text = self.search_edit.text().strip()
        folded = text.casefold()
        exact = False
        visible = 0
        for row in range(self.tag_list.count()):
            item = self.tag_list.item(row)
            if item is not None:
                match = folded in item.text().casefold()
                item.setHidden(not match)
                visible += int(match)
                exact = exact or folded == item.text().casefold()
        self.empty_label.setVisible(not visible)
        self.create_button.setText(f'Create "{text}"...')
        self.create_button.setVisible(bool(text) and not exact)

    def _request_create(self) -> None:
        if self.create_button.isVisible():
            self.createRequested.emit(self.search_edit.text().strip())

    def _assignments_changed(self) -> None:
        if self.media_id is not None:
            self.assignmentsChanged.emit(self.media_id, self.checked_ids())

    def _manage(self) -> None:
        self.hide()
        self.manageRequested.emit()


class ManageTagsDialog(QDialog):
    """Edit tag definitions without adding permanent Files-tab controls."""

    saveRequested = Signal(int, str, object)
    deleteRequested = Signal(int)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Manage Tags")
        self.resize(360, 400)
        self._tags: dict[int, TagRecord] = {}
        self._color: str | None = None
        layout = QVBoxLayout(self)
        self.tag_list = QListWidget(self)
        layout.addWidget(self.tag_list)
        form = QFormLayout()
        self.name_edit = QLineEdit(self)
        form.addRow("Name", self.name_edit)
        self.color_button = QPushButton("Choose color...", self)
        self.color_button.clicked.connect(self._choose_color)
        form.addRow("Color", self.color_button)
        self.clear_color_button = QPushButton("No color", self)
        self.clear_color_button.clicked.connect(lambda: self._set_color(None))
        form.addRow("", self.clear_color_button)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self.save_button = QPushButton("Save", self)
        self.save_button.clicked.connect(self._save)
        actions.addWidget(self.save_button)
        self.delete_button = QPushButton("Delete tag...", self)
        self.delete_button.clicked.connect(self._delete)
        actions.addWidget(self.delete_button)
        layout.addLayout(actions)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.tag_list.currentItemChanged.connect(self._selection_changed)

    def set_tags(self, tags: list[TagRecord], selected_id: int | None = None) -> None:
        """Reload definitions and keep the selected tag when possible."""
        self._tags = {tag.id: tag for tag in tags}
        self.tag_list.clear()
        for tag in tags:
            item = _tag_item(tag, self)
            self.tag_list.addItem(item)
            if tag.id == selected_id:
                self.tag_list.setCurrentItem(item)
        if self.tag_list.currentRow() < 0:
            self.tag_list.setCurrentRow(0)
        self._selection_changed()

    def _selected_id(self) -> int | None:
        item = self.tag_list.currentItem()
        return item.data(_TAG_ID_ROLE) if item is not None else None

    def _selection_changed(self) -> None:
        tag_id = self._selected_id()
        tag = self._tags.get(tag_id) if tag_id is not None else None
        for widget in (
            self.name_edit,
            self.color_button,
            self.clear_color_button,
            self.save_button,
            self.delete_button,
        ):
            widget.setEnabled(tag is not None)
        self.name_edit.setText(tag.name if tag is not None else "")
        self._set_color(tag.color if tag is not None else None)

    def _set_color(self, color: str | None) -> None:
        self._color = color
        self.color_button.setText(color or "Choose color...")

    def _choose_color(self) -> None:
        chosen = QColorDialog.getColor(
            QColor(self._color) if self._color else QColor(),
            self,
            "Tag Color",
        )
        if chosen.isValid():
            self._set_color(chosen.name())

    def _save(self) -> None:
        tag_id = self._selected_id()
        if tag_id is not None:
            self.saveRequested.emit(tag_id, self.name_edit.text(), self._color)

    def _delete(self) -> None:
        tag_id = self._selected_id()
        if tag_id is not None:
            self.deleteRequested.emit(tag_id)


class MediaTagsController(QObject):
    """Coordinate single-file tag UI, persisted commands, and editability."""

    optionsChanged = Signal()
    assignmentsChanged = Signal(int)
    definitionsChanged = Signal(object)  # dict[str, str | None]

    def __init__(
        self,
        button: QToolButton,
        media_list: MediaListViewController,
        parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self.button = button
        self.media_list = media_list
        self._parent_widget = parent
        self._project: Project | None = None
        self._view: WorkspaceDatasetView | None = None
        self._project_state: ProjectState | None = None
        self._undo_manager: UndoManager | None = None
        self._media_loading = False
        self._refreshing_tags = False
        self.notifier = TagChangeNotifier(self)
        self.notifier.assignmentsChanged.connect(self._assignments_changed)
        self.notifier.definitionsChanged.connect(self._definitions_changed)
        self.popup = MediaTagsPopup(parent)
        self.popup.assignmentsChanged.connect(self._apply)
        self.popup.createRequested.connect(self._create)
        self.popup.manageRequested.connect(self._manage)
        self.button.clicked.connect(self._open_selected)
        self.media_list.editTagsRequested.connect(self.open_for_media)
        self.media_list.selectionModel().currentChanged.connect(self._selection_changed)
        self.media_list.loadingChanged.connect(self._loading_changed)
        self._dialog: ManageTagsDialog | None = None

    def set_project(self, project: Project | None) -> None:
        """Bind the project and close any popup for the old project."""
        self.popup.hide()
        if self._dialog is not None:
            self._dialog.reject()
        self._project = project
        self.refresh_editability()

    def set_workspace_view(self, view: WorkspaceDatasetView) -> None:
        """Bind the workspace provider used to determine editability."""
        if self._view is not None:
            self._view.suspendedChanged.disconnect(self.refresh_editability)
        self._view = view
        view.suspendedChanged.connect(self.refresh_editability)
        self.refresh_editability()

    def set_project_state(self, state: ProjectState) -> None:
        """Disable edits during project-wide operations."""
        if self._project_state is not None:
            self._project_state.operationActiveChanged.disconnect(
                self.refresh_editability
            )
        self._project_state = state
        state.operationActiveChanged.connect(self.refresh_editability)

    def set_undo_manager(self, manager: UndoManager) -> None:
        """Use the application's shared undo stack."""
        self._undo_manager = manager
        self.refresh_editability()

    def _can_edit(self) -> bool:
        return (
            self._project is not None
            and self._project.write_block_reason is None
            and self._undo_manager is not None
            and self._view is not None
            and not self._view.suspended
            and isinstance(self._view.provider, ProjectWorkspaceDatasetProvider)
            and self._view.provider.project is self._project
            and not (self._project_state and self._project_state.operation_active)
        )

    def refresh_editability(self) -> None:
        """Sync the button and close editors when writes become blocked."""
        current = self.media_list.currentIndex()
        enabled = (
            self._can_edit() and current.isValid() and not current.data(IS_DELETED_ROLE)
        )
        self.button.setEnabled(enabled)
        self.button.setToolTip(
            self._project.write_block_reason
            if self._project is not None and self._project.write_block_reason
            else "Edit tags for the selected file"
            if enabled
            else "Select an editable project file to tag"
        )
        self.media_list.set_tag_editing_enabled(self._can_edit())
        if not self._can_edit():
            self.popup.hide()
            if self._dialog is not None:
                self._dialog.reject()

    def _selection_changed(self) -> None:
        if not self._refreshing_tags:
            self.popup.hide()
        self.button.setText("Tags")
        self.refresh_editability()
        current = self.media_list.currentIndex()
        if self.button.isEnabled() and self._project is not None:
            try:
                index = self._project.get_index()
                try:
                    count = len(index.media_tag_ids(current.data(MEDIA_ID_ROLE)))
                finally:
                    index.close()
                self.button.setText(f"Tags ({count})")
            except (OSError, sqlite3.Error, ValueError) as exc:
                self._report(exc)

    def _loading_changed(self, loading: bool, _message: str) -> None:
        self._media_loading = loading
        if not loading:
            self._refreshing_tags = False
        self.refresh_editability()

    def _open_selected(self) -> None:
        media_id = self.media_list.currentIndex().data(MEDIA_ID_ROLE)
        if isinstance(media_id, int):
            self.open_for_media(media_id)

    def open_for_media(self, media_id: int) -> None:
        """Open an editor pinned to the requested active media ID."""
        try:
            project = self._require_project()
            index = project.get_index()
            try:
                media = index.get_media(media_id)
                if media is None:
                    raise ValueError("This file is missing or deleted.")
                tags = index.list_tag_records()
                assigned = index.media_tag_ids(media_id)
            finally:
                index.close()
            path = media.logical_path or media.rel_path
            if path is None:
                raise ValueError("This file has no indexed path.")
            self.popup.prepare(media_id, Path(path).name, tags, assigned)
            self.popup.adjustSize()
            screen = self.button.screen()
            if screen is None:
                raise ValueError("Cannot display tags without a screen.")
            bounds = screen.availableGeometry()
            size = (
                self.popup.sizeHint()
                .expandedTo(self.button.size())
                .boundedTo(bounds.size())
            )
            anchor = self.button.mapToGlobal(QPoint(0, 0))
            self.popup.setGeometry(
                max(bounds.left(), min(anchor.x(), bounds.right() - size.width() + 1)),
                max(
                    bounds.top(),
                    min(
                        anchor.y() - size.height(), bounds.bottom() - size.height() + 1
                    ),
                ),
                size.width(),
                size.height(),
            )
            self.popup.show()
            self.popup.search_edit.setFocus()
        except (OSError, sqlite3.Error, ValueError) as exc:
            self._report(exc)

    def _require_project(self) -> Project:
        if not self._can_edit() or self._project is None:
            raise ValueError("Tag editing is unavailable for this view.")
        self._project.require_editable()
        return self._project

    def _push(self, command: TagCommand) -> None:
        if self._undo_manager is None:
            raise ValueError("Tag editing requires an undo manager.")
        self._undo_manager.push_command(command)

    def _apply(self, media_id: int, after: frozenset[int]) -> None:
        try:
            project = self._require_project()
            index = project.get_index()
            try:
                before = index.media_tag_ids(media_id)
            finally:
                index.close()
            if before != after:
                self._push(
                    SetMediaTagsCommand(project, self.notifier, media_id, before, after)
                )
        except (OSError, sqlite3.Error, ValueError, TagCommandError) as exc:
            self.popup.hide()
            self._report(exc)

    def _create(self, name: str) -> None:
        try:
            project = self._require_project()
            assigned = self.popup.checked_ids()
            index = project.get_index()
            try:
                name = index.validate_tag(name, None)
            finally:
                index.close()
            command = CreateTagCommand(project, self.notifier, name)
            self._push(command)
            tag = command.tag
            assert tag is not None
            was_visible = self.popup.isVisible()
            self.popup.hide()
            try:
                chosen = QColorDialog.getColor(
                    QColor(), self._parent_widget, "Tag Color"
                )
                if self._require_project() is not project:
                    raise ValueError("The project changed while choosing a tag color.")
                if chosen.isValid():
                    self._push(
                        UpdateTagCommand(
                            project,
                            self.notifier,
                            tag,
                            TagRecord(tag.id, tag.name, chosen.name()),
                        )
                    )
            finally:
                if was_visible and project is self._project and self._can_edit():
                    self.popup.show()
                    self.popup.search_edit.setFocus()
            if self.popup.media_id is not None:
                self._apply(self.popup.media_id, assigned | {tag.id})
        except (OSError, sqlite3.Error, ValueError, TagCommandError) as exc:
            self.popup.hide()
            self._report(exc)

    def _manage(self) -> None:
        dialog = ManageTagsDialog(self._parent_widget)
        self._dialog = dialog
        dialog.saveRequested.connect(self._save_definition)
        dialog.deleteRequested.connect(self._delete_definition)
        try:
            self._reload_dialog()
            dialog.exec()
        except (OSError, sqlite3.Error, ValueError) as exc:
            self._report(exc)
        finally:
            self._dialog = None
            dialog.deleteLater()

    def _reload_dialog(self, selected_id: int | None = None) -> None:
        project = self._require_project()
        index = project.get_index()
        try:
            tags = index.list_tag_records()
        finally:
            index.close()
        if self._dialog is not None:
            self._dialog.set_tags(tags, selected_id)

    def _save_definition(self, tag_id: int, name: str, color: str | None) -> None:
        try:
            project = self._require_project()
            index = project.get_index()
            try:
                before = index.get_tag(tag_id)
                if before is None:
                    raise ValueError(f"Unknown tag: {tag_id}")
                name = index.validate_tag(name, color, tag_id)
            finally:
                index.close()
            after = TagRecord(tag_id, name, color)
            if before != after:
                self._push(UpdateTagCommand(project, self.notifier, before, after))
            self._reload_dialog(tag_id)
        except (OSError, sqlite3.Error, ValueError, TagCommandError) as exc:
            self._report(exc)

    def _delete_definition(self, tag_id: int) -> None:
        try:
            project = self._require_project()
            index = project.get_index()
            try:
                tag = index.get_tag(tag_id)
                if tag is None:
                    raise ValueError(f"Unknown tag: {tag_id}")
                media_ids = index.tag_media_ids(tag_id)
            finally:
                index.close()
            if (
                QMessageBox.question(
                    self._dialog,
                    "Delete Tag",
                    f"Delete '{tag.name}' from all {len(media_ids):,} files?\nThis can be undone.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
            self._push(DeleteTagCommand(project, self.notifier, tag, media_ids))
            self._reload_dialog()
        except (OSError, sqlite3.Error, ValueError, TagCommandError) as exc:
            self._report(exc)

    @contextmanager
    def _tag_change(self) -> Iterator[None]:
        # Keep the pinned editor through tag-driven media selection resets.
        self._refreshing_tags = True
        try:
            yield
            if self._view is not None:
                self._view.writeCompleted.emit()
        finally:
            if not self._media_loading:
                self._refreshing_tags = False

    def _assignments_changed(
        self, project: Project, media_id: int, assigned: frozenset[int]
    ) -> None:
        if project is self._project:
            with self._tag_change():
                self.assignmentsChanged.emit(media_id)
                if self.media_list.currentIndex().data(MEDIA_ID_ROLE) == media_id:
                    self.refresh_editability()
                    self.button.setText(f"Tags ({len(assigned)})")
                if self.popup.media_id == media_id:
                    self._refresh_popup(assigned)

    def _definitions_changed(
        self, project: Project, renamed: dict[str, str | None]
    ) -> None:
        if project is self._project:
            with self._tag_change():
                self.optionsChanged.emit()
                self.definitionsChanged.emit(renamed)
                self._selection_changed()
                self._refresh_popup()

    def _refresh_popup(self, assigned: frozenset[int] | None = None) -> None:
        media_id = self.popup.media_id
        if not self.popup.isVisible() or media_id is None or self._view is None:
            return
        query = self._view.active_query
        if query.media_ids is not None and media_id not in query.media_ids:
            self.popup.hide()
            return
        try:
            project = self._require_project()
            if assigned is not None and not query.tags and not query.search_text:
                self.popup.set_checked_ids(assigned)
                return
            index = project.get_index()
            try:
                if index.count_media(
                    replace(query, media_ids=(media_id,)), active_only=True
                ):
                    if assigned is None:
                        self.popup.set_tags(
                            index.list_tag_records(), index.media_tag_ids(media_id)
                        )
                    else:
                        self.popup.set_checked_ids(assigned)
                else:
                    self.popup.hide()
            finally:
                index.close()
        except (OSError, sqlite3.Error, ValueError) as exc:
            self.popup.hide()
            self._report(exc)

    def _report(self, error: Exception) -> None:
        _logger.error("Tag editing failed: %s", error, exc_info=True)
        QMessageBox.warning(self._parent_widget, "Tag Edit Failed", str(error))
