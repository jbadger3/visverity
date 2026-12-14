from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Any, Callable

from PySide6.QtWidgets import QDialog, QFileDialog, QMenu, QMessageBox
from PySide6.QtCore import QObject, Signal

from visverity.dataset.empty_workspace_dataset_provider import (
    EmptyWorkspaceDatasetProvider,
)
from visverity.dataset.empty_workspace_dataset_writer import EmptyWorkspaceDatasetWriter
from visverity.oxen.oxen_exceptions import OxenNoUserConfiguredError
from visverity.oxen.oxen_manager import OxenManager
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.project_workspace_dataset_writer import (
    ProjectWorkspaceDatasetWriter,
)
from visverity.services.app_services import AppServices
from visverity.projects.project import Project, ProjectAccessMode
from visverity.projects.format_versions import PROJECT_FORMAT_VERSION
from visverity.projects.index_archive_worker import (
    ProjectIndexArchiveWorker,
    ProjectOpenWorker,
)
from visverity.projects.recent_projects_controller import RecentProjectsController
from visverity.ui.dialogs import NewProjectDialog, OxenUserConfigInputDialog
from visverity.services.runtime_jobs import (
    SignalWorker,
    run_tracked_worker_with_progress,
)


class _CheckoutPreflightJob(SignalWorker):
    """Inspect a checkout without replacing the active repository."""

    def __init__(self, manager: OxenManager, path: Path) -> None:
        super().__init__(cancelable=False)
        self._manager = manager
        self._path = path.resolve()
        self._probe: OxenManager | None = None
        self._result: dict[str, Any] | None = None
        self._error: str | None = None

    def run(self) -> None:
        if self._manager.active_repo_path == self._path:
            if not self._manager.repository_ready:
                self.failed.emit("The active Oxen repository is unavailable.")
                return
            self._manager.is_detached(on_finished=self._checked, on_failed=self._failed)
            return
        self._probe = OxenManager()
        self._probe.open(
            self._path, on_finished=self._probe_opened, on_failed=self._failed
        )

    def _probe_opened(self, _payload: dict[str, Any]) -> None:
        assert self._probe is not None
        self._probe.is_detached(on_finished=self._checked, on_failed=self._failed)

    def _checked(self, payload: dict[str, Any]) -> None:
        if type(payload.get("value")) is not bool:
            self._failed("Oxen returned an invalid checkout state.")
            return
        self._result = payload
        self._retire_probe()

    def _failed(self, message: str) -> None:
        self._error = message or "Oxen did not report a checkout state."
        self._retire_probe()

    def _retire_probe(self) -> None:
        probe = self._probe
        if probe is not None and probe.worker_running:
            probe.workerStopped.connect(self._complete)
            probe.stop_worker()
        else:
            self._complete()

    def _complete(self) -> None:
        probe, self._probe = self._probe, None
        if probe is not None:
            probe.deleteLater()
        if self._error is not None:
            self.failed.emit(self._error)
        else:
            assert self._result is not None
            self.finished.emit(self._result)


class ProjectController(QObject):
    activeProjectChanged = Signal(object)  # Project | None
    oxenTrackingChanged = Signal(object)  # Project
    """Coordinates project lifecycle actions for the main window."""

    def __init__(self, services: AppServices) -> None:
        super().__init__()
        self._services = services
        self._lifecycle_active = False

    @property
    def services(self) -> AppServices:
        return self._services

    def set_active_project(self, project: Project) -> None:
        self._ensure_project_idle()
        self._begin_lifecycle()
        self._export_then_release(
            lambda: self._open_selected_project(project),
            on_cancel=self._end_lifecycle,
        )

    def _export_then_release(
        self, continuation: Callable[[], None], *, on_cancel: Callable[[], None]
    ) -> None:
        self.export_metadata_before_release(
            self._services.app_state.project.current_project,
            on_done=lambda: self._release_previous_repository(continuation),
            on_cancel=on_cancel,
        )

    def export_metadata_before_release(
        self,
        project: Project | None,
        *,
        on_done: Callable[[], None],
        on_cancel: Callable[[], None],
    ) -> None:
        """Export index metadata for an editable project before it is released.

        Skips read-only, blocked, and already-exported projects. On failure the
        user may retry, cancel, or explicitly continue with a stale export. No
        Oxen commit is created.

        Args:
            project: The project about to be closed or replaced, if any.
            on_done: Called when the project may be released.
            on_cancel: Called when the user cancels closing.
        """
        if (
            project is None
            or getattr(project, "access_mode", None) is not ProjectAccessMode.EDITABLE
            or not self._archive_needs_refresh(project)
        ):
            on_done()
            return

        def failed(message: str) -> None:
            box = QMessageBox(self._services.window)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Project Metadata Export Failed")
            box.setText(
                f"The project metadata could not be exported:\n{message}\n\n"
                "The project database remains usable, but the exported metadata "
                "is out of date."
            )
            retry = box.addButton("Retry", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            skip = box.addButton(
                "Close Without Updating Export", QMessageBox.ButtonRole.DestructiveRole
            )
            box.exec()
            clicked = box.clickedButton()
            if clicked is retry:
                run()
            elif clicked is skip:
                on_done()
            else:
                on_cancel()

        def run() -> None:
            run_tracked_worker_with_progress(
                window=self._services.window,
                runtime_jobs=self._services.runtime_jobs,
                worker=ProjectIndexArchiveWorker(project),
                category="project_index_archive",
                on_finished=lambda _payload: on_done(),
                on_failed=failed,
                title="Closing Project",
                preparing_message="Exporting project metadata...",
                canceling_message="Canceling project metadata export...",
            )

        run()

    @staticmethod
    def _archive_needs_refresh(project: Project) -> bool:
        try:
            index = project.get_index()
            try:
                return index.archive_needs_refresh()
            finally:
                index.close()
        except Exception:
            return True

    def _release_previous_repository(self, continuation: Callable[[], None]) -> None:
        manager = self._services.oxen_manager
        if manager.repository_ready:
            manager.close(
                on_finished=lambda payload: continuation(),
                on_failed=self._lifecycle_failed,
            )
        else:
            continuation()

    def _open_selected_project(self, project: Project) -> None:
        if not (project.path / ".oxen").is_dir():
            self._activate_project(project)
            return
        self._services.oxen_manager.open(
            project.path,
            on_finished=lambda payload: self._activate_project(project),
            on_failed=self._lifecycle_failed,
        )

    def _activate_project(self, project: Project) -> None:
        services = self._services
        window = services.window
        app_state = services.app_state
        self._end_lifecycle()
        app_state.workspace_dataset_view.set_provider(
            ProjectWorkspaceDatasetProvider(
                project=project,
            )
        )
        app_state.workspace_dataset_view.set_writer(
            ProjectWorkspaceDatasetWriter(
                project=project,
            )
        )
        app_state.project.current_project = project
        app_state.selection.selected_image_path = None
        app_state.project.selected_annotation_path = None
        app_state.project.selected_image_info = None
        app_state.project.selected_image_annotations = []
        app_state.selection.selected_annotation_keys = []
        app_state.project.annotation_visibility = {}
        services.annotation_sync.clear_annotation_render_cache()
        app_state.project.is_dirty = False

        index = project.get_index()
        counts = index.counts_by_status()
        total = index.total_media()
        index.close()

        window.setWindowTitle(f"{project.name} - {app_state.display_name}")
        window.statusBar().showMessage(
            (
                f"Opened project: {project.path} "
                f"| Media: {total}, Unstarted: {counts['unstarted']}, Done: {counts['done']}"
            ),
            7000,
        )
        self.activeProjectChanged.emit(project)
        services.recent_projects.add_project(project.path)

    def populate_open_recent_menu(self, menu: QMenu) -> None:
        recent_projects = self._services.recent_projects
        menu.clear()
        projects = recent_projects.get_recent_projects()

        if not projects:
            no_recent = menu.addAction("No recent projects")
            no_recent.setEnabled(False)
            return

        for project_path in projects:
            action = menu.addAction(project_path.name)
            action.setToolTip(str(project_path))

            def _on_recent_project_triggered(
                _checked: bool = False,
                *,
                path: Path = project_path,
            ) -> None:
                self.open_project_path(path)

            action.triggered.connect(_on_recent_project_triggered)

        menu.addSeparator()
        clear_action = menu.addAction("Clear Recent Projects")
        clear_action.triggered.connect(lambda: self.clear_recent_and_repopulate(menu))

    def clear_recent_and_repopulate(self, menu: QMenu) -> None:
        recent_projects: RecentProjectsController = self._services.recent_projects
        recent_projects.clear()
        menu.clear()
        no_recent = menu.addAction("No recent projects")
        no_recent.setEnabled(False)

    def open_project_path(self, project_path: Path) -> None:
        self._ensure_project_idle()
        services = self._services
        window = services.window
        _recent_projects = services.recent_projects

        project_path = Path(project_path)
        candidate = Project(path=project_path)
        try:
            descriptor_version = candidate.validate_project_folder()
        except ValueError as exc:
            QMessageBox.warning(
                window,
                "Open Project",
                f"Unable to open project:\n{exc}",
            )
            return
        oxen_path = candidate.path / ".oxen"
        if oxen_path.exists() or oxen_path.is_symlink():
            self._begin_lifecycle()

            def checked(payload: dict[str, Any]) -> None:
                self._end_lifecycle()
                # The descriptor can change while the preflight runs.
                try:
                    version = candidate.validate_project_descriptor()
                except ValueError as exc:
                    QMessageBox.warning(
                        window, "Open Project", f"Unable to open project:\n{exc}"
                    )
                    return
                self._prepare_project_open(
                    candidate, version, historical=payload["value"]
                )

            def failed(message: str) -> None:
                self._end_lifecycle()
                QMessageBox.warning(
                    window,
                    "Open Project",
                    f"Unable to verify the Oxen checkout state:\n{message}",
                )

            try:
                services.runtime_jobs.submit_worker(
                    worker=_CheckoutPreflightJob(services.oxen_manager, candidate.path),
                    category="project_checkout_preflight",
                    on_finished=checked,
                    on_failed=failed,
                )
            except Exception:
                self._end_lifecycle()
                raise
            return
        self._prepare_project_open(candidate, descriptor_version)

    def _prepare_project_open(
        self,
        candidate: Project,
        descriptor_version: int,
        *,
        historical: bool = False,
        decline_opens_read_only: bool = True,
    ) -> None:
        services = self._services
        window = services.window
        project_path = candidate.path
        needs_upgrade = not historical and (
            descriptor_version < PROJECT_FORMAT_VERSION or candidate.upgrade_pending
        )
        defer_upgrade = False
        if needs_upgrade and not self._confirm_project_upgrade(decline_opens_read_only):
            if not decline_opens_read_only:
                return
            needs_upgrade = False
            defer_upgrade = True
        needs_recovery = (
            not historical and not defer_upgrade and not candidate.project_index_valid()
        )
        if (
            needs_recovery
            and QMessageBox.question(
                window,
                "Restore Project Index",
                "Restore the missing or corrupt index from a temporary update copy "
                "or metadata CSVs and current annotation JSONL? Newer unarchived index-only changes may be "
                "unrecoverable. Files will be validated before replacing the index.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return

        def failed(message: str) -> None:
            self._end_lifecycle()
            if message != "Job canceled by user.":
                QMessageBox.critical(
                    window, "Open Project", f"Unable to open project:\n{message}"
                )

        def activate(project: Project) -> None:
            self._end_lifecycle()
            if (
                project.access_mode is ProjectAccessMode.EDITABLE
                and (project.path / ".oxen").is_dir()
                and not self.require_oxen_user_configured(project)
            ):
                return
            self.set_active_project(project)
            if project.was_upgraded and (project.path / ".oxen").is_dir():
                QMessageBox.information(
                    window,
                    "Project Updated",
                    "Commit the project update changes to Oxen before switching revisions.",
                )

        if (
            not historical
            and not needs_recovery
            and not needs_upgrade
            and not defer_upgrade
        ):
            try:
                project = Project.open(project_path)
            except (OSError, ValueError, sqlite3.Error) as exc:
                failed(str(exc))
                return
            activate(project)
            return

        self._begin_lifecycle()
        try:
            run_tracked_worker_with_progress(
                window=window,
                runtime_jobs=services.runtime_jobs,
                worker=ProjectOpenWorker(
                    str(project_path),
                    allow_upgrade=needs_upgrade,
                    allow_recovery=needs_recovery,
                    historical=historical,
                    defer_upgrade=defer_upgrade,
                ),
                category="project_open",
                on_finished=lambda payload: activate(payload["project"]),
                on_failed=failed,
                title="Loading project ..",
                preparing_message=(
                    "Building read-only historical index; tracked files stay unchanged..."
                    if historical
                    else "Opening project read-only; tracked files stay unchanged..."
                    if defer_upgrade
                    else "Preparing project index..."
                ),
                canceling_message="Canceling project loading...",
            )
        except Exception:
            self._end_lifecycle()
            raise

    def _confirm_project_upgrade(self, decline_opens_read_only: bool) -> bool:
        message = (
            "VisVerity needs to update this project to enable editing. Older versions "
            "of VisVerity won't be able to open it afterward. Update now?"
        )
        if decline_opens_read_only:
            message += "\n\nChoose No to open the project read-only."
        return (
            QMessageBox.question(
                self._services.window,
                "Update Project",
                message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def upgrade_active_project(self) -> None:
        """Ask to update the active read-only project and reopen it editable."""
        project = self._services.app_state.project.current_project
        if (
            project is None
            or project.access_mode is not ProjectAccessMode.UPGRADE_REQUIRED
        ):
            return
        self._ensure_project_idle()
        candidate = Project(path=project.path)
        try:
            version = candidate.validate_project_folder()
        except ValueError as exc:
            QMessageBox.warning(
                self._services.window,
                "Update Project",
                f"Unable to update project:\n{exc}",
            )
            return
        self._prepare_project_open(candidate, version, decline_opens_read_only=False)

    def open_project(self) -> None:
        self._ensure_project_idle()
        window = self._services.window
        selected_dir = QFileDialog.getExistingDirectory(
            window,
            "Select a VisVerity project folder",
            str(Path.home()),
        )
        if not selected_dir:
            return

        self.open_project_path(Path(selected_dir))

    def create_new_project(self) -> None:
        self._ensure_project_idle()
        services = self._services
        window = services.window
        _recent_projects = services.recent_projects

        dialog = NewProjectDialog(
            window,
            version_using_oxen=services.settings_controller.get_version_new_datasets_using_oxen(),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        if dialog.version_using_oxen and not self.require_oxen_user_configured():
            return
        project_name = dialog.project_name
        project_folder = dialog.project_location / project_name
        if project_folder.exists():
            QMessageBox.warning(
                window,
                "New Project",
                f"Project folder already exists:\n{project_folder}",
            )
            return

        try:
            project = Project.create(project_folder)
            if dialog.version_using_oxen and not self.require_oxen_user_configured(
                project
            ):
                return
            if dialog.version_using_oxen:
                project.archive_project_index()
        except (OSError, sqlite3.Error) as exc:
            QMessageBox.critical(
                window, "New Project", f"Unable to create project:\n{exc}"
            )
            return

        if dialog.version_using_oxen:
            self._begin_lifecycle()
            self._release_previous_repository(
                lambda: self._create_initial_oxen_commit(project)
            )
        else:
            self.set_active_project(project)

    def start_oxen_tracking(self) -> None:
        """Initialize and commit the current untracked project to Oxen."""
        self._ensure_project_idle()
        project = self._services.app_state.project.current_project
        if project is None or (project.path / ".oxen").exists():
            return
        if not self.require_oxen_user_configured(project):
            return
        try:
            project.write_oxenignore()
        except OSError as exc:
            QMessageBox.warning(self._services.window, "Enable Oxen", str(exc))
            return
        self._begin_lifecycle()

        def archived(_payload: dict[str, Any]) -> None:
            self._create_initial_oxen_commit(project, already_active=True)

        run_tracked_worker_with_progress(
            window=self._services.window,
            runtime_jobs=self._services.runtime_jobs,
            worker=ProjectIndexArchiveWorker(project),
            category="project_index_archive",
            on_finished=archived,
            on_failed=self._tracking_failed,
            title="Enable Oxen Tracking",
            preparing_message="Exporting project index...",
            canceling_message="Canceling project index export...",
        )

    def _create_initial_oxen_commit(
        self, project: Project, *, already_active: bool = False
    ) -> None:
        """Init the Oxen repo and commit .oxenignore so the branch exists before further add/commit calls."""
        commands = iter(
            [
                ("init", {"path": str(project.path)}),
                *[
                    ("add", {"path": str(path)})
                    for path in (
                        project.project_descriptor_path,
                        project.oxenignore_path,
                        project.metadata_dir,
                        project.annotations_dir,
                        project.media_dir,
                    )
                ],
                ("commit", {"message": "Initial project commit."}),
            ]
        )

        def advance(payload):
            command = next(commands, None)
            if command is None:
                if already_active:
                    self._end_lifecycle()
                    self.oxenTrackingChanged.emit(project)
                else:
                    self._activate_project(project)
            else:
                action, data = command
                self._services.oxen_manager.request(
                    action,
                    data,
                    on_finished=advance,
                    on_failed=self._tracking_failed
                    if already_active
                    else self._lifecycle_failed,
                )

        advance({})

    def _tracking_failed(self, message: str) -> None:
        self._end_lifecycle()
        project = self._services.app_state.project.current_project
        if project is not None:
            self.oxenTrackingChanged.emit(project)
        QMessageBox.warning(
            self._services.window,
            "Enable Oxen Failed",
            f"{message}\n\nThe repository was left intact. Check its status before "
            "retrying a commit. If the repository is unavailable, reopen the project.",
        )

    def close_active_project(self) -> None:
        self._ensure_project_idle()
        services = self._services
        window = services.window
        app_state = services.app_state
        project = app_state.project.current_project

        if project is None:
            window.statusBar().showMessage("No project is currently open.", 3000)
            return

        self._begin_lifecycle()
        self._export_then_release(
            lambda: self._project_closed(project.path),
            on_cancel=self._end_lifecycle,
        )

    def _project_closed(self, closed_project_path: Path) -> None:
        services = self._services
        window = services.window
        app_state = services.app_state
        app_state.workspace_dataset_view.set_provider(EmptyWorkspaceDatasetProvider())
        app_state.workspace_dataset_view.set_writer(EmptyWorkspaceDatasetWriter())
        app_state.project.current_project = None

        # Clearing selection drives image/sam cleanup through state signal orchestration.
        app_state.selection.selected_image_path = None
        app_state.project.is_dirty = False

        services.undo_manager.clear()
        self.activeProjectChanged.emit(None)
        window.setWindowTitle(app_state.display_name)
        window.statusBar().showMessage(f"Closed project: {closed_project_path}", 5000)
        self._end_lifecycle()

    def _begin_lifecycle(self) -> None:
        self._lifecycle_active = True
        self._services.app_state.project.operation_active = True

    def _end_lifecycle(self) -> None:
        self._lifecycle_active = False
        self._services.app_state.project.operation_active = False

    def _lifecycle_failed(self, message: str) -> None:
        def finish(payload=None):
            project = self._services.app_state.project.current_project
            if project is not None:
                self._project_closed(project.path)
            else:
                self._end_lifecycle()
            QMessageBox.warning(
                self._services.window, "Project Repository Operation Failed", message
            )

        manager = self._services.oxen_manager
        if manager.repository_ready:
            manager.close(on_finished=finish, on_failed=lambda error: finish())
        else:
            finish()

    def _ensure_project_idle(self) -> None:
        if self._lifecycle_active:
            raise RuntimeError("Wait for the current project operation to finish.")
        jobs = getattr(self._services, "runtime_jobs", None)
        if jobs is not None and jobs.active_jobs():
            raise RuntimeError("Wait for background jobs before changing projects.")
        if self._services.app_state.project.operation_active:
            raise RuntimeError(
                "Wait for the current repository operation to finish before changing projects."
            )

    def require_oxen_user_configured(self, project: Project | None = None) -> bool:
        """
        Checks to make sure that the user has configured Oxen with a name
        and email for tracking commits."""
        oxen_manager = self._services.oxen_manager
        try:
            user = oxen_manager.get_current_user()
        except OxenNoUserConfiguredError:
            config_dialog = OxenUserConfigInputDialog(parent=self._services.window)
            if config_dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            name, email = config_dialog.get_data()
            oxen_manager.set_user_config(name, email)
            user = oxen_manager.get_current_user()

        if project is None:
            return True

        index = project.get_index()
        try:
            if (
                index.find_user_by_identity(
                    user_id=user.user_id, name=user.name, email=user.email
                )
                is None
            ):
                index.upsert_user(
                    user_id=user.user_id, name=user.name, email=user.email
                )
        finally:
            index.close()
        return True
