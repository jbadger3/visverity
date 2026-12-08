from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any, Callable, Generator, Mapping, Sequence
from time import perf_counter

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QIcon,
    QPalette,
    QStandardItem,
    QStandardItemModel,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from visverity.oxen.discard_reconciler import DiscardJob, classify_repo_path
from visverity.oxen.graph_layout import GraphRow
from visverity.oxen.history_graph import (
    GRAPH_ROLE,
    HEAD_ROLE,
    HistoryGraphDelegate,
    build_history_model,
)
from visverity.oxen.oxen_manager import (
    PROTECTED_BRANCH,
    BranchRecord,
    OxenStatusSnapshot,
)
from visverity.oxen.ui_oxen_widget import Ui_OxenController
from visverity.projects.project import Project
from visverity.resources.icon_utils import load_themed_icon
from visverity.services.app_services import AppServices
from visverity.services.settings import settings_defaults as defaults
from visverity.state.app_state import AppState

QWIDGETSIZE_MAX = 16777215
BRANCH_NAME_ROLE = Qt.ItemDataRole.UserRole + 1
BRANCH_CURRENT_ROLE = Qt.ItemDataRole.UserRole + 2
STATUS_ACTION_ROLE = Qt.ItemDataRole.UserRole + 3
_ORIGIN_UNSET = object()


# Letter and color follow VS Code's git decorations.
_CHANGE_BADGES = {
    "A": ("Added", "#81b88b"),
    "D": ("Deleted", "#c74e39"),
    "M": ("Modified", "#e2c08d"),
    "U": ("Untracked", "#73c991"),
}


def _is_metadata_path(path: str) -> bool:
    parts = PurePosixPath(path.replace("\\", "/")).parts
    return bool(parts) and parts[0] in {"metadata", ".visverity", ".oxenignore"}


def _group_for_path(path: str) -> tuple[str, str]:
    """Return (group name, display name) for a repo-relative path."""
    normalized = path.replace("\\", "/")
    if _is_metadata_path(path):
        return "Project Metadata", normalized
    for prefix in ("media/",):
        if normalized.startswith(prefix):
            return "Media", normalized[len(prefix) :]
    for prefix in ("annotations/", "annotation/"):
        if normalized.startswith(prefix):
            name = normalized[len(prefix) :]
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
    checkoutRequested = Signal(str, bool)
    commitRequested = Signal(str)
    refreshBusyChanged = Signal(bool)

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
        self._closing = False
        self._discard_buttons: list[tuple[QWidget, QStandardItem]] = []
        self._last_snapshot: OxenStatusSnapshot | None = None
        self._commit_in_flight = False
        self._project_operation_active = False
        self._pending_snapshot: OxenStatusSnapshot | None = None
        self._refresh_job_id: int | None = None
        self._refresh_generation = 0
        self._refresh_pending = False
        self._refresh_pending_history = False
        self._history_stale = True
        self._history_commit_id: str | None = None
        self._refresh_busy = False
        self._status_steps: Generator[None, None, None] | None = None
        self._status_model: QStandardItemModel | None = None
        self._status_render_active = False
        self._status_render_timer = QTimer(self)
        self._status_render_timer.setSingleShot(True)
        self._status_render_timer.timeout.connect(self._continue_status_render)
        self._refresh_message = QLabel(self)
        self._refresh_message.setWordWrap(True)
        self._refresh_message.hide()
        self.ui.verticalLayout.addWidget(self._refresh_message)
        self._tracking_prompt = QWidget(self)
        prompt_layout = QVBoxLayout(self._tracking_prompt)
        prompt_layout.setContentsMargins(0, 0, 0, 0)
        prompt_label = QLabel("This project is not tracked by Oxen.", self)
        prompt_label.setWordWrap(True)
        self._start_tracking_button = QPushButton("Start tracking with Oxen", self)
        prompt_layout.addWidget(prompt_label)
        prompt_layout.addWidget(self._start_tracking_button)
        self.ui.verticalLayout.insertWidget(1, self._tracking_prompt)
        self._tracking_prompt.hide()
        self._refresh_retry = QTimer(self)
        self._refresh_retry.setSingleShot(True)
        self._refresh_retry.setInterval(150)
        self._refresh_retry.timeout.connect(self._run_pending_refresh)
        self._stale = False
        refresh_icon = self._themed_icon(":/icons/refresh.svg")
        if not refresh_icon.isNull():
            self.ui.refreshToolButton.setIcon(refresh_icon)
            self.ui.refreshToolButton.setText("")
        self.ui.messageLineEdit.textChanged.connect(self._update_commit_enabled)
        self._update_commit_enabled()
        tree = self.ui.statusTreeView
        tree.setUniformRowHeights(True)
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
        self._bind_disclosure(
            self.ui.historyToggleToolButton, self.ui.historyContainer, history
        )
        self._bind_disclosure(
            self.ui.branchesToggleToolButton, self.ui.branchesContainer, branches_tree
        )
        branches_tree.setRootIsDecorated(False)
        branches_tree.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        branches_tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        history.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        history.customContextMenuRequested.connect(self._on_history_context_menu)
        branches_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        branches_tree.customContextMenuRequested.connect(self._on_branches_context_menu)
        # Widths survive model swaps, which reset the header's sections.
        self._history_column_widths: list[int] = list(
            defaults.OXEN_HISTORY_COLUMN_WIDTHS
        )
        history.header().sectionResized.connect(self._on_history_section_resized)
        history.setItemDelegateForColumn(0, self._history_delegate)

    @staticmethod
    def _bind_disclosure(
        button: QToolButton, container: QWidget, content: QWidget
    ) -> None:
        """Make the button show or hide content; collapsed, the container shrinks to its header row."""

        def apply(expanded: bool) -> None:
            button.setArrowType(
                Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
            )
            content.setVisible(expanded)
            layout = container.layout()
            assert layout is not None
            layout.activate()
            container.setMaximumHeight(
                QWIDGETSIZE_MAX if expanded else layout.minimumSize().height()
            )

        button.toggled.connect(apply)
        apply(False)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        tree = getattr(self.ui, "statusTreeView", None)
        if tree is None:
            return False
        if event.type() == QEvent.Type.Show and isinstance(watched, QToolButton):
            # The view re-shows index widgets on layout; re-apply visibility once it has finished.
            QTimer.singleShot(0, self._update_row_button_visibility)
        elif watched is tree.viewport() and event.type() in (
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
        candidates = list(selection.selectedRows()) if selection is not None else []
        if hovered is not None and hovered.isValid():
            candidates.append(hovered)
        for candidate in candidates:
            index = candidate.siblingAtColumn(1)
            spec = index.data(STATUS_ACTION_ROLE)
            if spec is not None and tree.indexWidget(index) is None:
                staged, path, letter, group = spec
                buttons = self._make_row_buttons(
                    tree, self._button_actions(staged, path, letter, group)
                )
                tree.setIndexWidget(index, buttons)
                model = tree.model()
                if isinstance(model, QStandardItemModel):
                    item = model.itemFromIndex(index)
                    if item is not None:
                        self._discard_buttons.append((buttons, item))
        for buttons, item in self._discard_buttons:
            index = item.index()
            is_hovered = (
                hovered is not None
                and hovered.isValid()
                and hovered.parent() == index.parent()
                and hovered.row() == index.row()
            )
            is_selected = selection is not None and selection.isRowSelected(
                index.row(), index.parent()
            )
            buttons.setVisible(is_hovered or is_selected)

    def bind_and_wire(self, services: AppServices, app_state: AppState) -> None:
        self._services = services
        self._app_state = app_state
        if self._wired:
            return
        self.ui.commitPushButton.clicked.connect(self._on_commit_clicked)
        self.ui.refreshToolButton.clicked.connect(
            lambda: self._request_refresh(include_history=True)
        )
        services.working_tree_monitor.workingTreeChanged.connect(
            self._on_working_tree_changed
        )
        self.ui.returnToBranchButton.clicked.connect(self._on_return_to_branch_clicked)
        self.ui.abortMergeButton.clicked.connect(self._on_abort_merge_clicked)
        self.ui.newBranchToolButton.clicked.connect(self._on_new_branch_clicked)
        services.oxen_manager.oxenSnapshotChanged.connect(self._on_snapshot_changed)
        services.project_controller.activeProjectChanged.connect(
            self._on_active_project_changed
        )
        services.project_controller.oxenTrackingChanged.connect(
            self._on_oxen_tracking_changed
        )
        self._start_tracking_button.clicked.connect(self._on_start_tracking_clicked)
        self._wired = True
        self._on_active_project_changed(app_state.project.current_project)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._refresh_snapshot)

    @property
    def refresh_busy(self) -> bool:
        return self._refresh_busy

    def _set_refresh_busy(self, busy: bool) -> None:
        if busy != self._refresh_busy:
            self._refresh_busy = busy
            self.refreshBusyChanged.emit(busy)

    def _refresh_snapshot(self) -> None:
        self._request_refresh(include_history=self._history_stale)

    @staticmethod
    def _is_tracked(project: Project) -> bool:
        return (project.path / ".oxen").is_dir()

    def _repository_ready(self, project: Project) -> bool:
        manager = self._require_services().oxen_manager
        return (
            manager.repository_ready
            and manager.active_repo_path is not None
            and manager.active_repo_path == project.path.resolve()
        )

    def _set_tracking_ui(self, project: Project | None) -> None:
        untracked = project is not None and not self._is_tracked(project)
        self._tracking_prompt.setVisible(untracked)
        self._start_tracking_button.setEnabled(
            untracked and not self._project_operation_active and not self._closing
        )
        for widget in (
            self.ui.messageLineEdit,
            self.ui.refreshToolButton,
            self.ui.commitPushButton,
            self.ui.sectionsScrollArea,
        ):
            widget.setVisible(not untracked)

    def _on_start_tracking_clicked(self) -> None:
        if self._closing or self._project_operation_active or self._app_state is None:
            return
        project = self._app_state.project.current_project
        if project is not None and not self._is_tracked(project):
            self._require_services().project_controller.start_oxen_tracking()

    def _on_oxen_tracking_changed(self, project: Project) -> None:
        if (
            not self._closing
            and self._app_state is not None
            and self._app_state.project.current_project is project
        ):
            self._on_active_project_changed(project)

    def _request_refresh(self, *, include_history: bool) -> None:
        if self._closing:
            return
        if self._services is None or self._app_state is None:
            return
        project = self._app_state.project.current_project
        if (
            project is not None
            and not self._is_tracked(project)
            and self._tracking_prompt.isHidden()
        ):
            self._on_active_project_changed(project)
            return
        if project is None or not self._is_tracked(project):
            self._refresh_pending = False
            self._refresh_pending_history = False
            self._refresh_retry.stop()
            self._set_tracking_ui(project)
            self._set_refresh_busy(False)
            return
        self._set_refresh_busy(True)
        self._refresh_pending = True
        self._refresh_pending_history |= include_history
        if self._refresh_job_id is not None or self._status_render_active:
            return
        jobs = self._services.runtime_jobs
        conflicts = [
            job
            for job in jobs.active_jobs()
            if job.category == "import" or job.category.startswith("oxen_")
        ]
        if self._project_operation_active or conflicts:
            self._refresh_retry.start()
            return
        if not self._repository_ready(project):
            self._refresh_pending = False
            self._refresh_pending_history = False
            self._set_refresh_busy(False)
            return
        include_history = self._refresh_pending_history
        self._refresh_pending = False
        self._refresh_pending_history = False
        self._refresh_generation += 1
        generation = self._refresh_generation
        self._refresh_message.hide()
        try:
            self._refresh_job_id = self._services.oxen_manager.request(
                "refresh",
                {"include_history": include_history},
                on_finished=lambda payload: self._refresh_finished(
                    project, generation, payload
                ),
                on_failed=lambda message: self._refresh_failed(
                    project, generation, message
                ),
            )
        except Exception as exc:
            self._refresh_failed(project, generation, str(exc))

    def _run_pending_refresh(self) -> None:
        if self._refresh_pending:
            self._request_refresh(include_history=self._refresh_pending_history)

    def _refresh_finished(
        self, project: Project, generation: int, payload: dict[str, Any]
    ) -> None:
        if (
            self._app_state is not None
            and self._app_state.project.current_project is project
            and generation == self._refresh_generation
            and self._is_tracked(project)
            and self._repository_ready(project)
            and not self._closing
        ):
            snapshot = payload["snapshot"]
            if "history" in payload:
                self._history_stale = False
                self._history_commit_id = snapshot.commit_id
                self._apply_history(
                    payload["history"],
                    payload["branches"],
                    payload.get("detached_origin"),
                )
            self._on_snapshot_changed(snapshot)
            self._stale = False
        self._refresh_job_id = None
        self._set_refresh_busy(self._refresh_pending or self._status_render_active)
        if self._refresh_pending:
            self._refresh_retry.start(0)

    def _refresh_failed(self, project: Project, generation: int, message: str) -> None:
        self._refresh_job_id = None
        self._set_refresh_busy(self._refresh_pending)
        if (
            self._app_state is not None
            and self._app_state.project.current_project is project
            and generation == self._refresh_generation
            and self._is_tracked(project)
            and not self._closing
        ):
            self._refresh_message.setText(
                f"Repository refresh failed: {message}. Use Refresh to retry."
            )
            self._refresh_message.show()
        if self._refresh_pending:
            self._refresh_retry.start(0)

    def _on_working_tree_changed(self) -> None:
        project = (
            self._app_state.project.current_project
            if self._app_state is not None
            else None
        )
        if project is None:
            self._refresh_retry.stop()
            self._set_refresh_busy(False)
            return
        # A hidden tab refreshes in showEvent; a running commit export is about to refresh on its own.
        if self._commit_in_flight or not self.isVisible():
            self._stale = True
            return
        self._refresh_snapshot()

    def _on_active_project_changed(self, project: Project | None) -> None:
        self._cancel_status_render()
        self._refresh_retry.stop()
        self._refresh_generation += 1
        self._history_stale = True
        self._history_commit_id = None
        self._last_snapshot = None
        self._pending_snapshot = None
        self._discard_buttons = []
        self._checkout_buttons = []
        self._return_branch = None
        self.ui.detachedBanner.hide()
        self.ui.mergeBanner.hide()
        self._refresh_message.hide()
        self.ui.messageLineEdit.clear()
        self._set_tracking_ui(project)
        self._set_refresh_busy(False)
        for tree in (
            self.ui.statusTreeView,
            self.ui.historyTreeView,
            self.ui.branchesTreeView,
        ):
            previous = tree.model()
            tree.setModel(None)
            if previous is not None and previous.parent() is self:
                previous.deleteLater()
        self._refresh_pending = False
        self._refresh_pending_history = False
        self._update_commit_enabled()
        if project is None:
            return
        self._refresh_snapshot()

    def _on_commit_clicked(self) -> None:
        if self._project_operation_active:
            return
        app_state = self._require_app_state()
        project = app_state.project.current_project
        message = self.ui.messageLineEdit.text().strip()
        if not message or project is None:
            return
        if self._last_snapshot is None or not self._last_snapshot.staged:
            QMessageBox.information(
                self, "Commit", "Stage at least one change before committing."
            )
            return
        self.commitRequested.emit(message)

    def _set_commit_in_flight(self, in_flight: bool) -> None:
        self._commit_in_flight = in_flight
        self._update_commit_enabled()

    def _update_commit_enabled(self, *_args) -> None:
        snapshot = self._last_snapshot
        has_staged = snapshot is not None and bool(snapshot.staged)
        has_message = bool(self.ui.messageLineEdit.text().strip())
        merging = snapshot is not None and snapshot.merge_in_progress
        self.ui.commitPushButton.setEnabled(
            has_staged
            and has_message
            and not merging
            and not self._commit_in_flight
            and not self._project_operation_active
        )
        if not has_staged:
            tip = "Stage changes to commit them"
        elif not has_message:
            tip = "Enter a commit message"
        else:
            tip = "Commit staged changes"
        self.ui.commitPushButton.setToolTip(tip)

    def _on_snapshot_changed(self, snapshot: OxenStatusSnapshot) -> None:
        if self._closing:
            return
        if self._app_state is not None:
            project = self._app_state.project.current_project
            if (
                project is None
                or not self._is_tracked(project)
                or not self._repository_ready(project)
            ):
                return
        if self._project_operation_active:
            self._pending_snapshot = snapshot
            return
        self._cancel_status_render()
        if len(snapshot.staged) + len(snapshot.unstaged) > 500:
            self._status_render_active = True
            self._set_refresh_busy(True)
            self._status_steps = self._status_model_steps(snapshot)
            self._status_render_timer.start(0)
        else:
            for _ in self._status_model_steps(snapshot):
                pass

    def _cancel_status_render(self) -> None:
        self._status_render_timer.stop()
        if self._status_steps is not None:
            self._status_steps.close()
            self._status_steps = None
        if self._status_model is not None:
            self._status_model.deleteLater()
            self._status_model = None
        self._status_render_active = False

    def _continue_status_render(self) -> None:
        if self._status_steps is None:
            return
        started = perf_counter()
        try:
            while perf_counter() - started < 0.006:
                next(self._status_steps)
        except StopIteration:
            self._status_steps = None
            self._status_render_active = False
            self._set_refresh_busy(
                self._refresh_pending or self._refresh_job_id is not None
            )
            if self._refresh_pending:
                self._refresh_retry.start(0)
        except Exception as exc:
            self._cancel_status_render()
            self._refresh_message.setText(
                f"Repository view update failed: {exc}. Use Refresh to retry."
            )
            self._refresh_message.show()
            self._set_refresh_busy(
                self._refresh_pending or self._refresh_job_id is not None
            )
            if self._refresh_pending:
                self._refresh_retry.start(0)
        else:
            self._status_render_timer.start(0)

    def _status_model_steps(
        self, snapshot: OxenStatusSnapshot
    ) -> Generator[None, None, None]:
        self.ui.mergeBanner.setVisible(snapshot.merge_in_progress)
        self._last_snapshot = snapshot
        self._update_commit_enabled()
        model = QStandardItemModel(self)
        self._status_model = model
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
            groups: dict[str, list[tuple[str, str, str]]] = {
                "Media": [],
                "Annotations": [],
                "Project Metadata": [],
                "Other": [],
            }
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
            has_non_metadata = any(not _is_metadata_path(path) for path, _ in changes)
            if not staged or has_non_metadata:
                group = "" if has_non_metadata else "Project Metadata"
                button_specs.append((section_buttons, staged, None, "", group))

            for group, rows in groups.items():
                if not rows:
                    continue
                group_item = QStandardItem(f"{group} ({len(rows)})")
                group_item.setEditable(False)
                group_buttons = QStandardItem()
                group_buttons.setEditable(False)
                group_spacer = QStandardItem()
                group_spacer.setEditable(False)
                for row_index, (display, letter, path) in enumerate(
                    sorted(rows), start=1
                ):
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
                    if row_index % 100 == 0:
                        yield
                section_item.appendRow([group_item, group_buttons, group_spacer])
            model.appendRow([section_item, section_buttons, section_spacer])

        tree = self.ui.statusTreeView
        previous_model = tree.model()
        self._discard_buttons = []
        tree.setModel(model)
        self._status_model = None
        if previous_model is not None and previous_model.parent() is self:
            previous_model.deleteLater()
        tree.setAlternatingRowColors(True)
        if len(snapshot.staged) + len(snapshot.unstaged) > 500:
            for section in range(model.rowCount()):
                section_index = model.index(section, 0)
                tree.setExpanded(section_index, True)
                for group in range(model.rowCount(section_index)):
                    tree.setExpanded(model.index(group, 0, section_index), True)
        else:
            tree.expandAll()
        header = tree.header()
        header.setStretchLastSection(False)
        header.setResizeContentsPrecision(100)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        for item, staged, path, letter, group in button_specs:
            if path is not None and len(snapshot.staged) + len(snapshot.unstaged) > 500:
                item.setData((staged, path, letter, group), STATUS_ACTION_ROLE)
                continue
            actions = self._button_actions(staged, path, letter, group)
            buttons = self._make_row_buttons(tree, actions)
            tree.setIndexWidget(item.index(), buttons)
            if path is not None:
                self._discard_buttons.append((buttons, item))
        selection = tree.selectionModel()
        if selection is not None:
            selection.selectionChanged.connect(
                lambda *_: self._update_row_button_visibility()
            )
        self._update_row_button_visibility()
        self._refresh_history()

    def _button_actions(
        self, staged: bool, path: str | None, letter: str, group: str
    ) -> list[tuple[str, str, Callable[[], None]]]:
        """(text, tooltip, callback) for a row; a path of None is a section header."""
        if path is None:
            if staged:
                return [("\u2212", "Unstage All Changes", self._on_unstage_all_clicked)]
            if group == "Project Metadata":
                return [("+", "Stage All Changes", self._on_stage_all_clicked)]
            return [
                ("🢱", "Discard All Changes", self._on_discard_all_clicked),
                ("+", "Stage All Changes", self._on_stage_all_clicked),
            ]
        if group == "Project Metadata" and staged:
            return []
        if staged:
            return [
                ("\u2212", "Unstage Changes", lambda: self._on_unstage_clicked(path))
            ]
        actions: list[tuple[str, str, Callable[[], None]]] = []
        if group not in ("Other", "Project Metadata"):
            actions.append(
                ("🢱", "Discard Changes", lambda: self._on_discard_clicked(path, letter))
            )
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
            button.clicked.connect(
                lambda _checked=False, cb=callback: QTimer.singleShot(0, cb)
            )
            layout.addWidget(button)
        return container

    def _run_manager_action(
        self, action: str, data: dict | None = None, *, reload=False
    ) -> None:
        if not self._working_tree_mutation_available():
            return
        window = self._require_services().window
        set_operation_active = getattr(window, "_set_project_operation_active")
        set_operation_active(True)

        def finish(payload):
            set_operation_active(False)
            if reload:
                self.branchChanged.emit()
            self._refresh_snapshot()

        def fail(message):
            set_operation_active(False)
            QMessageBox.warning(self, "Repository Operation Failed", message)
            self._refresh_snapshot()

        self._require_services().oxen_manager.request(
            action, data, on_finished=finish, on_failed=fail
        )

    def _on_stage_clicked(self, path: str) -> None:
        self._run_manager_action("stage", {"paths": [path]})

    def _on_unstage_clicked(self, path: str) -> None:
        if _is_metadata_path(path):
            return
        self._run_manager_action("unstage", {"paths": [path]})

    def _on_stage_all_clicked(self) -> None:
        snapshot = self._last_snapshot
        if snapshot is None:
            return
        paths = [path for path, _ in snapshot.unstaged]
        if paths:
            self._run_manager_action("stage", {"paths": paths})

    def _on_unstage_all_clicked(self) -> None:
        snapshot = self._last_snapshot
        if snapshot is None:
            return
        paths = [path for path, _ in snapshot.staged if not _is_metadata_path(path)]
        if paths:
            self._run_manager_action("unstage", {"paths": paths})

    def _refresh_history(self) -> None:
        if (
            self._last_snapshot is not None
            and self._history_commit_id != self._last_snapshot.commit_id
        ):
            self._history_stale = True
        if self._history_stale:
            self._request_refresh(include_history=True)

    def _apply_history(self, history_view, branches, origin) -> None:
        commits = history_view.commits
        self._populate_branches(branches)
        self._update_detached_banner(
            history_view.is_detached, history_view.head_id, branches, origin=origin
        )
        model, lane_count = build_history_model(
            commits, branches, self, head_id=history_view.head_id
        )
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

    def _update_detached_banner(
        self,
        detached: bool,
        head_id: str | None,
        branches: Sequence[BranchRecord],
        *,
        origin: Any = _ORIGIN_UNSET,
    ) -> None:
        self.ui.detachedBanner.setVisible(detached)
        if not detached:
            self._return_branch = None
            return
        names = [branch.name for branch in branches]
        if origin is _ORIGIN_UNSET:
            origin = self._require_services().oxen_manager.last_refresh.get(
                "detached_origin"
            )
        # The origin is unknown after a restart, so fall back to main.
        self._return_branch = (
            origin if origin in names else ("main" if "main" in names else None)
        )
        self.ui.detachedLabel.setText(f"HEAD detached at {(head_id or '')[:7]}")
        button = self.ui.returnToBranchButton
        button.setEnabled(self._return_branch is not None)
        button.setText(
            f"Return to {self._return_branch}"
            if self._return_branch
            else "Return to branch"
        )

    def _working_tree_mutation_available(self) -> bool:
        if self._project_operation_active or self._refresh_job_id is not None:
            return False
        manager = self._require_services().oxen_manager
        if not manager.repository_ready or manager.busy:
            return False
        runtime_jobs = getattr(self._require_services(), "runtime_jobs", None)
        if runtime_jobs is not None and runtime_jobs.active_jobs():
            QMessageBox.information(
                self,
                "Repository Busy",
                "Wait for background tasks to finish before changing the working tree.",
            )
            return False
        return True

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
        self._run_manager_action("abort_merge", reload=True)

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
                lambda _checked=False, n=branch.name: QTimer.singleShot(
                    0, lambda: self._on_checkout_clicked(n)
                )
            )
            tree.setIndexWidget(button_item.index(), button)
            self._checkout_buttons.append((button, button_item))
        selection = tree.selectionModel()
        if selection is not None:
            selection.selectionChanged.connect(
                lambda *_: self._update_checkout_visibility()
            )
        self._update_checkout_visibility()

    def _themed_icon(self, path: str) -> QIcon:
        return load_themed_icon(
            path, self.palette().color(QPalette.ColorRole.WindowText)
        )

    def _on_history_context_menu(self, pos: QPoint) -> None:
        tree = self.ui.historyTreeView
        index = tree.indexAt(pos)
        row = index.siblingAtColumn(0).data(GRAPH_ROLE) if index.isValid() else None
        if not isinstance(row, GraphRow):
            return
        menu = QMenu(tree)
        action = menu.addAction(
            self._themed_icon(":/icons/push-pin.svg"), "Checkout commit (detached HEAD)"
        )
        action.setEnabled(
            not index.siblingAtColumn(0).data(HEAD_ROLE)
        )  # Already the checked-out commit.
        if menu.exec(tree.viewport().mapToGlobal(pos)) is action:
            self._on_checkout_commit_requested(row.commit_id)

    def _on_checkout_commit_requested(self, commit_id: str) -> None:
        if not self._project_operation_active:
            self.checkoutRequested.emit(commit_id, True)

    def _on_branches_context_menu(self, pos: QPoint) -> None:
        tree = self.ui.branchesTreeView
        index = tree.indexAt(pos).siblingAtColumn(0)
        if not index.isValid() or index.data(BRANCH_CURRENT_ROLE):
            return
        name = str(index.data(BRANCH_NAME_ROLE))
        menu = QMenu(tree)
        checkout_action = menu.addAction(
            self._themed_icon(":/icons/git-branch.svg"), "Checkout branch"
        )
        action = menu.addAction(
            self._themed_icon(":/icons/git-merge.svg"), "Merge into current branch..."
        )
        delete_action = menu.addAction(
            self._themed_icon(":/icons/trash.svg"), "Delete branch..."
        )
        delete_action.setEnabled(name != PROTECTED_BRANCH)
        chosen = menu.exec(tree.viewport().mapToGlobal(pos))
        if chosen is checkout_action:
            self._on_checkout_clicked(name)
        elif chosen is action:
            self._on_merge_requested(name)
        elif chosen is delete_action:
            self._on_delete_branch_requested(name)

    def _on_delete_branch_requested(self, name: str) -> None:
        if not self._working_tree_mutation_available():
            return
        manager = self._require_services().oxen_manager
        repository_path = manager.active_repo_path

        def checked(payload):
            if manager.active_repo_path != repository_path:
                return
            if not payload["value"]:
                QMessageBox.warning(
                    self,
                    "Delete Branch",
                    f"'{name}' has unmerged commits. Merge it first, or keep the branch.",
                )
                return
            QTimer.singleShot(
                0, lambda: self._confirm_delete_branch(name, repository_path)
            )

        manager.request(
            "is_branch_merged",
            {"name": name},
            on_finished=checked,
            on_failed=self._show_repository_error,
        )

    def _show_repository_error(self, message: str) -> None:
        QMessageBox.warning(self, "Repository Operation Failed", message)

    def _confirm_delete_branch(self, name: str, repository_path) -> None:
        if self._require_services().oxen_manager.active_repo_path != repository_path:
            return
        answer = QMessageBox.question(
            self,
            "Delete Branch",
            f"Delete branch '{name}'? It is fully merged, so no commits are lost.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._run_manager_action("delete_branch", {"name": name})

    def _on_merge_requested(self, name: str) -> None:
        if self._refresh_job_id is not None:
            return
        current = (
            self._last_snapshot.branch_name if self._last_snapshot is not None else None
        )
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
        self._run_manager_action("merge_branch", {"name": name}, reload=True)

    def _update_checkout_visibility(self) -> None:
        selection = self.ui.branchesTreeView.selectionModel()
        for button, item in self._checkout_buttons:
            button.setVisible(
                selection is not None and selection.isRowSelected(item.row())
            )

    def _on_new_branch_clicked(self) -> None:
        if not self._working_tree_mutation_available():
            return
        name, accepted = QInputDialog.getText(self, "New Branch", "Branch name:")
        if not accepted:
            return
        self._run_manager_action("create_branch", {"name": name})

    def _on_checkout_clicked(self, name: str) -> None:
        if not self._project_operation_active:
            self.checkoutRequested.emit(name, False)

    def set_project_operation_active(self, active: bool) -> None:
        self._project_operation_active = active
        self._start_tracking_button.setEnabled(
            not active and not self._closing and not self._tracking_prompt.isHidden()
        )
        if active:
            self._cancel_status_render()
        self._update_commit_enabled()
        if not active and self._pending_snapshot is not None:
            snapshot = self._pending_snapshot
            self._pending_snapshot = None
            self._on_snapshot_changed(snapshot)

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
        self.ui.historyToggleToolButton.setChecked(
            bool(settings.get("graph_expanded", defaults.OXEN_GRAPH_EXPANDED))
        )
        self.ui.branchesToggleToolButton.setChecked(
            bool(settings.get("branches_expanded", defaults.OXEN_BRANCHES_EXPANDED))
        )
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
        if len(widths) != len(self._history_column_widths) or any(
            width <= 0 for width in widths
        ):
            return None
        return widths

    def _on_discard_clicked(self, path: str, letter: str) -> None:
        if self._refresh_job_id is not None or _is_metadata_path(path):
            return
        project = self._require_app_state().project.current_project
        if project is None:
            return
        _group, display = _group_for_path(path)
        if not self._confirm_discard(project, path, letter, display):
            return
        self._discard_items(project, [[path, letter]])

    def _on_discard_all_clicked(self) -> None:
        if self._refresh_job_id is not None:
            return
        snapshot = self._last_snapshot
        project = self._require_app_state().project.current_project
        if snapshot is None or project is None:
            return
        # Same scope as the per-file discard button: other files are left alone.
        changes = [
            (path, letter)
            for path, letter in snapshot.unstaged
            if not _is_metadata_path(path)
        ]
        items = [
            (path, letter)
            for path, letter in changes
            if classify_repo_path(path) != "other"
        ]
        skipped = len(changes) - len(items)
        if not items:
            QMessageBox.information(
                self,
                "Discard All Changes",
                "There are no media or annotation changes to discard.",
            )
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
        self._discard_items(project, [list(item) for item in items])

    def _discard_items(self, project, items):
        items = [item for item in items if not _is_metadata_path(item[0])]
        if not items:
            return
        if not self._working_tree_mutation_available():
            return
        services = self._require_services()
        set_operation_active = getattr(services.window, "_set_project_operation_active")
        set_operation_active(True)

        def finished(payload):
            set_operation_active(False)
            self.changesDiscarded.emit(payload["media_set_changed"])
            self._refresh_snapshot()

        def failed(message):
            set_operation_active(False)
            QMessageBox.warning(self, "Discard Changes Failed", message)
            self._refresh_snapshot()

        services.runtime_jobs.submit_worker(
            worker=DiscardJob(services.oxen_manager, project, items),
            category="oxen_discard",
            on_finished=finished,
            on_failed=failed,
        )

    def _confirm_discard(
        self, project: Project, path: str, letter: str, display: str
    ) -> bool:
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

    def prepare_shutdown(self) -> None:
        self._closing = True
        self._refresh_pending = False
        self._set_refresh_busy(False)
        self._start_tracking_button.setEnabled(False)
        self._refresh_retry.stop()
        self._cancel_status_render()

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
