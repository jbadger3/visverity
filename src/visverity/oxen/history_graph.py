"""Read-only commit history model and the delegate that paints the graph lanes."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence

from PySide6.QtCore import (
    QModelIndex,
    QPersistentModelIndex,
    QPointF,
    QRectF,
    QSize,
    Qt,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QStandardItem,
    QStandardItemModel,
)
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from visverity.oxen.graph_layout import GraphRow, GraphSegment, compute_graph_layout
from visverity.oxen.oxen_manager import BranchRecord, CommitRecord

GRAPH_ROLE = Qt.ItemDataRole.UserRole + 1
REFS_ROLE = Qt.ItemDataRole.UserRole + 2
HEAD_ROLE = Qt.ItemDataRole.UserRole + 3
DIMMED_ROLE = Qt.ItemDataRole.UserRole + 4

_DIMMED_OPACITY = 0.45

HISTORY_HEADERS = ["Description", "Author", "Date", "Commit"]

_LANE_WIDTH = 14
_ROW_HEIGHT = 24
_DOT_RADIUS = 4
_PALETTE = tuple(
    QColor(code)
    for code in (
        "#4fc1ff",
        "#c586c0",
        "#dcdcaa",
        "#6a9955",
        "#ce9178",
        "#569cd6",
        "#d16969",
        "#4ec9b0",
    )
)


def format_relative_time(value: datetime | None, now: datetime | None = None) -> str:
    if value is None:
        return ""
    seconds = int(((now or datetime.now(timezone.utc)) - value).total_seconds())
    if seconds < 60:
        return "just now"
    for unit, size in (
        ("year", 31536000),
        ("month", 2592000),
        ("day", 86400),
        ("hour", 3600),
        ("minute", 60),
    ):
        if seconds >= size:
            count = seconds // size
            return f"{count} {unit}{'s' if count != 1 else ''} ago"
    return "just now"


def build_history_model(
    commits: Sequence[CommitRecord],
    branches: Sequence[BranchRecord] = (),
    parent=None,
    head_id: str | None = None,
) -> tuple[QStandardItemModel, int]:
    """Return the history model and the number of lanes the graph needs.

    Rows above head_id (newer commits, seen while detached) are marked dimmed; no head_id means the top row.
    """
    refs_by_commit: dict[str, list[str]] = {}
    for branch in branches:
        refs_by_commit.setdefault(branch.commit_id, []).append(branch.name)

    head_index = next(
        (i for i, commit in enumerate(commits) if commit.id == head_id), 0
    )
    rows = compute_graph_layout(commits)
    model = QStandardItemModel(parent)
    model.setHorizontalHeaderLabels(HISTORY_HEADERS)
    for position, (commit, row) in enumerate(zip(commits, rows)):
        message = QStandardItem(
            commit.message.splitlines()[0] if commit.message else ""
        )
        message.setData(row, GRAPH_ROLE)
        message.setData(tuple(refs_by_commit.get(commit.id, ())), REFS_ROLE)
        message.setData(position == head_index, HEAD_ROLE)
        message.setData(position < head_index, DIMMED_ROLE)
        author = QStandardItem(commit.author)
        author.setToolTip(commit.email)
        when = QStandardItem(format_relative_time(commit.timestamp))
        if commit.timestamp is not None:
            when.setToolTip(commit.timestamp.strftime("%Y-%m-%d %H:%M:%S %z"))
        short = QStandardItem(commit.short_id)
        short.setToolTip(commit.id)
        items = [message, author, when, short]
        for item in items:
            item.setEditable(False)
            if position < head_index:
                item.setForeground(QBrush(QColor(128, 128, 128)))
        message.setToolTip(commit.message)
        model.appendRow(items)
    return model, max((row.lane_count for row in rows), default=0)


class HistoryGraphDelegate(QStyledItemDelegate):
    """Paints lane lines, the commit dot and ref badges in the description column."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._lane_count = 1

    def set_lane_count(self, lane_count: int) -> None:
        self._lane_count = max(1, lane_count)

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        hint = super().sizeHint(option, index)
        return QSize(hint.width() + self._lane_count * _LANE_WIDTH, _ROW_HEIGHT)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        row = index.data(GRAPH_ROLE)
        if not isinstance(row, GraphRow):
            super().paint(painter, option, index)
            return

        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        text = styled.text
        styled.text = ""
        style = styled.widget.style() if styled.widget is not None else None
        if style is not None:
            style.drawControl(
                QStyle.ControlElement.CE_ItemViewItem, styled, painter, styled.widget
            )

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if index.data(DIMMED_ROLE):
            painter.setOpacity(_DIMMED_OPACITY)
        self._paint_lanes(
            painter,
            option.rect,
            row,
            is_head=bool(index.data(HEAD_ROLE)),
            base=option.palette.base().color(),
        )

        x = option.rect.left() + self._lane_count * _LANE_WIDTH + 6
        for ref in index.data(REFS_ROLE) or ():
            x = self._paint_badge(
                painter, option, x, ref, _PALETTE[row.color % len(_PALETTE)]
            )
        text_rect = QRectF(
            x, option.rect.top(), max(0, option.rect.right() - x), option.rect.height()
        )
        role = (
            QPalette.ColorRole.HighlightedText
            if option.state & QStyle.StateFlag.State_Selected
            else QPalette.ColorRole.Text
        )
        painter.setPen(option.palette.color(role))
        elided = option.fontMetrics.elidedText(
            text, Qt.TextElideMode.ElideRight, int(text_rect.width())
        )
        painter.drawText(
            text_rect,
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            elided,
        )
        painter.restore()

    def _paint_lanes(
        self, painter: QPainter, rect, row: GraphRow, is_head: bool, base: QColor
    ) -> None:
        top = rect.top()
        bottom = rect.bottom() + 1
        mid = (top + bottom) / 2

        def lane_x(lane: int) -> float:
            return rect.left() + 8 + lane * _LANE_WIDTH

        def stroke(segment: GraphSegment, start: QPointF, end: QPointF) -> None:
            painter.setPen(QPen(_PALETTE[segment.color % len(_PALETTE)], 2))
            path = QPainterPath(start)
            if start.x() == end.x():
                path.lineTo(end)
            else:
                half = (start.y() + end.y()) / 2
                path.cubicTo(QPointF(start.x(), half), QPointF(end.x(), half), end)
            painter.drawPath(path)

        for seg in row.passthrough:
            stroke(
                seg,
                QPointF(lane_x(seg.from_lane), top),
                QPointF(lane_x(seg.to_lane), bottom),
            )
        for seg in row.incoming:
            stroke(
                seg,
                QPointF(lane_x(seg.from_lane), top),
                QPointF(lane_x(seg.to_lane), mid),
            )
        for seg in row.outgoing:
            stroke(
                seg,
                QPointF(lane_x(seg.from_lane), mid),
                QPointF(lane_x(seg.to_lane), bottom),
            )

        color = _PALETTE[row.color % len(_PALETTE)]
        center = QPointF(lane_x(row.lane), mid)
        painter.setPen(QPen(color, 2))
        painter.setBrush(base if row.is_merge else color)
        painter.drawEllipse(center, _DOT_RADIUS, _DOT_RADIUS)
        if is_head:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(center, _DOT_RADIUS + 3, _DOT_RADIUS + 3)

    def _paint_badge(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        x: float,
        name: str,
        color: QColor,
    ) -> float:
        width = option.fontMetrics.horizontalAdvance(name) + 10
        rect = QRectF(x, option.rect.top() + 4, width, option.rect.height() - 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(rect, 4, 4)
        painter.setPen(QColor("#1e1e1e"))
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), name)
        return x + width + 4
