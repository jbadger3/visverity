from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialog, QFileDialog, QMenu, QMessageBox
from PySide6.QtCore import QObject, Signal

from visverity.dataset.empty_workspace_dataset_provider import (
    EmptyWorkspaceDatasetProvider,
)
from visverity.dataset.empty_workspace_dataset_writer import EmptyWorkspaceDatasetWriter
from visverity.oxen.oxen_exceptions import OxenNoUserConfiguredError
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.project_workspace_dataset_writer import (
    ProjectWorkspaceDatasetWriter,
)
from visverity.services.app_services import AppServices
from visverity.projects.project import Project
from visverity.projects.recent_projects_controller import RecentProjectsController
from visverity.ui.dialogs import NewProjectDialog, OxenUserConfigInputDialog


class ProjectController(QObject):
    activeProjectChanged = Signal(object)  # Project | None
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
        is_legacy_project = project_path.suffix == ".slproj" and project_path.is_dir()
        if not is_legacy_project and not (
            (project_path / ".oxen").is_dir()
            and (project_path / "annotations").is_dir()
            and (project_path / "media").is_dir()
        ):
            QMessageBox.warning(
                window,
                "Open Project",
                f"Selected folder is not a valid VisVerity project:\n{project_path}",
            )
            return

        try:
            if is_legacy_project:
                project = Project(path=project_path)
                migrated = project.migrate_legacy_project()
                project.load_classes()
            else:
                project = Project.open(project_path)
                migrated = False
        except OSError as exc:
            QMessageBox.critical(
                window, "Open Project", f"Unable to open project:\n{exc}"
            )
            return

        if not project.is_project_folder:
            QMessageBox.warning(
                window,
                "Open Project",
                f"Selected folder is not a valid VisVerity project:\n{project_path}",
            )
            return

        if not self.require_oxen_user_configured(project):
            return

        if migrated:
            self._begin_lifecycle()
            self._create_initial_oxen_commit(project)
        else:
            self.set_active_project(project)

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

        if not self.require_oxen_user_configured():
            QMessageBox.warning(
                window,
                "New Project",
                "A valid Oxen user configuration (name and email) is required to create a project.",
            )
            return

        dialog = NewProjectDialog(window)
        if dialog.exec() != QDialog.DialogCode.Accepted:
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
            if not self.require_oxen_user_configured(project):
                return
        except OSError as exc:
            QMessageBox.critical(
                window, "New Project", f"Unable to create project:\n{exc}"
            )
            return

        self._begin_lifecycle()
        self._create_initial_oxen_commit(project)

    def _create_initial_oxen_commit(self, project: Project) -> None:
        """Init the Oxen repo and commit .oxenignore so the branch exists before further add/commit calls."""
        commands = iter(
            [
                ("init", {"path": str(project.path)}),
                *[
                    ("add", {"path": str(path)})
                    for path in (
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
                self._activate_project(project)
            else:
                action, data = command
                self._services.oxen_manager.request(
                    action, data, on_finished=advance, on_failed=self._lifecycle_failed
                )

        advance({})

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
        services.oxen_manager.close(
            on_finished=lambda payload: self._project_closed(project.path),
            on_failed=self._lifecycle_failed,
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
        setter = getattr(self._services.window, "_set_project_operation_active", None)
        if callable(setter):
            setter(True)

    def _end_lifecycle(self) -> None:
        self._lifecycle_active = False
        setter = getattr(self._services.window, "_set_project_operation_active", None)
        if callable(setter):
            setter(False)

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
        if getattr(self._services.window, "project_operation_active", False) is True:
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
