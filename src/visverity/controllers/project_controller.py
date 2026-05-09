from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMainWindow, QMenu, QMessageBox

from visverity.app_context import AppContext
from visverity.exporters.export_wizard import _run_export_wizard
from visverity.importers.import_wizard import _run_import_wizard
from visverity.project import Project
from visverity.controllers.recent_projects_controller import RecentProjectsController


def _set_active_project(
    context: AppContext,
    project: Project,
    *,
    render_selected_image: Callable[[QMainWindow, Path | None], None],
    set_categories_in_state: Callable[[QMainWindow, Any, list[dict[str, Any]]], None],
    set_modalities_in_state: Callable[[QMainWindow, Any, list[str]], None],
    ensure_annotations_list_controller: Callable[[QMainWindow], Any],
    ensure_image_list_controller: Callable[[QMainWindow, Any], Any],
) -> None:
    window = context.window
    app_state = context.app_state
    app_state.current_project = project
    app_state.selected_image_path = None
    app_state.selected_annotation_path = None
    app_state.selected_image_info = None
    app_state.selected_image_annotations = []
    app_state.selected_annotation_key = None
    app_state.annotation_visibility = {}
    app_state.annotation_render_entries = None
    app_state.annotation_render_index_by_key = None
    app_state.modality_visibility = {}
    app_state.is_dirty = False
    render_selected_image(window, None)
    set_categories_in_state(window, app_state, project.categories)
    set_modalities_in_state(window, app_state, project.modalities)
    ensure_annotations_list_controller(window).clear()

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

    ensure_image_list_controller(window, app_state).set_project(project)


def _populate_open_recent_menu(
    menu: QMenu,
    context: AppContext,
    *,
    open_project_path: Callable[[AppContext, Path], None],
) -> None:
    recent_projects = context.recent_projects
    menu.clear()
    projects = recent_projects.get_recent_projects()

    if not projects:
        no_recent = menu.addAction("No recent projects")
        no_recent.setEnabled(False)
        return

    for project_path in projects:
        action = menu.addAction(project_path.name)
        action.setToolTip(str(project_path))
        action.triggered.connect(
            lambda checked=False, p=project_path: open_project_path(context, p)
        )

    menu.addSeparator()
    clear_action = menu.addAction("Clear Recent Projects")
    clear_action.triggered.connect(
        lambda: _clear_recent_and_repopulate(menu, recent_projects)
    )


def _clear_recent_and_repopulate(
    menu: QMenu,
    recent_projects: RecentProjectsController,
) -> None:
    recent_projects.clear()
    menu.clear()
    no_recent = menu.addAction("No recent projects")
    no_recent.setEnabled(False)


def _open_project_path(
    context: AppContext,
    project_path: Path,
    *,
    set_active_project: Callable[[AppContext, Project], None],
) -> None:
    window = context.window
    recent_projects = context.recent_projects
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

    set_active_project(context, project)
    recent_projects.add_project(project.path)


def _open_project(
    context: AppContext,
    *,
    open_project_path: Callable[[AppContext, Path], None],
) -> None:
    window = context.window
    selected_dir = QFileDialog.getExistingDirectory(
        window,
        "Select a .slproj folder",
        str(Path.home()),
    )
    if not selected_dir:
        return

    open_project_path(context, Path(selected_dir))


def _create_new_project(
    context: AppContext,
    *,
    new_project_dialog_factory: Callable[[QMainWindow], Any],
    set_active_project: Callable[[AppContext, Project], None],
) -> None:
    window = context.window
    recent_projects = context.recent_projects
    dialog = new_project_dialog_factory(window)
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

    set_active_project(context, project)
    recent_projects.add_project(project.path)
    window.statusBar().showMessage(f"Created project: {project.path}", 5000)


def _close_active_project(
    context: AppContext,
    *,
    update_selected_image: Callable[[QMainWindow, Any, Path | None], None],
    set_categories_in_state: Callable[[QMainWindow, Any, list[dict[str, Any]]], None],
    set_modalities_in_state: Callable[[QMainWindow, Any, list[str]], None],
    ensure_annotations_list_controller: Callable[[QMainWindow], Any],
    ensure_image_list_controller: Callable[[QMainWindow, Any], Any],
) -> None:
    window = context.window
    app_state = context.app_state
    project = app_state.current_project

    if project is None:
        window.statusBar().showMessage("No project is currently open.", 3000)
        return

    closed_project_path = project.path
    app_state.current_project = None

    # Reuse image-selection cleanup for annotation + SAM transient state.
    update_selected_image(window, app_state, None)
    set_categories_in_state(window, app_state, [])
    set_modalities_in_state(window, app_state, [])
    ensure_annotations_list_controller(window).clear()
    ensure_image_list_controller(window, app_state).clear()
    app_state.is_dirty = False

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        undo_manager.clear()

    window.setWindowTitle("Visverity")
    window.statusBar().showMessage(f"Closed project: {closed_project_path}", 5000)


def _wire_actions(
    context: AppContext,
    app: QApplication,
    *,
    open_project: Callable[[AppContext], None],
    populate_open_recent_menu: Callable[[QMenu, AppContext], None],
    create_new_project: Callable[[AppContext], None],
    close_active_project: Callable[[AppContext], None],
    set_categories_in_state: Callable[[QMainWindow, Any, list[dict[str, Any]]], None],
    set_modalities_in_state: Callable[[QMainWindow, Any, list[str]], None],
    ensure_image_list_controller: Callable[[QMainWindow, Any], Any],
    update_selected_image: Callable[[QMainWindow, Any, Path | None], None],
    refresh_annotation_visibility: Callable[[QMainWindow, Any], None],
) -> None:
    window = context.window
    app_state = context.app_state
    action_quit = window.findChild(QAction, "actionQuit")
    if action_quit is not None:
        action_quit.triggered.connect(app.quit)

    action_open = window.findChild(QAction, "actionOpen")
    if action_open is not None:
        action_open.triggered.connect(lambda: open_project(context))

    menu_file = window.findChild(QMenu, "menuFile")
    action_open_recent_placeholder = window.findChild(QAction, "actionOpen_Recent")
    if menu_file is not None and action_open_recent_placeholder is not None:
        menu_open_recent = QMenu("Open Recent", window)
        menu_file.insertMenu(action_open_recent_placeholder, menu_open_recent)
        menu_file.removeAction(action_open_recent_placeholder)
        menu_open_recent.aboutToShow.connect(
            lambda: populate_open_recent_menu(menu_open_recent, context)
        )

    action_new_project = window.findChild(QAction, "actionNew")
    if action_new_project is not None:
        action_new_project.triggered.connect(lambda: create_new_project(context))

    action_close_project = window.findChild(QAction, "actionClose_project")
    if action_close_project is not None:
        action_close_project.triggered.connect(lambda: close_active_project(context))

    action_import = window.findChild(QAction, "actionImport")
    if action_import is not None:
        action_import.triggered.connect(
            lambda: _run_import_wizard(
                window,
                app_state,
                set_categories_in_state=set_categories_in_state,
                set_modalities_in_state=set_modalities_in_state,
                ensure_image_list_controller=ensure_image_list_controller,
                update_selected_image=update_selected_image,
                refresh_annotation_visibility=refresh_annotation_visibility,
            )
        )

    action_export = window.findChild(QAction, "actionExport")
    if action_export is not None:
        action_export.triggered.connect(
            lambda: _run_export_wizard(
                window,
                app_state,
            )
        )
