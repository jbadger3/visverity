from __future__ import annotations

from PySide6.QtCore import QRectF
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsSimpleTextItem,
    QStyle,
    QStyleOptionGraphicsItem,
)


def create_label_badge(
    text: str,
    color: QColor,
    parent: QGraphicsItem | None = None,
) -> QGraphicsPathItem:
    badge = QGraphicsPathItem(parent)
    text_item = QGraphicsSimpleTextItem(text, badge)
    text_item.setBrush(QColor("black"))

    text_bounds = text_item.boundingRect()
    pad_x = 6.0
    pad_y = 3.0
    badge_rect = QRectF(
        0.0,
        0.0,
        text_bounds.width() + (pad_x * 2.0),
        text_bounds.height() + (pad_y * 2.0),
    )
    path = QPainterPath()
    path.addRoundedRect(badge_rect, 5.0, 5.0)

    fill = QColor(color)
    fill.setAlpha(max(80, fill.alpha()))
    badge.setPath(path)
    badge.setBrush(QBrush(fill))
    badge.setPen(QPen(QColor(0, 0, 0, 80), 1))
    text_item.setPos(pad_x, pad_y)
    return badge


def without_qt_selected_style(
    option: QStyleOptionGraphicsItem,
) -> QStyleOptionGraphicsItem:
    opt = QStyleOptionGraphicsItem(option)
    opt.state &= ~QStyle.StateFlag.State_Selected
    return opt
