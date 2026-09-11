from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialog, QFileDialog, QMenu, QMessageBox
from PySide6.QtCore import QObject, Signal

from visverity.annotation.annotation_io_controller import AnnotationIOController
from visverity.dataset.empty_workspace_dataset_provider import EmptyWorkspaceDatasetProvider
from visverity.dataset.empty_workspace_dataset_writer import EmptyWorkspaceDatasetWriter
from visverity.dataset.project_workspace_dataset_provider import ProjectWorkspaceDatasetProvider
from visverity.dataset.project_workspace_dataset_writer import ProjectWorkspaceDatasetWriter
from visverity.services.app_services import AppServices
from visverity.projects.project import Project
from visverity.projects.recent_projects_controller import RecentProjectsController
from visverity.ui.dialogs import NewProjectDialog



class ProjectController(QObject):
    activeProjectChanged = Signal(object) # Project | None
    """Coordinates project lifecycle actions for the main window."""

    def __init__(self, services: AppServices) -> None:
        super().__init__()
        self._services = services

    @property
    def services(self) -> AppServices:
        return self._services

    def set_active_project(self, project: Project) -> None:
        services = self._services
        window = services.window
        app_state = services.app_state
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
        app_state.selection.selected_annotation_key = None
        app_state.project.annotation_visibility = {}
        services.annotation_sync.clear_annotation_render_cache()
        app_state.project.is_dirty = False
        

        index = project.get_index()
        counts = index.counts_by_status()
        total = index.total_media()
        index.close()

        window.setWindowTitle(f"VisVerity - {project.name}")
        window.statusBar().showMessage(
            (
                f"Opened project: {project.path} "
                f"| Media: {total}, Unstarted: {counts['unstarted']}, Done: {counts['done']}"
            ),
            7000,
        )
        self.activeProjectChanged.emit(project)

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
        services = self._services
        window = services.window
        recent_projects = services.recent_projects

        # Cheap pre-flight check avoids creating index/db files under an unrelated folder.
        # if not project_path.is_dir() or not (project_path / "annotations").is_dir():
        #     QMessageBox.warning(
        #         window,
        #         "Open Project",
        #         f"Selected folder is not a valid VisVerity project:\n{project_path}",
        #     )
        #     return

        try:
            project = Project.open(project_path)
        except OSError as exc:
            QMessageBox.critical(window, "Open Project", f"Unable to open project:\n{exc}")
            return

        if not project.is_project_folder:
            QMessageBox.warning(
                window,
                "Open Project",
                f"Selected folder is not a valid VisVerity project:\n{project_path}",
            )
            return

        self.set_active_project(project)
        recent_projects.add_project(project.path)

    def open_project(self) -> None:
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
        services = self._services
        window = services.window
        recent_projects = services.recent_projects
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
            project = Project.create(project_folder, name=project_name)
        except OSError as exc:
            QMessageBox.critical(window, "New Project", f"Unable to create project:\n{exc}")
            return

        self.set_active_project(project)
        recent_projects.add_project(project.path)
        window.statusBar().showMessage(f"Created project: {project.path}", 5000)

    def close_active_project(self) -> None:
        services = self._services
        window = services.window
        app_state = services.app_state
        project = app_state.project.current_project

        if project is None:
            window.statusBar().showMessage("No project is currently open.", 3000)
            return

        closed_project_path = project.path
        app_state.workspace_dataset_view.set_provider(EmptyWorkspaceDatasetProvider())
        app_state.workspace_dataset_view.set_writer(EmptyWorkspaceDatasetWriter())
        app_state.project.current_project = None

        # Clearing selection drives image/sam cleanup through state signal orchestration.
        app_state.selection.selected_image_path = None
        app_state.project.is_dirty = False

        services.undo_manager.clear()
        self.activeProjectChanged.emit(None)
        window.setWindowTitle("VisVerity")
        window.statusBar().showMessage(f"Closed project: {closed_project_path}", 5000)
