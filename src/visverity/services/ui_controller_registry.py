from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtGui import QActionGroup, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QLineEdit,
    QMenu,
    QRadioButton,
    QSlider,
    QToolButton,
)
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
