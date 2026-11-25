from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPixmapItem

from visverity.annotation.types import MaskAnnotation
from visverity.ui.main_window.annotation_view.label_primitives.item_utils import (
    without_qt_selected_style,
)


class MaskQGraphicItem(QGraphicsPixmapItem):
    def __init__(
        self,
        annotation: MaskAnnotation | None,
        annotation_key: str,
        interactive: bool,
        on_selected: Callable[[str | None, Qt.KeyboardModifier], None] | None,
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self.annotation = annotation
        self.annotation_key = annotation_key
        self._interactive = interactive
        self._on_selected = on_selected
        self.setShapeMode(QGraphicsPixmapItem.ShapeMode.MaskShape)
        self.set_interactive(interactive)

    def set_interactive(self, interactive: bool) -> None:
        self._interactive = interactive
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, interactive)
        if not interactive and self.isSelected():
            self.setSelected(False)
        self.setAcceptedMouseButtons(
            Qt.MouseButton.LeftButton if interactive else Qt.MouseButton.NoButton
        )

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        if not self._interactive:
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if not self.isSelected():
            self.setSelected(True)
        callback = self._on_selected
        if callback is not None:
            callback(self.annotation_key, event.modifiers())

    def paint(self, painter, option, widget=None) -> None:
        # Keep selection style driven by overlay coloring; suppress Qt's dotted selected frame.
        cast(Any, super().paint)(painter, without_qt_selected_style(option), widget)
