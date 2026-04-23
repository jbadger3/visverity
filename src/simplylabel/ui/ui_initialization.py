from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QFile, QIODevice
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QListView, QMainWindow, QSplitter, QTableView

from simplylabel.state import AppState
from simplylabel.ui.list_controllers import (
    AnnotationListController,
    CategoryListController,
    ImageListController,
    ModalityListController,
)


def ensure_image_list_controller(
    window: QMainWindow,
    app_state: AppState,
    on_selection_changed: Callable[[Path | None], None],
) -> ImageListController:
    del app_state
    controller = getattr(window, "_image_list_controller", None)
    if isinstance(controller, ImageListController):
        return controller

    list_view = window.findChild(QListView, "imagesListView")
    if list_view is None:
        raise RuntimeError("imagesListView not found in main window UI")

    controller = ImageListController(
        list_view,
        on_selection_changed=on_selection_changed,
    )
    window._image_list_controller = controller
    return controller


def ensure_categories_list_controller(
    window: QMainWindow,
    app_state: AppState,
    on_visibility_changed: Callable[[int, bool], None],
    on_name_changed: Callable[[int, str], None],
    on_color_changed: Callable[[int, str], None],
) -> CategoryListController:
    del app_state
    controller = getattr(window, "_categories_list_controller", None)
    if isinstance(controller, CategoryListController):
        return controller

    table_view = window.findChild(QTableView, "categoriesTableView")
    if table_view is None:
        raise RuntimeError("categoriesTableView not found in main window UI")

    controller = CategoryListController(
        table_view,
        on_visibility_changed=on_visibility_changed,
        on_name_changed=on_name_changed,
        on_color_changed=on_color_changed,
    )
    window._categories_list_controller = controller
    return controller


def ensure_modalities_list_controller(
    window: QMainWindow,
    app_state: AppState,
    on_visibility_changed: Callable[[str, bool], None],
) -> ModalityListController:
    del app_state
    controller = getattr(window, "_modalities_list_controller", None)
    if isinstance(controller, ModalityListController):
        return controller

    table_view = window.findChild(QTableView, "modalitiesTableView")
    if table_view is None:
        raise RuntimeError("modalitiesTableView not found in main window UI")

    controller = ModalityListController(
        table_view,
        on_visibility_changed=on_visibility_changed,
    )
    window._modalities_list_controller = controller
    return controller


def ensure_annotations_list_controller(
    window: QMainWindow,
    app_state_type: type[AppState],
    on_visibility_changed: Callable[[str, bool], None] | None,
    on_selection_changed: Callable[[str | None], None] | None,
) -> AnnotationListController:
    controller = getattr(window, "_annotations_list_controller", None)
    if isinstance(controller, AnnotationListController):
        return controller

    table_view = window.findChild(QTableView, "annotationsTableView")
    if table_view is None:
        raise RuntimeError("annotationsTableView not found in main window UI")

    app_state = getattr(window, "app_state", None)
    controller = AnnotationListController(
        table_view,
        on_visibility_changed=on_visibility_changed if isinstance(app_state, app_state_type) else None,
        on_selection_changed=on_selection_changed if isinstance(app_state, app_state_type) else None,
    )
    window._annotations_list_controller = controller
    return controller


def create_main_window(annotation_view_type: type) -> QMainWindow:
    ui_path = Path(__file__).resolve().parent / "main_window.ui"
    loader = QUiLoader()
    loader.registerCustomWidget(annotation_view_type)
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

    return window


def apply_default_splitter_sizes(window: QMainWindow) -> None:
    splitter = window.findChild(QSplitter, "splitter")
    if splitter is None or splitter.count() < 3:
        return

    total = splitter.width()
    if total <= 0:
        return

    quarter = max(1, total // 4)
    half = max(1, total - (quarter * 2))
    splitter.setSizes([quarter, half, quarter])
