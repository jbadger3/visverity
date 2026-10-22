from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QCursor, QFont, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QMessageBox, QToolButton, QWidget

from visverity.oxen.discard_reconciler import DiscardReconciler, classify_repo_path
from visverity.oxen.history_graph import HistoryGraphDelegate, build_history_model
from visverity.oxen.oxen_exceptions import OxenException
from visverity.oxen.oxen_manager import OxenManager, OxenStatusSnapshot
from visverity.oxen.ui_oxen_widget import Ui_OxenController
from visverity.projects.index_archive_worker import ProjectIndexArchiveWorker
from visverity.projects.project import Project
from visverity.services.app_services import AppServices
from visverity.services.runtime_jobs import run_tracked_worker_with_progress
from visverity.state.app_state import AppState


# Letter and color follow VS Code's git decorations.
_CHANGE_BADGES = {
    "A": ("Added", "#81b88b"),
    "D": ("Deleted", "#c74e39"),
    "M": ("Modified", "#e2c08d"),
    "U": ("Untracked", "#73c991"),
}


def _group_for_path(path: str) -> tuple[str, str]:
    """Return (group name, display name) for a repo-relative path."""
    normalized = path.replace("\\", "/")
    for prefix in ("media/",):
        if normalized.startswith(prefix):
            return "Media", normalized[len(prefix):]
    for prefix in ("annotations/", "annotation/"):
        if normalized.startswith(prefix):
            name = normalized[len(prefix):]
            if name.endswith(".jsonl"):
                name = name[: -len(".jsonl")]
            return "Annotations", name
    return "Other", normalized


class OxenController(QWidget):
    """Wraps the Oxen commit/staging UI for use as a tab page in MediaDockController."""

    # True when discarding added or removed visible media, so the media list must reload.
    changesDiscarded = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = Ui_OxenController()
        self.ui.setupUi(self)
        self._services: AppServices | None = None
        self._app_state: AppState | None = None
        self._wired = False
        self._discard_buttons: list[tuple[QToolButton, QStandardItem]] = []
        tree = self.ui.statusTreeView
        tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tree.viewport().setMouseTracking(True)
        tree.viewport().installEventFilter(self)
        history = self.ui.historyTreeView
        history.setRootIsDecorated(False)
        history.setUniformRowHeights(True)
        history.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._history_delegate = HistoryGraphDelegate(history)
        # Widths survive model swaps, which reset the header's sections.
        self._history_column_widths = [260, 100, 100, 70]
        history.header().sectionResized.connect(self._on_history_section_resized)
        history.setItemDelegateForColumn(0, self._history_delegate)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Show and isinstance(watched, QToolButton):
            # The view re-shows index widgets on layout; re-apply visibility once it has finished.
            QTimer.singleShot(0, self._update_discard_visibility)
        elif watched is self.ui.statusTreeView.viewport() and event.type() in (
            QEvent.Type.MouseMove,
            QEvent.Type.Leave,
        ):
            self._update_discard_visibility()
        return super().eventFilter(watched, event)

    def _update_discard_visibility(self) -> None:
        tree = self.ui.statusTreeView
        viewport = tree.viewport()
        # Cursor position is used instead of event data because hovering a button sends Leave to the viewport.
        pos = viewport.mapFromGlobal(QCursor.pos())
        hovered = tree.indexAt(pos) if viewport.rect().contains(pos) else None
        selection = tree.selectionModel()
        for button, item in self._discard_buttons:
            index = item.index()
            is_hovered = (
                hovered is not None
                and hovered.isValid()
                and hovered.parent() == index.parent()
                and hovered.row() == index.row()
            )
            is_selected = selection is not None and selection.isRowSelected(index.row(), index.parent())
            button.setVisible(is_hovered or is_selected)

    def bind_and_wire(self, services: AppServices, app_state: AppState) -> None:
        self._services = services
        self._app_state = app_state
        if self._wired:
            return
        self.ui.commitPushButton.clicked.connect(self._on_commit_clicked)
        services.oxen_manager.oxenSnapshotChanged.connect(self._on_snapshot_changed)
        services.project_controller.activeProjectChanged.connect(self._on_active_project_changed)
        self._wired = True

    def showEvent(self, event):
        super().showEvent(event)
        # Refresh the Oxen status snapshot whenever this tab becomes visible.
        self._refresh_snapshot()

    def _refresh_snapshot(self) -> None:
        # Errors are shown in a dialog because an exception escaping a Qt override is only printed to the console.
        try:
            self._require_services().oxen_manager.refresh_oxen_snapshot()
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)

    def _on_active_project_changed(self, project: Project | None) -> None:
        if project is None:
            self.ui.statusTreeView.setModel(None)
            self.ui.historyTreeView.setModel(None)
            return
        self._refresh_snapshot()

    def _on_commit_clicked(self) -> None:
        services = self._require_services()
        app_state = self._require_app_state()
        project = app_state.project.current_project
        message = self.ui.messageLineEdit.text().strip()
        if not message or project is None:
            return

        # The CSVs under metadata/ are the versioned source of truth, so refresh them before staging.
        self.ui.commitPushButton.setEnabled(False)
        run_tracked_worker_with_progress(
            window=services.window,
            runtime_jobs=services.runtime_jobs,
            worker=ProjectIndexArchiveWorker(project),
            category="oxen_commit",
            on_finished=lambda _payload: self._commit_after_archive(project, message),
            on_failed=self._on_archive_failed,
            title="Commit",
            preparing_message="Exporting project index before commit...",
            canceling_message="Canceling commit...",
        )

    def _on_archive_failed(self, error: str) -> None:
        self.ui.commitPushButton.setEnabled(True)
        QMessageBox.warning(self, "Commit", f"Commit not performed. Project index export failed:\n{error}")

    def _commit_after_archive(self, project: Project, message: str) -> None:
        oxen_manager = self._require_services().oxen_manager
        try:
            oxen_manager.add(project.media_dir)
            oxen_manager.add(project.annotations_dir)
            oxen_manager.add(project.metadata_dir)
            oxen_manager.commit(message)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        finally:
            self.ui.commitPushButton.setEnabled(True)
        self.ui.messageLineEdit.clear()
        self._require_services().window.statusBar().showMessage(f"Committed: {message}", 5000)

    def _on_snapshot_changed(self, snapshot: OxenStatusSnapshot) -> None:
        model = QStandardItemModel(self)
        model.setHorizontalHeaderLabels(["Changes", "", ""])
        changes = (
            ("A", snapshot.added),
            ("D", snapshot.removed),
            ("M", snapshot.modified),
            ("U", snapshot.untracked),
        )
        groups: dict[str, list[tuple[str, str, str]]] = {"Media": [], "Annotations": [], "Other": []}
        for letter, paths in changes:
            for path in paths:
                group, display = _group_for_path(str(path))
                groups[group].append((display, letter, str(path)))
        discard_items: list[tuple[QStandardItem, str, str]] = []

        #bold = QFont()
        #bold.setBold(True)
        for group, rows in groups.items():
            if group == "Other" and not rows:
                continue
            group_item = QStandardItem(f"{group} ({len(rows)})")
            group_item.setEditable(False)
            count_item = QStandardItem()
            count_item.setEditable(False)
            spacer_item = QStandardItem()
            spacer_item.setEditable(False)
            for display, letter, path in sorted(rows):
                name_item = QStandardItem(display)
                name_item.setEditable(False)
                discard_item = QStandardItem()
                discard_item.setEditable(False)
                if group != "Other":
                    discard_items.append((discard_item, path, letter))
                label, color = _CHANGE_BADGES[letter]
                badge_item = QStandardItem(letter)
                badge_item.setEditable(False)
                badge_item.setToolTip(label)
                #badge_item.setFont(bold)
                badge_item.setForeground(QBrush(QColor(color)))
                badge_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                group_item.appendRow([name_item, discard_item, badge_item])
            model.appendRow([group_item, count_item, spacer_item])

        tree = self.ui.statusTreeView
        tree.setModel(model)
        self._discard_buttons = []
        tree.setAlternatingRowColors(True)
        tree.expandAll()
        header = tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        for item, path, letter in discard_items:
            button = QToolButton(tree)
            button.setText("🢱")
            button.setAutoRaise(True)
            button.setToolTip("Discard Changes")
            button.installEventFilter(self)
            button.clicked.connect(lambda _checked=False, p=path, l=letter: QTimer.singleShot(0, lambda: self._on_discard_clicked(p, l)))
            tree.setIndexWidget(item.index(), button)
            self._discard_buttons.append((button, item))
        selection = tree.selectionModel()
        if selection is not None:
            selection.selectionChanged.connect(lambda *_: self._update_discard_visibility())
        self._update_discard_visibility()
        self._refresh_history()
    def _refresh_history(self) -> None:
        manager = self._require_services().oxen_manager
        try:
            commits = manager.log()
            branches = manager.list_branches()
        except OxenException:
            # A repo with no commits yet has no history to show.
            self.ui.historyTreeView.setModel(None)
            return
        model, lane_count = build_history_model(commits, branches, self)
        self._history_delegate.set_lane_count(lane_count)
        history = self.ui.historyTreeView
        header = history.header()
        header.blockSignals(True)
        try:
            history.setModel(model)
            header.setStretchLastSection(False)
            for column in range(4):
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
                header.resizeSection(column, self._history_column_widths[column])
        finally:
            header.blockSignals(False)

    def _on_history_section_resized(self, column: int, _old: int, new: int) -> None:
        if column < len(self._history_column_widths):
            self._history_column_widths[column] = new

    def _on_discard_clicked(self, path: str, letter: str) -> None:
        services = self._require_services()
        project = self._require_app_state().project.current_project
        if project is None:
            return
        _group, display = _group_for_path(path)
        if not self._confirm_discard(project, path, letter, display):
            return
        try:
            result = services.oxen_manager.discard_changes(path, letter)
            media_set_changed = DiscardReconciler(project, services.oxen_manager).reconcile(result)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        except Exception as exc:
            QMessageBox.warning(self, "Discard Changes Failed", f"Files were changed but the project index could not be updated:\n{exc}")
            return
        # A discarded media file takes its paired annotation row with it, so the tree needs a second refresh.
        self._refresh_snapshot()
        self.changesDiscarded.emit(media_set_changed)

    def _confirm_discard(self, project: Project, path: str, letter: str, display: str) -> bool:
        kind = classify_repo_path(path)
        if letter in ("A", "U") and kind == "media":
            text = (
                f"'{display}' has never been committed.\n\n"
                "Discarding permanently deletes the media file and its entry in the project index"
            )
            if project.annotation_path_for_image(project.path / path).exists():
                text += ", and also deletes its annotation file"
            text += ". This cannot be undone.\n\nProceed anyway?"
        elif letter in ("A", "U") and kind == "annotation":
            text = (
                f"The annotations for '{display}' have never been committed.\n\n"
                "Discarding permanently deletes them and resets the item's annotation status "
                "to its last committed state. This cannot be undone.\n\nProceed anyway?"
            )
        else:
            text = f"Restore '{display}' to its last committed version? Current changes will be lost."
        answer = QMessageBox.question(
            self,
            "Discard Changes",
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def capture_view_state(self) -> dict[str, Any]:
        # TODO: capture in-progress commit message / expanded tree state for restore on segment switch-back.
        return {}

    def restore_view_state(self, state: dict[str, Any]) -> None:
        # TODO: re-apply commit message / expanded tree state captured by capture_view_state().
        pass

    def _require_services(self) -> AppServices:
        if self._services is None:
            raise RuntimeError("OxenController is not bound to services")
        return self._services

    def _require_app_state(self) -> AppState:
        if self._app_state is None:
            raise RuntimeError("OxenController is not bound to app state")
        return self._app_state
