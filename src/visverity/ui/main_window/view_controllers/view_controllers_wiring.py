from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import QListView, QMainWindow, QTableView

from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.state.selection_state import SelectionState
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import AnnotationTableViewController
from visverity.ui.main_window.view_controllers.category_tableview_controller import CategoryTableViewController
from visverity.ui.main_window.view_controllers.image_listview_controller import ImageListViewController
from visverity.ui.main_window.view_controllers.modality_tableview_controller import ModalityTableViewController


def create_image_listview_controller(
    window: QMainWindow,
    selection_state: SelectionState,
) -> ImageListViewController:
    list_view = window.findChild(QListView, "imagesListView")
    if list_view is None:
        raise RuntimeError("imagesListView not found in main window UI")

    return ImageListViewController(
        list_view,
        selection_state=selection_state,
    )


def create_categories_tableview_controller(
    window: QMainWindow,
    on_visibility_changed: Callable[[int, bool], None],
    on_name_changed: Callable[[int, str], None],
    on_color_changed: Callable[[int, str], None],
) -> CategoryTableViewController:
    table_view = window.findChild(QTableView, "categoriesTableView")
    if table_view is None:
        raise RuntimeError("categoriesTableView not found in main window UI")

    return CategoryTableViewController(
        table_view,
        on_visibility_changed=on_visibility_changed,
        on_name_changed=on_name_changed,
        on_color_changed=on_color_changed,
    )


def create_modalities_tableview_controller(
    window: QMainWindow,
    on_visibility_changed: Callable[[str, bool], None],
) -> ModalityTableViewController:
    table_view = window.findChild(QTableView, "modalitiesTableView")
    if table_view is None:
        raise RuntimeError("modalitiesTableView not found in main window UI")

    return ModalityTableViewController(
        table_view,
        on_visibility_changed=on_visibility_changed,
    )


def create_annotations_tableview_controller(
    window: QMainWindow,
    on_visibility_changed: Callable[[str, bool], None] | None,
    on_selection_changed: Callable[[str | None], None] | None,
) -> AnnotationTableViewController:
    table_view = window.findChild(QTableView, "annotationsTableView")
    if table_view is None:
        raise RuntimeError("annotationsTableView not found in main window UI")

    return AnnotationTableViewController(
        table_view,
        on_visibility_changed=on_visibility_changed,
        on_selection_changed=on_selection_changed,
    )
