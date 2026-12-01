from __future__ import annotations

import logging

from PySide6.QtCore import QByteArray, QFile, QIODevice, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QStyleOption


_logger = logging.getLogger(__name__)


class _ThemedSvgIconEngine(QIconEngine):
    def __init__(self, svg_data: QByteArray) -> None:
        super().__init__()
        self._svg_data = svg_data
        self._renderer = QSvgRenderer(svg_data)

    def clone(self) -> _ThemedSvgIconEngine:
        return _ThemedSvgIconEngine(self._svg_data)

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        pixmap = QPixmap(size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, QRect(0, 0, size.width(), size.height()), mode, state)
        painter.end()
        return pixmap

    def paint(
        self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State
    ) -> None:
        if mode == QIcon.Mode.Normal:
            self._renderer.render(painter, QRectF(rect))
            return

        device = painter.device()
        ratio = device.devicePixelRatioF() if device is not None else 1.0
        pixmap = QPixmap(rect.size() * ratio)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        icon_painter = QPainter(pixmap)
        self._renderer.render(icon_painter, QRectF(0, 0, rect.width(), rect.height()))
        icon_painter.end()
        styled = QApplication.style().generatedIconPixmap(mode, pixmap, QStyleOption())
        painter.drawPixmap(rect.topLeft(), styled)


def load_themed_icon(path: str, color: QColor) -> QIcon:
    source_file = QFile(path)
    if not source_file.open(QIODevice.OpenModeFlag.ReadOnly):
        _logger.warning("Unable to open icon resource: %s", path)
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

    engine = _ThemedSvgIconEngine(svg_data)
    if not engine._renderer.isValid():
        _logger.warning("Invalid SVG icon resource: %s", path)
        return QIcon()
    return QIcon(engine)
