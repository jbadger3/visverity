from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMainWindow

import visverity.resources.resources_rc  # noqa: F401
from visverity.resources.icon_utils import load_themed_icon
from visverity.resources.toolbar_icons import apply_toolbar_icons


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.0, 3.0])
@pytest.mark.parametrize(
    "path",
    [
        ":/icons/bounding-box.svg",
        ":/icons/sam.svg",
        ":/icons/search.svg",
        ":/icons/filter.svg",
        ":/icons/plus.svg",
        ":/icons/x.svg",
        ":/icons/tag.svg",
    ],
)
def test_themed_svg_icons_render_at_requested_display_scale(qapp, scale, path) -> None:
    icon = load_themed_icon(path, QColor("#c02040"))
    pixmap = icon.pixmap(QSize(32, 32), scale)

    assert pixmap.size() == QSize(round(32 * scale), round(32 * scale))
    assert pixmap.devicePixelRatioF() == scale
    image = pixmap.toImage()
    assert image.pixelColor(0, 0).alpha() == 0
    colors = [
        image.pixelColor(x, y)
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha() > 200
    ]
    assert colors
    assert all(
        abs(color.red() - 192) <= 1
        and abs(color.green() - 32) <= 1
        and abs(color.blue() - 64) <= 1
        for color in colors
    )


def test_toolbar_icon_remains_vector_backed_at_retina_resolution(qapp) -> None:
    window = QMainWindow()
    action = QAction(window)
    action.setObjectName("actionModeBBox")
    apply_toolbar_icons(window)

    icon = action.icon()
    low_resolution = icon.pixmap(QSize(32, 32), 1.0)
    retina = icon.pixmap(QSize(32, 32), 2.0)
    enlarged = low_resolution.scaled(
        64,
        64,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    assert retina.size() == QSize(64, 64)
    assert retina.devicePixelRatioF() == 2.0
    assert retina.toImage() != enlarged.toImage()


def test_themed_icon_paint_and_disabled_mode(qapp) -> None:
    icon = load_themed_icon(":/icons/bounding-box.svg", QColor("black"))
    normal = icon.pixmap(QSize(32, 32), 2.0)
    disabled = icon.pixmap(QSize(32, 32), 2.0, QIcon.Mode.Disabled)
    assert disabled.size() == QSize(64, 64)
    assert disabled.devicePixelRatioF() == 2.0
    assert disabled.toImage() != normal.toImage()

    target = QPixmap(64, 64)
    target.setDevicePixelRatio(2.0)
    target.fill(Qt.GlobalColor.transparent)
    painter = QPainter(target)
    icon.paint(painter, QRect(0, 0, 32, 32))
    painter.end()
    assert not np.array_equal(
        np.frombuffer(target.toImage().bits(), dtype=np.uint8),
        np.zeros(target.toImage().sizeInBytes(), dtype=np.uint8),
    )
