from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QFile, QIODevice, Qt
from PySide6.QtGui import QAction, QPainter, QPixmap, QStandardItem, QStandardItemModel, QWheelEvent
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGraphicsView,
    QHBoxLayout,
    QLineEdit,
    QGraphicsScene,
    QListView,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QPushButton,
    QSplitter,
    QWidget,
)

from simplylabel.project import Project
from simplylabel.recent_projects import RecentProjectsManager
from simplylabel.state import AppState


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
IMAGE_LIST_PAGE_SIZE = 200
IMAGE_PATH_ROLE = Qt.ItemDataRole.UserRole + 1


class NewProjectDialog(QDialog):
    """Single dialog for naming and locating a new project."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Project")
        self.setMinimumWidth(480)

        layout = QFormLayout(self)

        self._name_edit = QLineEdit()
        layout.addRow("Project name:", self._name_edit)

        location_row = QHBoxLayout()
        self._location_edit = QLineEdit(str(Path.home()))
        self._location_edit.setReadOnly(True)
        self._browse_btn = QPushButton("Browse...")
        self._browse_btn.clicked.connect(self._browse)
        location_row.addWidget(self._location_edit)
        location_row.addWidget(self._browse_btn)
        layout.addRow("Location:", location_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _browse(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self, "Choose Project Location", self._location_edit.text()
        )
        if directory:
            self._location_edit.setText(directory)

    def _validate_and_accept(self) -> None:
        if not self._name_edit.text().strip():
            QMessageBox.warning(self, "New Project", "Project name cannot be empty.")
            return
        self.accept()

    @property
    def project_name(self) -> str:
        return self._name_edit.text().strip()

    @property
    def project_location(self) -> Path:
        return Path(self._location_edit.text().strip())


class AnnotationView(QGraphicsView):
    """Graphics view with fit-to-window behavior and wheel zoom."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._pixmap_item = None
        self._manual_zoom = False

        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)

    def clear_image(self) -> None:
        self._scene.clear()
        self._pixmap_item = None
        self._manual_zoom = False
        self.resetTransform()

    def set_image(self, pixmap: QPixmap) -> None:
        self._scene.clear()
        self._pixmap_item = self._scene.addPixmap(pixmap)
        self._scene.setSceneRect(0, 0, pixmap.width(), pixmap.height())
        self._manual_zoom = False
        self.resetTransform()
        self._fit_scene()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self._manual_zoom:
            self._fit_scene()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._pixmap_item is None:
            super().wheelEvent(event)
            return

        zoom_in_factor = 1.25
        zoom_out_factor = 1 / zoom_in_factor
        if event.angleDelta().y() > 0:
            self.scale(zoom_in_factor, zoom_in_factor)
        else:
            self.scale(zoom_out_factor, zoom_out_factor)
        self._manual_zoom = True

    def _fit_scene(self) -> None:
        if self._pixmap_item is None:
            return
        self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)


class ImageListController:
    """Provides paginated image loading into the left-panel list view."""

    def __init__(
        self,
        list_view: QListView,
        page_size: int = IMAGE_LIST_PAGE_SIZE,
        on_selection_changed: Callable[[Path | None], None] | None = None,
    ) -> None:
        self._list_view = list_view
        self._page_size = page_size
        self._model = QStandardItemModel(self._list_view)
        self._project: Project | None = None
        self._on_selection_changed = on_selection_changed
        self._offset = 0
        self._is_loading = False
        self._has_more = True

        self._list_view.setModel(self._model)
        scrollbar = self._list_view.verticalScrollBar()
        scrollbar.valueChanged.connect(self._on_scroll)
        self._list_view.selectionModel().currentChanged.connect(self._on_current_changed)

    def clear(self) -> None:
        self._project = None
        self._offset = 0
        self._is_loading = False
        self._has_more = False
        self._model.clear()

    def set_project(self, project: Project | None) -> None:
        self._project = project
        self._offset = 0
        self._is_loading = False
        self._has_more = project is not None
        self._model.clear()
        self.load_next_page()

    def load_next_page(self) -> None:
        if self._project is None or not self._has_more or self._is_loading:
            return

        self._is_loading = True
        index = self._project.get_index()
        try:
            assets = index.list_assets(limit=self._page_size, offset=self._offset)
        finally:
            index.close()

        if not assets:
            self._has_more = False
            self._is_loading = False
            return

        for asset in assets:
            resolved_path = self._resolve_asset_path(asset.rel_path, asset.source_path)
            if resolved_path is not None:
                label = resolved_path.name
                tooltip = str(resolved_path)
            else:
                label = f"asset:{asset.id}"
                tooltip = label

            item = QStandardItem(label)
            item.setEditable(False)
            item.setToolTip(tooltip)
            item.setData(str(resolved_path) if resolved_path is not None else None, IMAGE_PATH_ROLE)
            self._model.appendRow(item)

        loaded_count = len(assets)
        self._offset += loaded_count
        self._has_more = loaded_count == self._page_size
        self._is_loading = False

    def _on_scroll(self, value: int) -> None:
        scrollbar = self._list_view.verticalScrollBar()
        threshold = max(0, scrollbar.maximum() - 2)
        if value >= threshold:
            self.load_next_page()

    def _on_current_changed(self, current, previous) -> None:
        del previous
        if self._on_selection_changed is None:
            return

        if not current.isValid():
            self._on_selection_changed(None)
            return

        path_value = self._model.data(current, IMAGE_PATH_ROLE)
        if path_value:
            self._on_selection_changed(Path(path_value))
            return

        self._on_selection_changed(None)

    def _resolve_asset_path(
        self,
        rel_path: str | None,
        source_path: str | None,
    ) -> Path | None:
        if self._project is None:
            return None
        if rel_path:
            return self._project.path / rel_path
        if source_path:
            return Path(source_path)
        return None


def _update_selected_image(window: QMainWindow, app_state: AppState, image_path: Path | None) -> None:
    app_state.selected_image_path = image_path
    app_state.selected_annotation_path = None
    _render_selected_image(window, image_path)


def _render_selected_image(window: QMainWindow, image_path: Path | None) -> None:
    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is None:
        return

    if image_path is None:
        image_view.clear_image()
        return

    pixmap = QPixmap(str(image_path))
    if pixmap.isNull():
        image_view.clear_image()
        window.statusBar().showMessage(f"Unable to load image: {image_path}", 5000)
        return

    image_view.set_image(pixmap)


def _install_annotation_view(window: QMainWindow) -> None:
    current_view = window.findChild(QGraphicsView, "imageView")
    if current_view is None or isinstance(current_view, AnnotationView):
        return

    parent = current_view.parentWidget()
    if not isinstance(parent, QSplitter):
        return

    splitter = parent
    view_index = splitter.indexOf(current_view)
    if view_index < 0:
        return

    previous_sizes = splitter.sizes()
    stretch = current_view.sizePolicy().horizontalStretch() or 1

    annotation_view = AnnotationView(splitter)
    annotation_view.setObjectName("imageView")
    annotation_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    current_view.setParent(None)
    splitter.insertWidget(view_index, annotation_view)
    splitter.setStretchFactor(view_index, stretch)
    if previous_sizes:
        splitter.setSizes(previous_sizes)

    current_view.deleteLater()


def _ensure_image_list_controller(window: QMainWindow, app_state: AppState) -> ImageListController:
    controller = getattr(window, "_image_list_controller", None)
    if isinstance(controller, ImageListController):
        return controller

    list_view = window.findChild(QListView, "imagesListView")
    if list_view is None:
        raise RuntimeError("imagesListView not found in main window UI")

    controller = ImageListController(
        list_view,
        on_selection_changed=lambda p: _update_selected_image(window, app_state, p),
    )
    window._image_list_controller = controller
    return controller


def _ui_file_path() -> Path:
    package_ui = Path(__file__).resolve().parent / "ui" / "main_window.ui"
    project_ui = Path(__file__).resolve().parents[1] / "main_window.ui"

    # Prefer the workspace UI file during development so Qt Designer edits are
    # reflected immediately without syncing a duplicate file.
    if project_ui.exists():
        return project_ui

    return package_ui


def _set_active_project(window: QMainWindow, app_state: AppState, project: Project) -> None:
    """Apply project selection to runtime state and UI."""
    app_state.current_project = project
    app_state.selected_image_path = None
    app_state.selected_annotation_path = None
    app_state.is_dirty = False
    _render_selected_image(window, None)

    index = project.get_index()
    counts = index.counts_by_status()
    total = index.total_assets()
    index.close()

    window.setWindowTitle(f"SimplyLabel - {project.name}")
    window.statusBar().showMessage(
        (
            f"Opened project: {project.path} "
            f"| Assets: {total}, Unstarted: {counts['unstarted']}, Done: {counts['done']}"
        ),
        7000,
    )

    _ensure_image_list_controller(window, app_state).set_project(project)


def _collect_image_paths(images_root: Path) -> list[Path]:
    paths = [
        path
        for path in images_root.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    ]
    return sorted(paths)


def _import_raw_images(
    window: QMainWindow,
    app_state: AppState,
) -> None:
    project = app_state.current_project
    if project is None:
        QMessageBox.information(window, "Import", "Open or create a project first.")
        return

    source_dir = QFileDialog.getExistingDirectory(
        window,
        "Select Image Folder to Import",
        str(Path.home()),
    )
    if not source_dir:
        return

    source_root = Path(source_dir)
    image_paths = _collect_image_paths(source_root)
    if not image_paths:
        QMessageBox.warning(window, "Import", "No supported image files were found.")
        return

    copy_decision = QMessageBox.question(
        window,
        "Import",
        "Copy images into this project?\n\n"
        "Yes: copy files into project-managed storage.\n"
        "No: keep external references (default).",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    copy_images = copy_decision == QMessageBox.StandardButton.Yes

    copied_count = 0
    referenced_count = 0

    index = project.get_index()
    target_root = project.path / "images"
    if copy_images:
        target_root.mkdir(exist_ok=True)

    with index.transaction():
        for image_path in image_paths:
            if copy_images:
                relative_from_source = image_path.relative_to(source_root)
                destination = target_root / relative_from_source
                destination.parent.mkdir(parents=True, exist_ok=True)
                if not destination.exists():
                    shutil.copy2(image_path, destination)
                rel_path = str(destination.relative_to(project.path).as_posix())
                source_path = str(image_path.resolve())
                storage_mode = "copied"
                copied_count += 1
            else:
                rel_path = None
                source_path = str(image_path.resolve())
                storage_mode = "reference"
                referenced_count += 1

            asset_id = index.upsert_asset(
                storage_mode=storage_mode,
                rel_path=rel_path,
                source_path=source_path,
            )
            index.set_annotation_state(
                asset_id,
                status="unstarted",
                has_annotations=False,
                object_count=0,
            )

    counts = index.counts_by_status()
    total = index.total_assets()
    index.close()

    window.statusBar().showMessage(
        (
            f"Imported {len(image_paths)} images "
            f"({referenced_count} referenced, {copied_count} copied). "
            f"Total assets: {total}, Unstarted: {counts['unstarted']}, Done: {counts['done']}"
        ),
        10000,
    )

    _ensure_image_list_controller(window, app_state).set_project(project)


def _populate_open_recent_menu(
    menu: QMenu,
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
) -> None:
    """Rebuild the Open Recent submenu from current QSettings."""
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
            lambda checked=False, p=project_path: _open_project_path(
                window, app_state, recent_projects, p
            )
        )

    menu.addSeparator()
    clear_action = menu.addAction("Clear Recent Projects")
    clear_action.triggered.connect(
        lambda: _clear_recent_and_repopulate(menu, recent_projects)
    )


def _clear_recent_and_repopulate(
    menu: QMenu,
    recent_projects: RecentProjectsManager,
) -> None:
    """Clear the recent list and immediately refresh the submenu."""
    recent_projects.clear()
    menu.clear()
    no_recent = menu.addAction("No recent projects")
    no_recent.setEnabled(False)


def _open_project_path(
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
    project_path: Path,
) -> None:
    """Validate and open a .slproj folder path."""
    if project_path.suffix.lower() != ".slproj":
        QMessageBox.warning(
            window,
            "Open Project",
            f"Selected folder is not a valid .slproj project:\n{project_path}",
        )
        return

    # Check if metadata.json exists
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

    _set_active_project(window, app_state, project)
    recent_projects.add_project(project.path)


def _open_project(
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
) -> None:
    """Prompt and open an existing .slproj project folder."""
    selected_dir = QFileDialog.getExistingDirectory(
        window,
        "Select a .slproj folder",
        str(Path.home()),
    )
    if not selected_dir:
        return

    _open_project_path(window, app_state, recent_projects, Path(selected_dir))


def _create_new_project(
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
) -> None:
    dialog = NewProjectDialog(window)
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

    _set_active_project(window, app_state, project)
    recent_projects.add_project(project.path)
    window.statusBar().showMessage(f"Created project: {project.path}", 5000)


def _wire_actions(
    window: QMainWindow,
    app: QApplication,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
) -> None:
    action_quit = window.findChild(QAction, "actionQuit")
    if action_quit is not None:
        action_quit.triggered.connect(app.quit)

    action_open = window.findChild(QAction, "actionOpen")
    if action_open is not None:
        action_open.triggered.connect(
            lambda: _open_project(window, app_state, recent_projects)
        )

    # Replace the flat actionOpen_Recent placeholder with a dynamic submenu.
    menu_file = window.findChild(QMenu, "menuFile")
    action_open_recent_placeholder = window.findChild(QAction, "actionOpen_Recent")
    if menu_file is not None and action_open_recent_placeholder is not None:
        menu_open_recent = QMenu("Open Recent", window)
        menu_file.insertMenu(action_open_recent_placeholder, menu_open_recent)
        menu_file.removeAction(action_open_recent_placeholder)
        menu_open_recent.aboutToShow.connect(
            lambda: _populate_open_recent_menu(
                menu_open_recent, window, app_state, recent_projects
            )
        )

    action_new_project = window.findChild(QAction, "actionNew")
    if action_new_project is not None:
        action_new_project.triggered.connect(
            lambda: _create_new_project(window, app_state, recent_projects)
        )

    action_import = window.findChild(QAction, "actionImport")
    if action_import is not None:
        action_import.triggered.connect(lambda: _import_raw_images(window, app_state))


def create_main_window() -> QMainWindow:
    ui_path = _ui_file_path()
    loader = QUiLoader()
    ui_file = QFile(str(ui_path))

    if not ui_file.open(QIODevice.ReadOnly):
        raise RuntimeError(f"Unable to open UI file: {ui_path}")

    try:
        window = loader.load(ui_file)
    finally:
        ui_file.close()

    if window is None:
        raise RuntimeError(f"Unable to load UI file: {ui_path}")

    if not isinstance(window, QMainWindow):
        raise TypeError("Loaded UI root widget is not a QMainWindow")

    _install_annotation_view(window)

    return window


def main() -> int:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)

    app_state = AppState()
    app.setProperty("app_state", app_state)
    recent_projects = RecentProjectsManager()

    window = create_main_window()
    window.app_state = app_state
    _ensure_image_list_controller(window, app_state).clear()
    _wire_actions(window, app, app_state, recent_projects)
    window.show()
    return app.exec()
