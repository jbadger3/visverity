from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import QMainWindow

from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import AnnotationTableViewController
from visverity.ui.main_window.view_controllers.category_tableview_controller import CategoryTableViewController
from visverity.ui.main_window.view_controllers.media_listview_controller import MediaListViewController


def create_media_listview_controller(
    window: QMainWindow,
) -> MediaListViewController:
    list_view = window.findChild(MediaListViewController, "mediaListViewController")
    if list_view is None:
        raise RuntimeError("mediaListView not found in main window UI")
    return list_view


def create_categories_tableview_controller(
    window: QMainWindow,
) -> CategoryTableViewController:
    table_view = window.findChild(CategoryTableViewController, "categoriesTableViewController")
    if table_view is None:
        raise RuntimeError("categoriesTableView not found in main window UI")
    return table_view


def create_annotations_tableview_controller(
    window: QMainWindow,
) -> AnnotationTableViewController:
    table_view = window.findChild(AnnotationTableViewController, "annotationsTableViewController")
    if table_view is None:
        raise RuntimeError("annotationsTableView not found in main window UI")
    return table_view
