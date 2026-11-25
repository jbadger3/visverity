from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, QIODevice, QFile, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer


def load_themed_icon(path: str, color: QColor, size: QSize) -> QIcon:
    source_file = QFile(path)
    if not source_file.open(QIODevice.OpenModeFlag.ReadOnly):
        return QIcon()
    svg_data = source_file.readAll()
    color_hex = color.name().encode()
    svg_data.replace(b'fill="#000000"', b'fill="' + color_hex + b'"')
    svg_data.replace(b"fill:#000000", b"fill:" + color_hex)
    svg_data.replace(b'stroke="#000000"', b'stroke="' + color_hex + b'"')
    svg_data.replace(b"stroke:#000000", b"stroke:" + color_hex)

    root_end = svg_data.indexOf(b">")
    root_tag = svg_data.left(root_end)
    if root_tag.indexOf(b" fill=") < 0:
        svg_start = svg_data.indexOf(b"<svg")
        svg_data.insert(svg_start + len(b"<svg"), b' fill="' + color_hex + b'"')

    tinted = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    tinted.fill(Qt.GlobalColor.transparent)

    painter = QPainter(tinted)
    QSvgRenderer(svg_data).render(painter, QRectF(0, 0, size.width(), size.height()))
    painter.end()

    return QIcon(QPixmap.fromImage(tinted))
