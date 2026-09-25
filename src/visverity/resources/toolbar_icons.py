from __future__ import annotations

from PySide6.QtGui import QAction, QPalette
from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QMainWindow,
    QStyle,
)

from visverity.resources.icon_utils import load_themed_icon

def apply_toolbar_icons(window: QMainWindow) -> None:
    bundled_icons: dict[str, str] = {
        "actionOpen": ":/icons/open.svg",
        "actionNew": ":/icons/new.svg",
        "actionModeBBox": ":/icons/bounding-box.svg",
        "actionModeBrush": ":/icons/brush.svg",
        "actionModeEraser": ":/icons/eraser.svg",
        "actionModePan": ":/icons/hand.svg",
        "actionModeSelect": ":/icons/select.svg",
        "actionModePolygon": ":/icons/polygon.svg",
        "actionUndo": ":/icons/undo.svg",
        "actionRedo": ":/icons/redo.svg",
        "actionModeSAM": ":/icons/sam.svg",
        "actionModeKeyPoint": ":/icons/keypoint.svg"
    }
    icon_color = window.palette().color(QPalette.ColorRole.WindowText)
    for name, path in bundled_icons.items():
        action = window.findChild(QAction, name)
        if action is not None:
            action.setIcon(load_themed_icon(path, icon_color, QSize(32, 32)))
