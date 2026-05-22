from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject
from PySide6.QtGui import QActionGroup, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QLineEdit,
    QMainWindow,
    QMenu,
    QRadioButton,
    QSlider,
    QToolButton,
)

from visverity.annotation.annotation_state_change_dispatcher import AnnotationStateChangeDispatcher
from visverity.app_state import AppState
from visverity.ui import ui_initialization as ui_initialization_module
from visverity.ui.list_controllers import (
    AnnotationListController,
    CategoryListController,
    ImageListController,
    ModalityListController,
)


@dataclass(slots=True)
class UIHandles:
    """Typed references for UI-owned controllers, widgets, and shortcuts."""

    image_list_controller: ImageListController | None = None
    categories_list_controller: CategoryListController | None = None
    modalities_list_controller: ModalityListController | None = None
    annotations_list_controller: AnnotationListController | None = None

    tool_mode_action_group: QActionGroup | None = None

    eraser_size_menu: QMenu | None = None
    eraser_size_slider: QSlider | None = None
    brush_size_menu: QMenu | None = None
    brush_size_slider: QSlider | None = None

    sam_model_combo: QComboBox | None = None
    sam_prompt_edit: QLineEdit | None = None
    sam_mode_group: Any | None = None
    sam_point_label_group: Any | None = None
    sam_point_button: QToolButton | None = None
    sam_box_button: QToolButton | None = None
    sam_point_label_widget: Any | None = None
    sam_point_pos_radio: QRadioButton | None = None
    sam_point_neg_radio: QRadioButton | None = None

    sam_commit_shortcut_space: QShortcut | None = None
    annotation_delete_shortcut_delete: QShortcut | None = None
    annotation_delete_shortcut_backspace: QShortcut | None = None

    category_numpad_hotkey_filter: QObject | None = None


class UIControllerRegistry:
    """Creates and stores list controllers used across app composition."""

    def __init__(self, window: QMainWindow) -> None:
        self._window = window
        self._handles = UIHandles()

    @property
    def handles(self) -> UIHandles:
        return self._handles

    def initialize_list_controllers(
        self,
        *,
        app_state: AppState,
        on_image_selection_changed: Callable[[Path | None], None] | None,
        dispatcher: AnnotationStateChangeDispatcher | None,
    ) -> None:
        del app_state
        if on_image_selection_changed is None:
            raise RuntimeError(
                "on_image_selection_changed callback not set before initializing list controllers"
            )
        if dispatcher is None:
            raise RuntimeError("Dispatcher not set before initializing list controllers")

        image_list_controller = ui_initialization_module.create_image_list_controller(
            self._window,
            on_selection_changed=on_image_selection_changed,
        )
        categories_list_controller = (
            ui_initialization_module.create_categories_list_controller(
                self._window,
                on_visibility_changed=dispatcher.on_category_visibility_changed,
                on_name_changed=dispatcher.on_category_name_changed,
                on_color_changed=dispatcher.on_category_color_changed,
            )
        )
        modalities_list_controller = (
            ui_initialization_module.create_modalities_list_controller(
                self._window,
                on_visibility_changed=dispatcher.on_modality_visibility_changed,
            )
        )
        annotations_list_controller = (
            ui_initialization_module.create_annotations_list_controller(
                self._window,
                on_visibility_changed=dispatcher.on_annotation_visibility_changed,
                on_selection_changed=dispatcher.on_annotation_selected,
            )
        )

        self._handles.image_list_controller = image_list_controller
        self._handles.categories_list_controller = categories_list_controller
        self._handles.modalities_list_controller = modalities_list_controller
        self._handles.annotations_list_controller = annotations_list_controller

    def image_list_controller(self) -> ImageListController:
        controller = self._handles.image_list_controller
        if controller is None:
            raise RuntimeError("Image list controller is not initialized")
        return controller

    def categories_list_controller(self) -> CategoryListController:
        controller = self._handles.categories_list_controller
        if controller is None:
            raise RuntimeError("Categories list controller is not initialized")
        return controller

    def modalities_list_controller(self) -> ModalityListController:
        controller = self._handles.modalities_list_controller
        if controller is None:
            raise RuntimeError("Modalities list controller is not initialized")
        return controller

    def annotations_list_controller(self) -> AnnotationListController:
        controller = self._handles.annotations_list_controller
        if controller is None:
            raise RuntimeError("Annotations list controller is not initialized")
        return controller

    def clear_all_list_controllers(self) -> None:
        if self._handles.image_list_controller is not None:
            self._handles.image_list_controller.clear()
        if self._handles.categories_list_controller is not None:
            self._handles.categories_list_controller.clear()
        if self._handles.modalities_list_controller is not None:
            self._handles.modalities_list_controller.clear()
        if self._handles.annotations_list_controller is not None:
            self._handles.annotations_list_controller.clear()
