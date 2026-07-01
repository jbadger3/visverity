from __future__ import annotations

from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QMainWindow,
    QStyle,
)

def apply_toolbar_icons(window: QMainWindow) -> None:
    style = window.style()

    _SP = QStyle.StandardPixmap
    standard_icons: dict[str, QStyle.StandardPixmap] = {
        "actionNew": _SP.SP_FileIcon,
        "actionOpen": _SP.SP_DirOpenIcon,
    }
    for name, sp in standard_icons.items():
        action = window.findChild(QAction, name)
        if action is not None:
            action.setIcon(style.standardIcon(sp))

    bundled_icons: dict[str, str] = {
        "actionUndo": ":/icons/undo.svg",
        "actionRedo": ":/icons/redo.svg",
    }
    for name, path in bundled_icons.items():
        action = window.findChild(QAction, name)
        if action is not None:
            action.setIcon(QIcon(path))
