from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QListView, QMainWindow, QTableView

from visverity.annotation.annotation_state_change_dispatcher import AnnotationStateChangeDispatcher
from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.ui.main_window.lists.annotation_list_controller import AnnotationListController
from visverity.ui.main_window.lists.category_list_controller import CategoryListController
from visverity.ui.main_window.lists.image_list_controller import ImageListController
from visverity.ui.main_window.lists.modality_list_controller import ModalityListController


def create_image_list_controller(
    window: QMainWindow,
    on_selection_changed: Callable[[Path | None], None],
) -> ImageListController:
    list_view = window.findChild(QListView, "imagesListView")
    if list_view is None:
        raise RuntimeError("imagesListView not found in main window UI")

    return ImageListController(
        list_view,
        on_selection_changed=on_selection_changed,
    )


def create_categories_list_controller(
    window: QMainWindow,
    on_visibility_changed: Callable[[int, bool], None],
    on_name_changed: Callable[[int, str], None],
    on_color_changed: Callable[[int, str], None],
) -> CategoryListController:
    table_view = window.findChild(QTableView, "categoriesTableView")
    if table_view is None:
        raise RuntimeError("categoriesTableView not found in main window UI")

    return CategoryListController(
        table_view,
        on_visibility_changed=on_visibility_changed,
        on_name_changed=on_name_changed,
        on_color_changed=on_color_changed,
    )


def create_modalities_list_controller(
    window: QMainWindow,
    on_visibility_changed: Callable[[str, bool], None],
) -> ModalityListController:
    table_view = window.findChild(QTableView, "modalitiesTableView")
    if table_view is None:
        raise RuntimeError("modalitiesTableView not found in main window UI")

    return ModalityListController(
        table_view,
        on_visibility_changed=on_visibility_changed,
    )


def create_annotations_list_controller(
    window: QMainWindow,
    on_visibility_changed: Callable[[str, bool], None] | None,
    on_selection_changed: Callable[[str | None], None] | None,
) -> AnnotationListController:
    table_view = window.findChild(QTableView, "annotationsTableView")
    if table_view is None:
        raise RuntimeError("annotationsTableView not found in main window UI")

    return AnnotationListController(
        table_view,
        on_visibility_changed=on_visibility_changed,
        on_selection_changed=on_selection_changed,
    )
