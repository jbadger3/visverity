"""Qt-independent presentation data for annotation graphics items."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor


@dataclass(frozen=True, slots=True)
class AnnotationItemPresentation:
    """View-only identity and styling for an annotation graphics item."""

    annotation_key: str
    label: str = ""
    anno_id: str = ""
    color: QColor | None = None
    selected: bool = False
    interactive: bool = False
    line_style: Qt.PenStyle = Qt.PenStyle.SolidLine
