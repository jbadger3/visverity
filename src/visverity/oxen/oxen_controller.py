from __future__ import annotations

from pathlib import PurePosixPath
import sqlite3
from typing import Any, Callable, Generator, Mapping, Sequence
from time import perf_counter

from PySide6.QtCore import QPoint, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (
    QBrush,
    QColor,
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

from visverity.oxen.graph_layout import GraphRow
from visverity.oxen.history_graph import (
    GRAPH_ROLE,
    HEAD_ROLE,
    REFS_ROLE,
    HistoryGraphDelegate,
    build_history_model,
)
from visverity.oxen.oxen_manager import (
    PROTECTED_BRANCH,
    BranchRecord,
    OxenStatusSnapshot,
)
from visverity.oxen.ui_oxen_widget import Ui_OxenController
from visverity.projects.project import Project, ProjectAccessMode
from visverity.projects.format_versions import PROJECT_FORMAT_VERSION
from visverity.projects.index_archive_worker import ProjectIndexArchiveWorker
from visverity.projects.project_index import ProjectIndex
from visverity.resources.icon_utils import load_themed_icon
from visverity.services.app_services import AppServices
from visverity.services.runtime_jobs import BaseWorker
from visverity.services.settings import settings_defaults as defaults
from visverity.state.app_state import AppState

QWIDGETSIZE_MAX = 16777215
BRANCH_NAME_ROLE = Qt.ItemDataRole.UserRole + 1
BRANCH_CURRENT_ROLE = Qt.ItemDataRole.UserRole + 2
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

    # Emitted after a branch checkout replaced the working tree.
    branchChanged = Signal()
    checkoutRequested = Signal(str, bool)
    createBranchRequested = Signal(str)
    commitRequested = Signal(str)
    refreshBusyChanged = Signal(bool)
    operationPreparationRequested = Signal(object, int, str)
    operationActiveRequested = Signal(object, int, bool)
    checkoutCompleted = Signal(object, int)
    statusMessageRequested = Signal(str, int)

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
        self._last_snapshot: OxenStatusSnapshot | None = None
        self._metadata_dirty = False
        self._metadata_status_error = False
        self._commit_in_flight = False
        self._project_operation_active = False
        self._operation_generation = 0
        self._pending_revision: (
            tuple[Project, int, str, str | None, bool, bool] | None
        ) = None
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
        self._metadata_dirty = False
        self._metadata_status_error = False
        self._pending_snapshot = None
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
        if project.write_block_reason is not None:
            QMessageBox.warning(self, "Commit", project.write_block_reason)
            return
        if self._last_snapshot is None or not (
            self._last_snapshot.staged
            or self._last_snapshot.unstaged
            or self._metadata_dirty
        ):
            QMessageBox.information(self, "Commit", "There are no changes to commit.")
            return
        self.commitRequested.emit(message)

    def _set_commit_in_flight(self, in_flight: bool) -> None:
        self._commit_in_flight = in_flight
        self._update_commit_enabled()

    def _update_commit_enabled(self, *_args) -> None:
        snapshot = self._last_snapshot
        has_changes = snapshot is not None and bool(
            snapshot.staged or snapshot.unstaged or self._metadata_dirty
        )
        has_message = bool(self.ui.messageLineEdit.text().strip())
        merging = snapshot is not None and snapshot.merge_in_progress
        project = (
            self._app_state.project.current_project
            if self._app_state is not None
            else None
        )
        self.ui.commitPushButton.setEnabled(
            has_changes
            and has_message
            and not merging
            and not self._metadata_status_error
            and not self._commit_in_flight
            and not self._project_operation_active
            and (project is None or project.write_block_reason is None)
        )
        if self._metadata_status_error:
            tip = "Refresh project metadata status before committing"
        elif not has_changes:
            tip = "No changes to commit"
        elif not has_message:
            tip = "Enter a commit message"
        else:
            tip = "Commit all changes"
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
        self._metadata_dirty = False
        self._metadata_status_error = False
        project = (
            self._app_state.project.current_project
            if self._app_state is not None
            else None
        )
        if (
            isinstance(project, Project)
            and project.access_mode is ProjectAccessMode.EDITABLE
        ):
            index = ProjectIndex(project.index_path)
            try:
                self._metadata_dirty = index.archive_needs_refresh()
            except (OSError, sqlite3.Error, ValueError) as exc:
                self._metadata_status_error = True
                self._refresh_message.setText(
                    f"Unable to read index metadata status: {exc}"
                )
                self._refresh_message.show()
            finally:
                index.close()
        self._update_commit_enabled()
        model = QStandardItemModel(self)
        self._status_model = model
        model.setHorizontalHeaderLabels(["Changes", "", ""])
        bold = QFont()
        bold.setBold(True)
        discard_item: QStandardItem | None = None

        combined = dict(snapshot.staged)
        combined.update(snapshot.unstaged)
        metadata_changed = self._metadata_dirty or any(
            _is_metadata_path(path) for path in combined
        )
        visible_changes = tuple(
            (path, letter)
            for path, letter in combined.items()
            if not _is_metadata_path(path)
        )
        if visible_changes or metadata_changed:
            changes = visible_changes
            groups: dict[str, list[tuple[str, str, str]]] = {
                "Media": [],
                "Annotations": [],
                "Other": [],
            }
            for path, letter in changes:
                group, display = _group_for_path(str(path))
                groups[group].append((display, letter, str(path)))

            section_item = QStandardItem(
                f"Changes ({len(changes) + int(metadata_changed)})"
            )
            section_item.setFont(bold)
            section_item.setEditable(False)
            section_buttons = QStandardItem()
            section_buttons.setEditable(False)
            section_spacer = QStandardItem()
            section_spacer.setEditable(False)
            discard_item = section_buttons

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
            if metadata_changed:
                metadata_item = QStandardItem("Index metadata")
                metadata_item.setEditable(False)
                section_item.appendRow(
                    [metadata_item, QStandardItem(), QStandardItem()]
                )
            model.appendRow([section_item, section_buttons, section_spacer])

        tree = self.ui.statusTreeView
        previous_model = tree.model()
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
        if discard_item is not None:
            buttons = self._make_row_buttons(
                tree, [("🢱", "Discard All Changes", self._on_discard_all_clicked)]
            )
            tree.setIndexWidget(discard_item.index(), buttons)
        self._refresh_history()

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
            button.setAutoRaise(True)
            button.setToolTip(tooltip)
            # Deferred so the tree rebuild triggered by the action does not delete the button mid-click.
            button.clicked.connect(
                lambda _checked=False, cb=callback: QTimer.singleShot(0, cb)
            )
            layout.addWidget(button)
        return container

    def _start_commit(self, message: str) -> None:
        message = message.strip()
        if (
            self._project_operation_active
            or self._pending_revision is not None
            or not message
        ):
            return
        services = self._require_services()
        if not services.oxen_manager.repository_ready:
            QMessageBox.warning(
                self,
                "Repository Unavailable",
                "Reopen the project before committing. Inspect history before retrying an interrupted commit.",
            )
            return
        project = self._require_app_state().project.current_project
        if project is None:
            return
        if project.write_block_reason is not None:
            QMessageBox.warning(self, "Commit", project.write_block_reason)
            return
        if services.runtime_jobs.active_jobs():
            QMessageBox.information(
                self,
                "Commit",
                "Wait for the current background tasks to finish before committing.",
            )
            return
        self._request_revision_preparation(project, "commit", message)

    def _request_revision_preparation(
        self,
        project: Project,
        kind: str,
        target: str | None,
        detached: bool = False,
        create_branch: bool = False,
    ) -> None:
        self._operation_generation += 1
        generation = self._operation_generation
        self._pending_revision = (
            project,
            generation,
            kind,
            target,
            detached,
            create_branch,
        )
        title = {
            "commit": "Commit",
            "discard": "Discard Changes",
            "checkout": "Switch Revision",
        }[kind]
        self.operationPreparationRequested.emit(project, generation, title)

    @Slot(object, int, bool)
    def _operation_prepared(
        self, project: Project, generation: int, ready: bool
    ) -> None:
        pending = self._pending_revision
        if pending is None or pending[0] is not project or pending[1] != generation:
            return
        self._pending_revision = None
        if not ready:
            return
        if self._require_app_state().project.current_project is not project:
            self.operationActiveRequested.emit(project, generation, False)
            return
        _, _, kind, target, detached, create_branch = pending
        if kind == "commit":
            assert target is not None
            self._set_commit_in_flight(True)
            self._submit_commit(project, generation, target)
        elif kind == "discard":
            self._submit_checkout(project, None, False, generation, discard_only=True)
        else:
            self._submit_checkout(
                project, target, detached, generation, create_branch=create_branch
            )

    def _submit_commit(self, project: Project, generation: int, message: str) -> None:
        services = self._require_services()
        state = {
            "phase": "preflight",
            "staging_started": False,
            "commit_started": False,
            "terminal": False,
        }
        try:
            operation = services.runtime_jobs.begin_operation(
                window=services.window,
                category="oxen_commit",
                title="Commit",
                on_finished=lambda payload: self._commit_finished(
                    project, generation, payload
                ),
                on_failed=lambda error: self._commit_failed(
                    project, generation, state, error
                ),
            )
        except Exception as exc:
            self._commit_failed(project, generation, state, str(exc))
            return

        def fail(error):
            if not state["terminal"]:
                state["terminal"] = True
                operation.failed.emit(error)

        def complete(refresh_error="", *, no_changes=False):
            if not state["terminal"]:
                state["terminal"] = True
                payload: dict[str, str | bool] = {
                    "message": message,
                    "refresh_error": refresh_error,
                }
                if no_changes:
                    payload["no_changes"] = True
                operation.finished.emit(payload)

        def refreshed(payload):
            services.oxen_manager.oxenSnapshotChanged.emit(payload["snapshot"])
            complete()

        def committed(payload):
            state["phase"] = "refresh"
            operation.progress.emit(0, 0, "Refreshing repository...")
            services.oxen_manager.request(
                "refresh",
                {"include_history": True},
                on_finished=refreshed,
                on_failed=complete,
            )

        def staged(payload):
            state["phase"] = "commit"
            state["commit_started"] = True
            operation.progress.emit(0, 0, "Committing staged changes...")
            services.oxen_manager.request(
                "commit",
                {"message": message},
                on_finished=committed,
                on_failed=fail,
                on_output=lambda text: operation.output.emit("stderr", text),
            )

        def stage_remaining(payload):
            snapshot = payload["snapshot"]
            changes = snapshot.unstaged
            if changes:
                services.oxen_manager.request(
                    "stage",
                    {"paths": [path for path, _letter in changes]},
                    on_finished=staged,
                    on_failed=fail,
                )
            elif snapshot.staged:
                staged({})
            else:
                services.oxen_manager.oxenSnapshotChanged.emit(snapshot)
                complete(no_changes=True)

        def metadata_staged(_payload):
            services.oxen_manager.request(
                "read_oxen_snapshot",
                {},
                on_finished=stage_remaining,
                on_failed=fail,
            )

        def stage_metadata(_payload):
            services.oxen_manager.request(
                "add",
                {"path": str(project.metadata_dir)},
                on_finished=metadata_staged,
                on_failed=fail,
                on_output=lambda text: operation.output.emit("stderr", text),
            )

        def stage_ignore(_payload):
            services.oxen_manager.request(
                "add",
                {"path": str(project.oxenignore_path)},
                on_finished=stage_metadata,
                on_failed=fail,
            )

        def exported(payload):
            state["phase"] = "staging"
            state["staging_started"] = True
            operation.progress.emit(0, 0, "Staging project metadata...")
            services.oxen_manager.request(
                "add",
                {"path": str(project.project_descriptor_path)},
                on_finished=stage_ignore,
                on_failed=fail,
                on_output=lambda text: operation.output.emit("stderr", text),
            )

        def checked(payload):
            state["phase"] = "export"
            operation.progress.emit(0, 0, "Exporting project index...")
            operation.run_local(
                ProjectIndexArchiveWorker(project), on_finished=exported, on_failed=fail
            )

        operation.progress.emit(0, 0, "Checking repository...")
        services.oxen_manager.request(
            "ensure_no_merge",
            {"action": "committing"},
            on_finished=checked,
            on_failed=fail,
        )

    def _commit_finished(
        self, project: Project, generation: int, payload: dict[str, Any]
    ) -> None:
        if generation != self._operation_generation:
            return
        if (
            self._require_app_state().project.current_project is project
            and not payload.get("no_changes")
        ):
            self.ui.messageLineEdit.clear()
        self._set_commit_in_flight(False)
        self.operationActiveRequested.emit(project, generation, False)
        if self._require_app_state().project.current_project is not project:
            return
        if payload.get("no_changes"):
            self.statusMessageRequested.emit(
                "No changes to commit; project metadata is already up to date.", 7000
            )
            return
        message = str(payload.get("message", ""))
        self.statusMessageRequested.emit(f"Committed: {message}", 7000)
        if payload.get("refresh_error"):
            QMessageBox.warning(
                self,
                "Commit Completed",
                f"The commit succeeded, but the repository view could not be refreshed. Do not repeat the commit; refresh the view instead.\n\n{payload['refresh_error']}",
            )

    def _commit_failed(
        self, project: Project, generation: int, state: dict, message: str
    ) -> None:
        if generation != self._operation_generation:
            return
        self._set_commit_in_flight(False)
        self.operationActiveRequested.emit(project, generation, False)
        if self._require_app_state().project.current_project is not project:
            return
        if state["commit_started"]:
            prefix = "The commit did not report success. Verify repository history before retrying; exported metadata and staged changes were retained."
        elif state["staging_started"]:
            prefix = "Commit not performed. Staging metadata failed; some files may already be staged."
        elif state["phase"] == "export":
            prefix = "Commit not performed. Project index export failed."
        else:
            prefix = "Commit not performed. Repository checks failed."
        QMessageBox.warning(self, "Commit Failed", f"{prefix}\n\n{message}")

    def _start_branch_creation(self, name: str) -> None:
        self._start_checkout(name, create_branch=True)

    def _start_checkout(
        self, target: str | None, detached: bool = False, *, create_branch: bool = False
    ) -> None:
        if self._project_operation_active or self._pending_revision is not None:
            return
        services = self._require_services()
        if not services.oxen_manager.repository_ready:
            QMessageBox.warning(
                self,
                "Repository Unavailable",
                "Reopen the project before switching revisions.",
            )
            return
        project = self._require_app_state().project.current_project
        if project is None:
            return
        if services.runtime_jobs.active_jobs():
            QMessageBox.information(
                self,
                "Switch Revision",
                "Wait for the current background tasks to finish before switching revisions.",
            )
            return
        self._request_revision_preparation(
            project, "checkout", target, detached, create_branch
        )

    def _submit_checkout(
        self,
        project: Project,
        target: str | None,
        detached: bool,
        generation: int,
        *,
        create_branch: bool = False,
        discard_only: bool = False,
    ) -> None:
        services = self._require_services()
        started = perf_counter()
        checkout_started: float | None = None
        state: dict[str, Any] = {
            "requires_recovery": target is None and not discard_only,
            "checkout_completed": target is None and not discard_only,
            "rebuild_permitted": True,
            "discard_confirmed": False,
            "discard_only": discard_only,
            "failure_step": "Preparing to switch revisions",
            "canceled": False,
            "terminal": False,
        }
        source_mode = project.access_mode
        try:
            operation = services.runtime_jobs.begin_operation(
                window=services.window,
                category="oxen_checkout",
                title="Discard Changes" if discard_only else "Switch Revision",
                on_finished=lambda payload: self._checkout_finished(
                    project, generation
                ),
                on_failed=lambda message: self._checkout_failed(
                    project, generation, state, message
                ),
            )
        except Exception as exc:
            self._checkout_failed(project, generation, state, str(exc))
            return

        def report(value: int, total: int, message: str) -> None:
            operation.progress.emit(value, total, message)
            operation.output.emit(
                "stdout", f"[{perf_counter() - started:.1f}s] {message}\n"
            )

        def fail(message):
            if not state["terminal"]:
                state["terminal"] = True
                operation.output.emit(
                    "stderr",
                    f"[{perf_counter() - started:.1f}s] Revision switch failed: {message}\n",
                )
                operation.failed.emit(message)

        def complete(payload):
            if not state["terminal"]:
                state["terminal"] = True
                operation.finished.emit(payload)

        def cancel(message):
            state["canceled"] = True
            fail(message)

        def rebuild(payload):
            state["failure_step"] = "Rebuilding the project index"
            is_detached = payload.get("value")
            if type(is_detached) is not bool:
                fail("Oxen returned an invalid checkout state.")
                return
            if checkout_started is not None:
                operation.output.emit(
                    "stdout",
                    f"Oxen revision file restoration completed in {perf_counter() - checkout_started:.1f}s.\n",
                )
            report(0, 0, "Rebuilding project index from metadata CSVs...")
            try:
                version = project.validate_project_descriptor()
                needs_upgrade = not is_detached and (
                    version < PROJECT_FORMAT_VERSION or project.upgrade_pending
                )
            except ValueError as exc:
                fail(str(exc))
                return
            defer_upgrade = False
            if (
                needs_upgrade
                and QMessageBox.question(
                    self,
                    "Update Project",
                    "VisVerity needs to update this project to enable editing. Older "
                    "versions of VisVerity won't be able to open it afterward. Update now?"
                    "\n\nChoose No to view it read-only.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                != QMessageBox.StandardButton.Yes
            ):
                needs_upgrade = False
                defer_upgrade = True
            read_only = is_detached or defer_upgrade

            def rehydrate(progress):
                rebuild_started = perf_counter()
                project.rehydrate_project_index(progress=report, historical=read_only)
                if not read_only:
                    if needs_upgrade:
                        project.upgrade(progress=report)
                    project.annotations_dir.mkdir(exist_ok=True)
                    project.media_dir.mkdir(exist_ok=True)
                report(
                    0,
                    0,
                    f"Project index rebuilt in {perf_counter() - rebuild_started:.1f}s. Reloading project views...",
                )
                return {"upgraded": needs_upgrade}

            def rebuilt(result):
                project.set_access_mode(
                    ProjectAccessMode.HISTORICAL_READ_ONLY
                    if is_detached
                    else ProjectAccessMode.UPGRADE_REQUIRED
                    if defer_upgrade
                    else ProjectAccessMode.EDITABLE
                )
                notice = project.recovered_class_notice
                if notice:
                    QMessageBox.warning(self, "Recovered Classes", notice)
                if result.get("upgraded"):
                    QMessageBox.information(
                        self,
                        "Project Updated",
                        "Commit the project update changes to Oxen before switching revisions.",
                    )
                complete(result)

            # Normal rehydration and upgrades require editable access, but the
            # project remains locked until the worker and view reload finish.
            if not read_only:
                project.set_access_mode(ProjectAccessMode.EDITABLE)
            operation.run_local(
                BaseWorker(cancelable=False, task=rehydrate),
                on_finished=rebuilt,
                on_failed=fail,
            )

        def inspect_checkout(_payload):
            state["failure_step"] = "Inspecting the current revision"
            state["checkout_completed"] = True
            services.oxen_manager.request(
                "is_detached", {}, on_finished=rebuild, on_failed=fail
            )

        def verify_checkout(_payload):
            state["failure_step"] = "Checking the restored revision"
            services.oxen_manager.request(
                "ensure_clean",
                {"action": "rebuilding the project index"},
                on_finished=inspect_checkout,
                on_failed=fail,
            )

        def finish_checkout(_payload):
            state["failure_step"] = "Completing the revision checkout"
            state["checkout_completed"] = True
            services.oxen_manager.request(
                "complete_checkout",
                {},
                on_finished=verify_checkout,
                on_failed=fail,
            )

        def checked(payload):
            nonlocal checkout_started
            state["requires_recovery"] = True
            state["failure_step"] = "Switching revisions"
            checkout_started = perf_counter()
            report(
                0,
                0,
                "Restoring revision files with Oxen (media, annotations and metadata)...",
            )
            action = (
                "create_branch"
                if create_branch
                else "checkout_commit"
                if detached
                else "checkout_branch"
            )
            data = {"commit_id": target} if detached else {"name": target}
            services.oxen_manager.request(
                action,
                data,
                on_finished=finish_checkout,
                on_failed=fail,
                on_output=lambda text: operation.output.emit("stderr", text),
            )

        def ensure_clean(_payload):
            state["failure_step"] = "Checking repository changes before checkout"
            services.oxen_manager.request(
                "ensure_clean",
                {"action": "switching revisions"},
                on_finished=finish_checkout if discard_only else checked,
                on_failed=fail,
            )

        def discard_changes(snapshot):
            if discard_only and not snapshot.commit_id:
                fail("There is no committed revision to restore.")
                return
            dialog = QMessageBox(
                QMessageBox.Icon.Critical,
                "Discard All Repository Changes",
                "Permanently discard all uncommitted project metadata and repository changes, "
                "including staged changes, untracked files and files outside VisVerity's "
                "media and annotations?\n\n"
                "Committed files will be restored and the project index rebuilt. "
                "This may take a while for large projects.\n\n"
                "This cannot be undone.",
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                self,
            )
            dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
            dialog.setEscapeButton(QMessageBox.StandardButton.Cancel)
            if dialog.exec() != QMessageBox.StandardButton.Discard:
                cancel("Revision switch canceled; no changes were discarded.")
                return
            state["requires_recovery"] = True
            state["discard_confirmed"] = True
            state["failure_step"] = "Discarding repository changes"

            def after_unstage(_payload):
                state["failure_step"] = "Checking repository changes after unstaging"
                services.oxen_manager.request(
                    "read_oxen_snapshot",
                    {},
                    on_finished=discard_unstaged,
                    on_failed=fail,
                )

            def discard_unstaged(payload):
                changes = payload["snapshot"].unstaged
                if changes:
                    state["failure_step"] = "Discarding unstaged repository changes"
                    services.oxen_manager.request(
                        "discard_many",
                        {"items": [list(item) for item in changes]},
                        on_finished=ensure_clean,
                        on_failed=fail,
                    )
                else:
                    ensure_clean({})

            if snapshot.staged:
                state["failure_step"] = "Unstaging repository changes"
                services.oxen_manager.request(
                    "unstage_all", {}, on_finished=after_unstage, on_failed=fail
                )
            else:
                discard_unstaged({"snapshot": snapshot})

        def resolve_changes(payload):
            snapshot = payload["snapshot"]
            if snapshot.merge_in_progress:
                fail("Abort the merge before switching revisions.")
                return
            if snapshot.is_repo_clean:
                ensure_clean({})
                return
            dialog = QMessageBox(
                QMessageBox.Icon.Warning,
                "Uncommitted Changes",
                "Resolve all project and repository changes before switching revisions.",
                parent=self,
            )
            commit = dialog.addButton(
                "Save and Commit", QMessageBox.ButtonRole.AcceptRole
            )
            discard = dialog.addButton(
                "Discard Changes", QMessageBox.ButtonRole.DestructiveRole
            )
            cancel_button = dialog.addButton(QMessageBox.StandardButton.Cancel)
            dialog.setDefaultButton(cancel_button)
            dialog.setEscapeButton(cancel_button)
            commit.setEnabled(source_mode is ProjectAccessMode.EDITABLE)
            for button in (commit, discard, cancel_button):
                button.setMinimumWidth(button.sizeHint().width())
            dialog.exec()
            if dialog.clickedButton() is discard:
                discard_changes(snapshot)
                return
            if dialog.clickedButton() is not commit:
                cancel("Revision switch canceled; changes were retained.")
                return
            message, accepted = QInputDialog.getText(
                self, "Commit Changes", "Commit message:"
            )
            if not accepted or not message.strip():
                cancel("Revision switch canceled; changes were retained.")
                return

            def stage_all_changes(payload):
                changes = payload["snapshot"].unstaged
                if changes:
                    services.oxen_manager.request(
                        "stage",
                        {"paths": [path for path, _letter in changes]},
                        on_finished=commit_changes,
                        on_failed=fail,
                    )
                else:
                    commit_changes({})

            def commit_changes(_payload):
                services.oxen_manager.request(
                    "commit",
                    {"message": message.strip()},
                    on_finished=ensure_clean,
                    on_failed=fail,
                )

            def archived_for_commit(_payload):
                services.oxen_manager.request(
                    "read_oxen_snapshot",
                    {},
                    on_finished=stage_all_changes,
                    on_failed=fail,
                )

            operation.run_local(
                ProjectIndexArchiveWorker(project),
                on_finished=archived_for_commit,
                on_failed=fail,
            )

        def archived_for_checkout(_payload):
            services.oxen_manager.request(
                "read_oxen_snapshot", {}, on_finished=resolve_changes, on_failed=fail
            )

        def initial_snapshot(payload):
            snapshot = payload["snapshot"]
            if snapshot.is_detached != (
                source_mode is ProjectAccessMode.HISTORICAL_READ_ONLY
            ):
                state["requires_recovery"] = True
                state["rebuild_permitted"] = False
                fail("The repository checkout changed outside the application.")
                return
            if source_mode is ProjectAccessMode.EDITABLE:
                report(0, 0, "Archiving index-only changes before checkout...")
                operation.run_local(
                    ProjectIndexArchiveWorker(project),
                    on_finished=archived_for_checkout,
                    on_failed=fail,
                )
                return
            if source_mode is ProjectAccessMode.UPGRADE_REQUIRED:
                index = ProjectIndex(project.index_path)
                try:
                    unexported = index.archive_needs_refresh()
                except (OSError, sqlite3.Error, ValueError) as exc:
                    fail(f"Unable to read index metadata status: {exc}")
                    return
                finally:
                    index.close()
                if unexported:
                    fail(
                        "The project index has changes that have not been exported. "
                        "Update the project and commit its changes before switching revisions."
                    )
                    return
            resolve_changes(payload)

        def initial_discard_snapshot(payload):
            snapshot = payload["snapshot"]
            if snapshot.merge_in_progress:
                fail("Abort the merge before discarding changes.")
            elif snapshot.is_detached:
                fail("Changes cannot be discarded from a historical checkout.")
            else:
                discard_changes(snapshot)

        if discard_only:
            if source_mode is not ProjectAccessMode.EDITABLE:
                fail("The project must be editable to discard changes.")
            else:
                services.oxen_manager.request(
                    "read_oxen_snapshot",
                    {},
                    on_finished=initial_discard_snapshot,
                    on_failed=fail,
                )
        elif target is None:
            services.oxen_manager.request(
                "ensure_clean",
                {"action": "rebuilding the project index"},
                on_finished=inspect_checkout,
                on_failed=fail,
            )
        elif source_mode is ProjectAccessMode.BLOCKED:
            fail("The project must be recovered before switching revisions.")
        else:
            services.oxen_manager.request(
                "read_oxen_snapshot", {}, on_finished=initial_snapshot, on_failed=fail
            )

    def _checkout_finished(self, project: Project, generation: int) -> None:
        if generation != self._operation_generation:
            return
        if self._require_app_state().project.current_project is not project:
            self.operationActiveRequested.emit(project, generation, False)
            return
        self.checkoutCompleted.emit(project, generation)
        self._request_refresh(include_history=True)

    @Slot(object, int)
    def _retry_checkout_rebuild(self, project: Project, generation: int) -> None:
        if (
            generation == self._operation_generation
            and self._require_app_state().project.current_project is project
        ):
            self._submit_checkout(project, None, False, generation)

    def _checkout_failed(
        self, project: Project, generation: int, state: dict, message: str
    ) -> None:
        if generation != self._operation_generation:
            return
        if self._require_app_state().project.current_project is not project:
            self.operationActiveRequested.emit(project, generation, False)
            return
        if not state["requires_recovery"]:
            self.operationActiveRequested.emit(project, generation, False)
            if not state.get("canceled", False):
                QMessageBox.warning(
                    self,
                    "Discard Changes Failed"
                    if state.get("discard_only")
                    else "Revision Switch Failed",
                    message,
                )
            return
        project.set_access_mode(
            ProjectAccessMode.BLOCKED,
            reason="The revision or project index needs recovery.",
        )
        if state.get("discard_confirmed", False):
            QMessageBox.critical(
                self,
                "Discard Changes Failed"
                if state.get("discard_only")
                else "Revision Switch Failed",
                f"{state['failure_step']} failed:\n{message}\n\n"
                "The project files and index may be out of sync. Use Oxen to restore "
                "a known-good commit on a named branch. The project index must be "
                "rebuilt before editing.\n\n"
                "The Rebuild Index action is not available yet. Do not reopen this "
                "project for editing until it is available.",
            )
            self.operationActiveRequested.emit(project, generation, False)
            try:
                self._require_services().project_controller.close_active_project()
            except Exception as exc:
                self.operationActiveRequested.emit(project, generation, True)
                QMessageBox.critical(
                    self,
                    "Unable to Close Project",
                    f"The project remains blocked because it could not be closed:\n{exc}",
                )
            return
        prefix = (
            "The revision switched, but its project index could not be rebuilt."
            if state["checkout_completed"]
            else "Checkout did not complete. The working tree may have changed."
        )
        if not state.get("rebuild_permitted", True):
            message += (
                "\n\nThe local index may contain unexported work. Close the project "
                "and preserve its files before attempting recovery."
            )
        self._show_checkout_recovery(
            project,
            generation,
            f"{prefix}\n\n{message}",
            allow_retry=state.get("rebuild_permitted", True),
        )

    def _show_checkout_recovery(
        self,
        project: Project,
        generation: int,
        message: str,
        *,
        allow_retry: bool = True,
    ) -> None:
        dialog = QMessageBox(
            QMessageBox.Icon.Warning, "Project Recovery Required", message, parent=self
        )
        retry = (
            dialog.addButton("Retry Rebuild", QMessageBox.ButtonRole.AcceptRole)
            if allow_retry
            else None
        )
        close = dialog.addButton(
            "Close Project", QMessageBox.ButtonRole.DestructiveRole
        )
        dialog.setEscapeButton(close)
        dialog.exec()
        if retry is not None and dialog.clickedButton() is retry:
            self._submit_checkout(project, None, False, generation)
        else:
            self.operationActiveRequested.emit(project, generation, False)
            self._require_services().project_controller.close_active_project()

    def _run_manager_action(
        self, action: str, data: dict | None = None, *, reload=False
    ) -> None:
        if not self._working_tree_mutation_available():
            return
        project_state = self._require_app_state().project
        project_state.operation_active = True

        def finish(payload):
            project_state.operation_active = False
            if reload:
                self.branchChanged.emit()
            self._refresh_snapshot()

        def fail(message):
            project_state.operation_active = False
            QMessageBox.warning(self, "Repository Operation Failed", message)
            self._refresh_snapshot()

        self._require_services().oxen_manager.request(
            action, data, on_finished=finish, on_failed=fail
        )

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

    def _working_tree_mutation_available(
        self, *, allow_historical: bool = False
    ) -> bool:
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
        project = self._require_app_state().project.current_project
        if (
            project is not None
            and project.write_block_reason is not None
            and not (
                allow_historical
                and project.access_mode
                in (
                    ProjectAccessMode.HISTORICAL_READ_ONLY,
                    ProjectAccessMode.UPGRADE_REQUIRED,
                )
            )
        ):
            QMessageBox.warning(self, "Read-only Project", project.write_block_reason)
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
        branches: tuple[str, ...] = tuple(
            index.siblingAtColumn(0).data(REFS_ROLE) or ()
        )
        snapshot = self._last_snapshot
        current_branch = (
            snapshot.branch_name
            if snapshot is not None and not snapshot.is_detached
            else None
        )
        if branches:
            label = (
                f"Switch to {branches[0]}" if len(branches) == 1 else "Choose branch..."
            )
            enabled = len(branches) > 1 or branches[0] != current_branch
            icon = ":/icons/git-branch.svg"
        else:
            label = "Checkout commit (detached HEAD)"
            enabled = not index.siblingAtColumn(0).data(HEAD_ROLE)
            icon = ":/icons/push-pin.svg"
        menu = QMenu(tree)
        action = menu.addAction(self._themed_icon(icon), label)
        action.setEnabled(enabled and not self._project_operation_active)
        if menu.exec(tree.viewport().mapToGlobal(pos)) is not action:
            return
        if not branches:
            self._on_checkout_commit_requested(row.commit_id)
            return
        name = branches[0]
        if len(branches) > 1:
            name, accepted = QInputDialog.getItem(
                self,
                "Switch Branch",
                "Several branches point to this commit. Select a branch:",
                list(branches),
                0,
                False,
            )
            if not accepted:
                return
        if name != current_branch:
            self._on_checkout_clicked(name)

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
            self._show_merge_unsupported(name)
        elif chosen is delete_action:
            self._on_delete_branch_requested(name)

    def _show_merge_unsupported(self, name: str) -> None:
        # Merges stay disabled until conflict resolution is supported; the
        # existing merge workflow in _on_merge_requested is kept for that work.
        QMessageBox.information(
            self,
            "Merge Branch",
            f"Merging '{name}' isn't supported yet. VisVerity can't resolve merge "
            "conflicts, so branch merging is temporarily unavailable.",
        )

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
        if not self._working_tree_mutation_available(allow_historical=True):
            return
        name, accepted = QInputDialog.getText(self, "New Branch", "Branch name:")
        if not accepted:
            return
        if name.strip():
            self.createBranchRequested.emit(name.strip())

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

    def _on_discard_all_clicked(self) -> None:
        if self._refresh_job_id is not None or self._project_operation_active:
            return
        services = self._require_services()
        project = self._require_app_state().project.current_project
        if project is None or self._last_snapshot is None:
            return
        if not services.oxen_manager.repository_ready:
            QMessageBox.warning(
                self,
                "Repository Unavailable",
                "Reopen the project before discarding changes.",
            )
            return
        if project.write_block_reason is not None:
            QMessageBox.warning(self, "Read-only Project", project.write_block_reason)
            return
        if services.runtime_jobs.active_jobs():
            QMessageBox.information(
                self, "Discard Changes", "Wait for background tasks to finish."
            )
            return
        self._request_revision_preparation(project, "discard", None)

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
