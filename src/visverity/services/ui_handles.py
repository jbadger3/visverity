from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (
    QLineEdit,
)
from visverity.ui.lists.annotation_list_controller import AnnotationListController
from visverity.ui.lists.category_list_controller import CategoryListController
from visverity.ui.lists.image_list_controller import ImageListController
from visverity.ui.lists.modality_list_controller import ModalityListController


@dataclass(slots=True)
class UIHandles:
    """Typed references for UI-owned controllers, widgets, and shortcuts."""

    image_list_controller: ImageListController | None = None
    categories_list_controller: CategoryListController | None = None
    modalities_list_controller: ModalityListController | None = None
    annotations_list_controller: AnnotationListController | None = None

    sam_commit_shortcut_space: QShortcut | None = None
    annotation_delete_shortcut_delete: QShortcut | None = None
    annotation_delete_shortcut_backspace: QShortcut | None = None

    category_numpad_hotkey_filter: QObject | None = None
