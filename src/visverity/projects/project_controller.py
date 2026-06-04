from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMainWindow, QMenu, QMessageBox

from visverity.services.app_services import AppServices
from visverity.exporters.export_wizard import run_export_wizard
from visverity.importers.import_wizard import run_import_wizard
from visverity.projects.project import Project
from visverity.projects.recent_projects_controller import RecentProjectsController


def _set_active_project(
    services: AppServices,
    project: Project,
) -> None:
    window = services.window
    app_state = services.app_state
    app_state.project.current_project = project
    app_state.selection.selected_image_path = None
    app_state.project.selected_annotation_path = None
    app_state.project.selected_image_info = None
    app_state.project.selected_image_annotations = []
    app_state.selection.selected_annotation_key = None
    app_state.project.annotation_visibility = {}
    services.annotation_sync.clear_annotation_render_cache()
    app_state.project.modality_visibility = {}
    app_state.project.is_dirty = False
    services.render_selected_image(None)
    services.category_controller.set_categories_in_state(project.categories)
    services.set_modalities_in_state(project.modalities)
    services.annotations_tableview_controller().clear()

    index = project.get_index()
    counts = index.counts_by_status()
    total = index.total_assets()
    index.close()

    window.setWindowTitle(f"Visverity - {project.name}")
    window.statusBar().showMessage(
        (
            f"Opened project: {project.path} "
            f"| Assets: {total}, Unstarted: {counts['unstarted']}, Done: {counts['done']}"
        ),
        7000,
    )

    services.image_listview_controller().set_project(project)
    services.refresh_category_hotkeys()


def _populate_open_recent_menu(
    menu: QMenu,
    services: AppServices,
) -> None:
    recent_projects = services.recent_projects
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
            _open_project_path(services, path)

        action.triggered.connect(_on_recent_project_triggered)

    menu.addSeparator()
    clear_action = menu.addAction("Clear Recent Projects")

    def _on_clear_recent_triggered() -> None:
        _clear_recent_and_repopulate(menu, recent_projects)

    clear_action.triggered.connect(_on_clear_recent_triggered)


def _clear_recent_and_repopulate(
    menu: QMenu,
    recent_projects: RecentProjectsController,
) -> None:
    recent_projects.clear()
    menu.clear()
    no_recent = menu.addAction("No recent projects")
    no_recent.setEnabled(False)


def _open_project_path(
    services: AppServices,
    project_path: Path,
) -> None:
    window = services.window
    recent_projects = services.recent_projects
    if project_path.suffix.lower() != ".slproj":
        QMessageBox.warning(
            window,
            "Open Project",
            f"Selected folder is not a valid .slproj project:\n{project_path}",
        )
        return

    if not (project_path / "metadata.json").exists():
        QMessageBox.warning(
            window,
            "Open Project",
            f"Project metadata not found in:\n{project_path}",
        )
        return

    try:
        project = Project.open(project_path)
    except OSError as exc:
        QMessageBox.critical(window, "Open Project", f"Unable to open project:\n{exc}")
        return

    _set_active_project(services, project)
    recent_projects.add_project(project.path)


def _open_project(
    services: AppServices,
) -> None:
    window = services.window
    selected_dir = QFileDialog.getExistingDirectory(
        window,
        "Select a .slproj folder",
        str(Path.home()),
    )
    if not selected_dir:
        return

    _open_project_path(services, Path(selected_dir))


def _create_new_project(
    services: AppServices,
) -> None:
    window = services.window
    recent_projects = services.recent_projects
    dialog = services.new_project_dialog_factory(window)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return

    project_name = dialog.project_name
    project_folder = dialog.project_location / f"{project_name}.slproj"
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

    _set_active_project(services, project)
    recent_projects.add_project(project.path)
    window.statusBar().showMessage(f"Created project: {project.path}", 5000)


def _close_active_project(
    services: AppServices,
) -> None:
    window = services.window
    app_state = services.app_state
    project = app_state.project.current_project

    if project is None:
        window.statusBar().showMessage("No project is currently open.", 3000)
        return

    closed_project_path = project.path
    app_state.project.current_project = None

    # Clearing selection drives image/sam cleanup through state signal orchestration.
    app_state.selection.selected_image_path = None
    services.category_controller.set_categories_in_state([])
    services.set_modalities_in_state([])
    services.annotations_tableview_controller().clear()
    services.image_listview_controller().clear()
    app_state.project.is_dirty = False

    services.undo_manager.clear()

    window.setWindowTitle("Visverity")
    window.statusBar().showMessage(f"Closed project: {closed_project_path}", 5000)


def wire_actions(
    services: AppServices,
    app: QApplication,
) -> None:
    window = services.window
    app_state = services.app_state
    action_quit = window.findChild(QAction, "actionQuit")
    if action_quit is not None:
        action_quit.triggered.connect(app.quit)

    action_open = window.findChild(QAction, "actionOpen")
    if action_open is not None:
        def _on_open_triggered() -> None:
            _open_project(services)

        action_open.triggered.connect(_on_open_triggered)

    menu_file = window.findChild(QMenu, "menuFile")
    action_open_recent_placeholder = window.findChild(QAction, "actionOpen_Recent")
    if menu_file is not None and action_open_recent_placeholder is not None:
        menu_open_recent = QMenu("Open Recent", window)
        menu_file.insertMenu(action_open_recent_placeholder, menu_open_recent)
        menu_file.removeAction(action_open_recent_placeholder)

        def _on_open_recent_about_to_show() -> None:
            _populate_open_recent_menu(menu_open_recent, services)

        menu_open_recent.aboutToShow.connect(_on_open_recent_about_to_show)

    action_new_project = window.findChild(QAction, "actionNew")
    if action_new_project is not None:
        def _on_new_project_triggered() -> None:
            _create_new_project(services)

        action_new_project.triggered.connect(_on_new_project_triggered)

    action_close_project = window.findChild(QAction, "actionClose_project")
    if action_close_project is not None:
        def _on_close_project_triggered() -> None:
            _close_active_project(services)

        action_close_project.triggered.connect(_on_close_project_triggered)

    action_import = window.findChild(QAction, "actionImport")
    if action_import is not None:
        action_import.triggered.connect(
            lambda: run_import_wizard(
                window,
                app_state,
                job_registry=services.job_registry,
                set_categories_in_state=services.category_controller.set_categories_in_state,
                set_modalities_in_state=services.set_modalities_in_state,
                image_list_controller=services.image_listview_controller,
                refresh_annotation_visibility=services.refresh_annotation_visibility,
            )
        )

    action_export = window.findChild(QAction, "actionExport")
    if action_export is not None:
        action_export.triggered.connect(
            lambda: run_export_wizard(
                window,
                app_state,
                job_registry=services.job_registry,
            )
        )
