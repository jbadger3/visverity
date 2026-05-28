from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QFile, QIODevice, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QListView, QMainWindow, QPushButton, QTableView

from visverity.annotation.annotation_state_change_dispatcher import AnnotationStateChangeDispatcher
from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.app_state import AppState
from visverity.ui.lists.annotation_list_controller import AnnotationListController
from visverity.ui.lists.category_list_controller import CategoryListController
from visverity.ui.lists.image_list_controller import ImageListController
from visverity.ui.lists.modality_list_controller import ModalityListController
from visverity.ui.lists.wiring import (
    create_annotations_list_controller,
    create_categories_list_controller,
    create_image_list_controller,
    create_modalities_list_controller,
)

if TYPE_CHECKING:
    from visverity.services.app_services import AppServices
    from visverity.services.ui_handles import UIHandles


def _ui_handles(window: QMainWindow) -> UIHandles:
    from visverity.services.app_services import require_app_services

    return require_app_services(window).ui_handles


def create_main_window(annotation_view_type: type) -> QMainWindow:
    ui_path = Path(__file__).resolve().parent / "main_window" / "main_window.ui"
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


def wire_annotation_buttons(
    window: QMainWindow,
    dispatcher: AnnotationStateChangeDispatcher,
    workflow_controller: AnnotationWorkflowController,
    services: AppServices,
) -> None:
    show_all_button = window.findChild(QPushButton, "showAllAnnotationsButton")
    if show_all_button is not None:
        show_all_button.clicked.connect(dispatcher.show_all_annotations)

    hide_all_button = window.findChild(QPushButton, "hideAllAnnotationsButton")
    if hide_all_button is not None:
        hide_all_button.clicked.connect(dispatcher.hide_all_annotations)

    change_category_button = window.findChild(QPushButton, "changeAnnotationCategoryButton")
    if change_category_button is not None:
        change_category_button.clicked.connect(workflow_controller.change_selected_annotation_category)

    services.update_change_annotation_category_button_state()


def wire_sam_commit_shortcuts(window: QMainWindow, workflow_controller: AnnotationWorkflowController) -> None:
    space_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), window)
    space_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
    space_shortcut.activated.connect(workflow_controller.commit_sam_preview_annotation)

    _ui_handles(window).sam_commit_shortcut_space = space_shortcut


def wire_annotation_delete_shortcuts(
    window: QMainWindow,
    workflow_controller: AnnotationWorkflowController,
) -> None:
    delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), window)
    delete_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
    delete_shortcut.activated.connect(workflow_controller.delete_selected_annotations)

    backspace_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Backspace), window)
    backspace_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
    backspace_shortcut.activated.connect(workflow_controller.delete_selected_annotations)

    ui_handles = _ui_handles(window)
    ui_handles.annotation_delete_shortcut_delete = delete_shortcut
    ui_handles.annotation_delete_shortcut_backspace = backspace_shortcut


def wire_reactive_state_bindings(
    window: QMainWindow,
    app_state: AppState,
    annotation_view_type: type,
    refresh_annotation_visibility: Callable[[], None],
) -> None:
    annotation_view = window.findChild(annotation_view_type, "annotationView")
    if annotation_view is None:
        return

    # Direct UI updates for tool properties
    app_state.tool.brushSizeChanged.connect(annotation_view.set_brush_size)
    app_state.tool.eraserSizeChanged.connect(annotation_view.set_eraser_size)
    app_state.sam.inputModeChanged.connect(annotation_view.set_sam_input_mode)
    app_state.sam.pointLabelChanged.connect(annotation_view.set_sam_point_label)

    # Refresh overlays when selection or SAM preview/prompt state changes.
    def _on_overlay_relevant_state_changed(*_args: object) -> None:
        refresh_annotation_visibility()

    app_state.selection.selectedImagePathChanged.connect(_on_overlay_relevant_state_changed)
    app_state.selection.selectedAnnotationKeyChanged.connect(_on_overlay_relevant_state_changed)
    app_state.sam.pointPromptsChanged.connect(_on_overlay_relevant_state_changed)
    app_state.sam.boxPromptChanged.connect(_on_overlay_relevant_state_changed)
    app_state.sam.currentMaskChanged.connect(_on_overlay_relevant_state_changed)
    app_state.sam.currentScoreChanged.connect(_on_overlay_relevant_state_changed)
