from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QCursor, QFont, QIcon, QPalette, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QHBoxLayout,
    QInputDialog,
    QMenu,
    QMessageBox,
    QToolButton,
    QWidget,
)

from visverity.oxen.discard_reconciler import DiscardReconciler, classify_repo_path
from visverity.oxen.graph_layout import GraphRow
from visverity.oxen.history_graph import GRAPH_ROLE, HEAD_ROLE, HistoryGraphDelegate, build_history_model
from visverity.oxen.oxen_exceptions import OxenException
from visverity.oxen.oxen_manager import PROTECTED_BRANCH, BranchRecord, OxenManager, OxenStatusSnapshot
from visverity.oxen.ui_oxen_widget import Ui_OxenController
from visverity.projects.index_archive_worker import ProjectIndexArchiveWorker
from visverity.projects.project import Project
from visverity.resources.icon_utils import load_themed_icon
from visverity.services.app_services import AppServices
from visverity.services.runtime_jobs import run_tracked_worker_with_progress
from visverity.state.app_state import AppState

QWIDGETSIZE_MAX = 16777215
BRANCH_NAME_ROLE = Qt.ItemDataRole.UserRole + 1
BRANCH_CURRENT_ROLE = Qt.ItemDataRole.UserRole + 2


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
    # Emitted after a branch checkout replaced the working tree.
    branchChanged = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = Ui_OxenController()
        self.ui.setupUi(self)
        self.ui.detachedBanner.setVisible(False)
        self.ui.mergeBanner.setVisible(False)
        self._return_branch: str | None = None
        self._services: AppServices | None = None
        self._app_state: AppState | None = None
        self._wired = False
        self._discard_buttons: list[tuple[QToolButton, QStandardItem]] = []
        self._last_snapshot: OxenStatusSnapshot | None = None
        self._commit_in_flight = False
        self._stale = False
        refresh_icon = self._themed_icon(":/icons/refresh.svg")
        if not refresh_icon.isNull():
            self.ui.refreshToolButton.setIcon(refresh_icon)
            self.ui.refreshToolButton.setText("")
        self.ui.messageLineEdit.textChanged.connect(self._update_commit_enabled)
        self._update_commit_enabled()
        tree = self.ui.statusTreeView
        tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tree.viewport().setMouseTracking(True)
        tree.viewport().installEventFilter(self)
        history = self.ui.historyTreeView
        history.setRootIsDecorated(False)
        history.setUniformRowHeights(True)
        history.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._history_delegate = HistoryGraphDelegate(history)
        self._checkout_buttons: list[tuple[QToolButton, QStandardItem]] = []
        branches_tree = self.ui.branchesTreeView
        self._bind_disclosure(self.ui.historyToggleToolButton, self.ui.historyContainer, history)
        self._bind_disclosure(self.ui.branchesToggleToolButton, self.ui.branchesContainer, branches_tree)
        branches_tree.setRootIsDecorated(False)
        branches_tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        branches_tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        history.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        history.customContextMenuRequested.connect(self._on_history_context_menu)
        branches_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        branches_tree.customContextMenuRequested.connect(self._on_branches_context_menu)
        # Widths survive model swaps, which reset the header's sections.
        self._history_column_widths = [260, 100, 100, 70]
        history.header().sectionResized.connect(self._on_history_section_resized)
        history.setItemDelegateForColumn(0, self._history_delegate)

    @staticmethod
    def _bind_disclosure(button: QToolButton, container: QWidget, content: QWidget) -> None:
        """Make the button show or hide content; collapsed, the container shrinks to its header row."""

        def apply(expanded: bool) -> None:
            button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
            content.setVisible(expanded)
            layout = container.layout()
            layout.activate()
            container.setMaximumHeight(QWIDGETSIZE_MAX if expanded else layout.minimumSize().height())

        button.toggled.connect(apply)
        apply(False)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Show and isinstance(watched, QToolButton):
            # The view re-shows index widgets on layout; re-apply visibility once it has finished.
            QTimer.singleShot(0, self._update_row_button_visibility)
        elif watched is self.ui.statusTreeView.viewport() and event.type() in (
            QEvent.Type.MouseMove,
            QEvent.Type.Leave,
        ):
            self._update_row_button_visibility()
        return super().eventFilter(watched, event)

    def _update_row_button_visibility(self) -> None:
        tree = self.ui.statusTreeView
        viewport = tree.viewport()
        # Cursor position is used instead of event data because hovering a button sends Leave to the viewport.
        pos = viewport.mapFromGlobal(QCursor.pos())
        hovered = tree.indexAt(pos) if viewport.rect().contains(pos) else None
        selection = tree.selectionModel()
        for buttons, item in self._discard_buttons:
            index = item.index()
            is_hovered = (
                hovered is not None
                and hovered.isValid()
                and hovered.parent() == index.parent()
                and hovered.row() == index.row()
            )
            is_selected = selection is not None and selection.isRowSelected(index.row(), index.parent())
            buttons.setVisible(is_hovered or is_selected)

    def bind_and_wire(self, services: AppServices, app_state: AppState) -> None:
        self._services = services
        self._app_state = app_state
        if self._wired:
            return
        self.ui.commitPushButton.clicked.connect(self._on_commit_clicked)
        self.ui.refreshToolButton.clicked.connect(self._refresh_snapshot)
        services.working_tree_monitor.workingTreeChanged.connect(self._on_working_tree_changed)
        self.ui.returnToBranchButton.clicked.connect(self._on_return_to_branch_clicked)
        self.ui.abortMergeButton.clicked.connect(self._on_abort_merge_clicked)
        self.ui.newBranchToolButton.clicked.connect(self._on_new_branch_clicked)
        services.oxen_manager.oxenSnapshotChanged.connect(self._on_snapshot_changed)
        services.project_controller.activeProjectChanged.connect(self._on_active_project_changed)
        self._wired = True

    def showEvent(self, event):
        super().showEvent(event)
        # Refresh the Oxen status snapshot whenever this tab becomes visible.
        self._refresh_snapshot()

    def _refresh_snapshot(self) -> None:
        self._stale = False
        # Errors are shown in a dialog because an exception escaping a Qt override is only printed to the console.
        try:
            self._require_services().oxen_manager.refresh_oxen_snapshot()
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)

    def _on_working_tree_changed(self) -> None:
        project = self._app_state.project.current_project if self._app_state is not None else None
        if project is None:
            return
        # A hidden tab refreshes in showEvent; a running commit export is about to refresh on its own.
        if self._commit_in_flight or not self.isVisible():
            self._stale = True
            return
        self._refresh_snapshot()

    def _on_active_project_changed(self, project: Project | None) -> None:
        if project is None:
            self.ui.statusTreeView.setModel(None)
            self.ui.historyTreeView.setModel(None)
            self._last_snapshot = None
            self._update_commit_enabled()
            return
        self._refresh_snapshot()

    def _on_commit_clicked(self) -> None:
        services = self._require_services()
        app_state = self._require_app_state()
        project = app_state.project.current_project
        message = self.ui.messageLineEdit.text().strip()
        if not message or project is None:
            return
        if self._last_snapshot is None or not self._last_snapshot.staged:
            QMessageBox.information(self, "Commit", "Stage at least one change before committing.")
            return
        try:
            services.oxen_manager.ensure_no_merge("committing")
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return

        # The CSVs under metadata/ are derived from the index, so they are refreshed and staged for every commit.
        self._set_commit_in_flight(True)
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
        self._set_commit_in_flight(False)
        QMessageBox.warning(self, "Commit", f"Commit not performed. Project index export failed:\n{error}")

    def _set_commit_in_flight(self, in_flight: bool) -> None:
        self._commit_in_flight = in_flight
        self._update_commit_enabled()

    def _update_commit_enabled(self, *_args) -> None:
        snapshot = self._last_snapshot
        has_staged = snapshot is not None and bool(snapshot.staged)
        has_message = bool(self.ui.messageLineEdit.text().strip())
        merging = snapshot is not None and snapshot.merge_in_progress
        self.ui.commitPushButton.setEnabled(has_staged and has_message and not merging and not self._commit_in_flight)
        if not has_staged:
            tip = "Stage changes to commit them"
        elif not has_message:
            tip = "Enter a commit message"
        else:
            tip = "Commit staged changes"
        self.ui.commitPushButton.setToolTip(tip)

    def _commit_after_archive(self, project: Project, message: str) -> None:
        oxen_manager = self._require_services().oxen_manager
        try:
            oxen_manager.add(project.metadata_dir)
            oxen_manager.commit(message)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        finally:
            self._set_commit_in_flight(False)
        self.ui.messageLineEdit.clear()
        self._require_services().window.statusBar().showMessage(f"Committed: {message}", 5000)

    def _on_snapshot_changed(self, snapshot: OxenStatusSnapshot) -> None:
        self.ui.mergeBanner.setVisible(snapshot.merge_in_progress)
        self._last_snapshot = snapshot
        self._update_commit_enabled()
        model = QStandardItemModel(self)
        model.setHorizontalHeaderLabels(["Changes", "", ""])
        bold = QFont()
        bold.setBold(True)
        # (buttons item, is staged, path or None for a section header, letter, group)
        button_specs: list[tuple[QStandardItem, bool, str | None, str, str]] = []

        for title, changes, staged in (
            ("Staged Changes", snapshot.staged, True),
            ("Changes", snapshot.unstaged, False),
        ):
            if not changes:
                continue
            groups: dict[str, list[tuple[str, str, str]]] = {"Media": [], "Annotations": [], "Other": []}
            for path, letter in changes:
                group, display = _group_for_path(str(path))
                groups[group].append((display, letter, str(path)))

            section_item = QStandardItem(f"{title} ({len(changes)})")
            section_item.setFont(bold)
            section_item.setEditable(False)
            section_buttons = QStandardItem()
            section_buttons.setEditable(False)
            section_spacer = QStandardItem()
            section_spacer.setEditable(False)
            button_specs.append((section_buttons, staged, None, "", ""))

            for group, rows in groups.items():
                if not rows:
                    continue
                group_item = QStandardItem(f"{group} ({len(rows)})")
                group_item.setEditable(False)
                group_buttons = QStandardItem()
                group_buttons.setEditable(False)
                group_spacer = QStandardItem()
                group_spacer.setEditable(False)
                for display, letter, path in sorted(rows):
                    name_item = QStandardItem(display)
                    name_item.setEditable(False)
                    buttons_item = QStandardItem()
                    buttons_item.setEditable(False)
                    button_specs.append((buttons_item, staged, path, letter, group))
                    label, color = _CHANGE_BADGES[letter]
                    badge_item = QStandardItem(letter)
                    badge_item.setEditable(False)
                    badge_item.setToolTip(label)
                    badge_item.setForeground(QBrush(QColor(color)))
                    badge_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    group_item.appendRow([name_item, buttons_item, badge_item])
                section_item.appendRow([group_item, group_buttons, group_spacer])
            model.appendRow([section_item, section_buttons, section_spacer])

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
        for item, staged, path, letter, group in button_specs:
            actions = self._button_actions(staged, path, letter, group)
            buttons = self._make_row_buttons(tree, actions)
            tree.setIndexWidget(item.index(), buttons)
            if path is not None:
                self._discard_buttons.append((buttons, item))
        selection = tree.selectionModel()
        if selection is not None:
            selection.selectionChanged.connect(lambda *_: self._update_row_button_visibility())
        self._update_row_button_visibility()
        self._refresh_history()

    def _button_actions(
        self, staged: bool, path: str | None, letter: str, group: str
    ) -> list[tuple[str, str, Callable[[], None]]]:
        """(text, tooltip, callback) for a row; a path of None is a section header."""
        if path is None:
            if staged:
                return [("\u2212", "Unstage All Changes", self._on_unstage_all_clicked)]
            return [
                ("🢱", "Discard All Changes", self._on_discard_all_clicked),
                ("+", "Stage All Changes", self._on_stage_all_clicked),
            ]
        if staged:
            return [("\u2212", "Unstage Changes", lambda: self._on_unstage_clicked(path))]
        actions: list[tuple[str, str, Callable[[], None]]] = []
        if group != "Other":
            actions.append(("🢱", "Discard Changes", lambda: self._on_discard_clicked(path, letter)))
        actions.append(("+", "Stage Changes", lambda: self._on_stage_clicked(path)))
        return actions

    def _make_row_buttons(
        self, tree: QWidget, actions: Sequence[tuple[str, str, Callable[[], None]]]
    ) -> QWidget:
        container = QWidget(tree)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for text, tooltip, callback in actions:
            button = QToolButton(container)
            button.setText(text)
            if text in ("+", "\u2212"):
                font = button.font()
                font.setPointSize(font.pointSize() + 4)
                button.setFont(font)
            button.setAutoRaise(True)
            button.setToolTip(tooltip)
            button.installEventFilter(self)
            # Deferred so the tree rebuild triggered by the action does not delete the button mid-click.
            button.clicked.connect(lambda _checked=False, cb=callback: QTimer.singleShot(0, cb))
            layout.addWidget(button)
        return container

    def _run_manager_action(self, action: Callable[[OxenManager], None]) -> None:
        try:
            action(self._require_services().oxen_manager)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)

    def _on_stage_clicked(self, path: str) -> None:
        self._run_manager_action(lambda manager: manager.stage([path]))

    def _on_unstage_clicked(self, path: str) -> None:
        self._run_manager_action(lambda manager: manager.unstage([path]))

    def _on_stage_all_clicked(self) -> None:
        self._run_manager_action(lambda manager: manager.stage_all())

    def _on_unstage_all_clicked(self) -> None:
        self._run_manager_action(lambda manager: manager.unstage_all())

    def _refresh_history(self) -> None:
        manager = self._require_services().oxen_manager
        try:
            history_view = manager.history()
            commits = history_view.commits
            branches = manager.list_branches()
        except OxenException:
            # A repo with no commits yet has no history to show.
            self.ui.historyTreeView.setModel(None)
            self.ui.branchesTreeView.setModel(None)
            self.ui.detachedBanner.setVisible(False)
            self._checkout_buttons = []
            return
        self._populate_branches(branches)
        self._update_detached_banner(history_view.is_detached, history_view.head_id, branches)
        model, lane_count = build_history_model(commits, branches, self, head_id=history_view.head_id)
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

    def _update_detached_banner(self, detached: bool, head_id: str | None, branches: Sequence[BranchRecord]) -> None:
        self.ui.detachedBanner.setVisible(detached)
        if not detached:
            self._return_branch = None
            return
        names = [branch.name for branch in branches]
        origin = self._require_services().oxen_manager.detached_origin()
        # The origin is unknown after a restart, so fall back to main.
        self._return_branch = origin if origin in names else ("main" if "main" in names else None)
        self.ui.detachedLabel.setText(f"HEAD detached at {(head_id or '')[:7]}")
        button = self.ui.returnToBranchButton
        button.setEnabled(self._return_branch is not None)
        button.setText(f"Return to {self._return_branch}" if self._return_branch else "Return to branch")

    def _on_abort_merge_clicked(self) -> None:
        answer = QMessageBox.question(
            self,
            "Abort Merge",
            "Abort the merge in progress? This discards all uncommitted changes, including untracked files.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._require_services().oxen_manager.abort_merge()
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        self.branchChanged.emit()

    def _on_return_to_branch_clicked(self) -> None:
        if self._return_branch is not None:
            self._on_checkout_clicked(self._return_branch)

    def _populate_branches(self, branches: Sequence[BranchRecord]) -> None:
        model = QStandardItemModel(self)
        model.setHorizontalHeaderLabels(["Branch", "Commit", ""])
        bold = QFont()
        bold.setBold(True)
        rows: list[tuple[QStandardItem, BranchRecord]] = []
        for branch in branches:
            name_item = QStandardItem(branch.name)
            name_item.setData(branch.name, BRANCH_NAME_ROLE)
            name_item.setData(branch.is_current, BRANCH_CURRENT_ROLE)
            name_item.setToolTip("Current branch" if branch.is_current else branch.name)
            commit_item = QStandardItem(branch.commit_id[:7])
            commit_item.setToolTip(branch.commit_id)
            button_item = QStandardItem()
            if branch.is_current:
                name_item.setFont(bold)
            for item in (name_item, commit_item, button_item):
                item.setEditable(False)
            model.appendRow([name_item, commit_item, button_item])
            rows.append((button_item, branch))

        tree = self.ui.branchesTreeView
        tree.setModel(model)
        header = tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self._checkout_buttons = []
        for button_item, branch in rows:
            if branch.is_current:
                continue
            button = QToolButton(tree)
            icon = self._themed_icon(":/icons/git-branch.svg")
            if icon.isNull():
                button.setText("Checkout")
            else:
                button.setIcon(icon)
            button.setAutoRaise(True)
            button.setToolTip(f"Checkout branch '{branch.name}'")
            button.setVisible(False)
            button.clicked.connect(
                lambda _checked=False, n=branch.name: QTimer.singleShot(0, lambda: self._on_checkout_clicked(n))
            )
            tree.setIndexWidget(button_item.index(), button)
            self._checkout_buttons.append((button, button_item))
        selection = tree.selectionModel()
        if selection is not None:
            selection.selectionChanged.connect(lambda *_: self._update_checkout_visibility())
        self._update_checkout_visibility()

    def _themed_icon(self, path: str) -> QIcon:
        return load_themed_icon(path, self.palette().color(QPalette.ColorRole.WindowText), QSize(16, 16))

    def _on_history_context_menu(self, pos: QPoint) -> None:
        tree = self.ui.historyTreeView
        index = tree.indexAt(pos)
        row = index.siblingAtColumn(0).data(GRAPH_ROLE) if index.isValid() else None
        if not isinstance(row, GraphRow):
            return
        menu = QMenu(tree)
        action = menu.addAction(self._themed_icon(":/icons/push-pin.svg"), "Checkout commit (detached HEAD)")
        action.setEnabled(not index.siblingAtColumn(0).data(HEAD_ROLE))  # Already the checked-out commit.
        if menu.exec(tree.viewport().mapToGlobal(pos)) is action:
            self._on_checkout_commit_requested(row.commit_id)

    def _on_checkout_commit_requested(self, commit_id: str) -> None:
        try:
            self._require_services().oxen_manager.checkout_commit(commit_id)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        self.branchChanged.emit()

    def _on_branches_context_menu(self, pos: QPoint) -> None:
        tree = self.ui.branchesTreeView
        index = tree.indexAt(pos).siblingAtColumn(0)
        if not index.isValid() or index.data(BRANCH_CURRENT_ROLE):
            return
        name = str(index.data(BRANCH_NAME_ROLE))
        menu = QMenu(tree)
        checkout_action = menu.addAction(self._themed_icon(":/icons/git-branch.svg"), "Checkout branch")
        action = menu.addAction(self._themed_icon(":/icons/git-merge.svg"), "Merge into current branch...")
        delete_action = menu.addAction(self._themed_icon(":/icons/trash.svg"), "Delete branch...")
        delete_action.setEnabled(name != PROTECTED_BRANCH)
        chosen = menu.exec(tree.viewport().mapToGlobal(pos))
        if chosen is checkout_action:
            self._on_checkout_clicked(name)
        elif chosen is action:
            self._on_merge_requested(name)
        elif chosen is delete_action:
            self._on_delete_branch_requested(name)

    def _on_delete_branch_requested(self, name: str) -> None:
        manager = self._require_services().oxen_manager
        try:
            merged = manager.is_branch_merged(name)
            current = next((b.name for b in manager.list_branches() if b.is_current), None)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        target = f"'{current}'" if current else "the checked-out commit"
        if not merged:
            # Oxen has no force option, so unmerged branches cannot be deleted from here.
            QMessageBox.warning(
                self,
                "Delete Branch",
                f"'{name}' has commits that are not merged into {target}, so it cannot be deleted.\n\n"
                "Merge it first, or keep the branch.",
            )
            return
        answer = QMessageBox.question(
            self,
            "Delete Branch",
            f"Delete branch '{name}'? It is fully merged into {target}, so no commits are lost.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            manager.delete_branch(name)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)

    def _on_merge_requested(self, name: str) -> None:
        manager = self._require_services().oxen_manager
        try:
            manager.ensure_clean("merging")
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        current = next((b.name for b in manager.list_branches() if b.is_current), None)
        target = f"'{current}'" if current else "the current branch"
        answer = QMessageBox.question(
            self,
            "Merge Branch",
            f"Merge '{name}' into {target}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            manager.merge_branch(name)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        self.branchChanged.emit()

    def _update_checkout_visibility(self) -> None:
        selection = self.ui.branchesTreeView.selectionModel()
        for button, item in self._checkout_buttons:
            button.setVisible(selection is not None and selection.isRowSelected(item.row()))

    def _on_new_branch_clicked(self) -> None:
        manager = self._require_services().oxen_manager
        try:
            manager.ensure_clean("creating a branch")
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        name, accepted = QInputDialog.getText(self, "New Branch", "Branch name:")
        if not accepted:
            return
        try:
            manager.create_branch(name)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)

    def _on_checkout_clicked(self, name: str) -> None:
        try:
            self._require_services().oxen_manager.checkout_branch(name)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        self.branchChanged.emit()

    def _on_history_section_resized(self, column: int, _old: int, new: int) -> None:
        if column < len(self._history_column_widths):
            self._history_column_widths[column] = new

    def view_settings(self) -> dict[str, Any]:
        """Layout state worth keeping between sessions."""
        return {
            "graph_expanded": self.ui.historyToggleToolButton.isChecked(),
            "branches_expanded": self.ui.branchesToggleToolButton.isChecked(),
            "history_column_widths": list(self._history_column_widths),
        }

    def apply_view_settings(self, settings: Mapping[str, Any]) -> None:
        self.ui.historyToggleToolButton.setChecked(bool(settings.get("graph_expanded", False)))
        self.ui.branchesToggleToolButton.setChecked(bool(settings.get("branches_expanded", False)))
        widths = self._parse_column_widths(settings.get("history_column_widths"))
        if widths is None:
            return
        self._history_column_widths[:] = widths
        header = self.ui.historyTreeView.header()
        if self.ui.historyTreeView.model() is not None:
            for column, width in enumerate(widths):
                header.resizeSection(column, width)

    def _parse_column_widths(self, value: Any) -> list[int] | None:
        """Widths from a saved 'a,b,c,d' string or list; None unless all four are positive numbers."""
        parts = value.split(",") if isinstance(value, str) else list(value or [])
        try:
            widths = [int(part) for part in parts]
        except (TypeError, ValueError):
            return None
        if len(widths) != len(self._history_column_widths) or any(width <= 0 for width in widths):
            return None
        return widths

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

    def _on_discard_all_clicked(self) -> None:
        snapshot = self._last_snapshot
        project = self._require_app_state().project.current_project
        if snapshot is None or project is None:
            return
        # Same scope as the per-file discard button: other files are left alone.
        items = [(path, letter) for path, letter in snapshot.unstaged if classify_repo_path(path) != "other"]
        skipped = len(snapshot.unstaged) - len(items)
        if not items:
            QMessageBox.information(self, "Discard All Changes", "There are no media or annotation changes to discard.")
            return
        untracked = sum(1 for _path, letter in items if letter == "U")
        text = f"Discard all {len(items)} unstaged media and annotation changes?\n\n"
        text += f"{len(items) - untracked} modified or deleted files are restored to their last committed version."
        if untracked:
            text += f" {untracked} untracked files are permanently deleted, along with the annotations of any untracked media."
        if skipped:
            text += f"\n\n{skipped} other unstaged files are not touched."
        text += "\n\nThis cannot be undone."
        answer = QMessageBox.question(
            self,
            "Discard All Changes",
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        manager = self._require_services().oxen_manager
        try:
            results = manager.discard_many(items)
            media_set_changed = DiscardReconciler(project, manager).reconcile_many(results)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        except Exception as exc:
            QMessageBox.warning(self, "Discard Changes Failed", f"Files were changed but the project index could not be updated:\n{exc}")
            return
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
