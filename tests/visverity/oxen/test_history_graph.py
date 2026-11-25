from __future__ import annotations

from datetime import datetime, timedelta, timezone

from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QStyleOptionViewItem, QTreeView

from visverity.oxen.history_graph import (
    DIMMED_ROLE,
    GRAPH_ROLE,
    HEAD_ROLE,
    REFS_ROLE,
    HistoryGraphDelegate,
    build_history_model,
    format_relative_time,
)
from visverity.oxen.oxen_manager import BranchRecord, CommitRecord

_NOW = datetime(2026, 10, 22, tzinfo=timezone.utc)


def _c(commit_id: str, *parents: str, message: str | None = None) -> CommitRecord:
    return CommitRecord(
        commit_id * 8,
        tuple(p * 8 for p in parents),
        message or commit_id,
        "Ann",
        "a@x.io",
        _NOW,
    )


def test_relative_time_units() -> None:
    assert format_relative_time(None) == ""
    assert format_relative_time(_NOW - timedelta(seconds=5), _NOW) == "just now"
    assert format_relative_time(_NOW - timedelta(minutes=1), _NOW) == "1 minute ago"
    assert format_relative_time(_NOW - timedelta(hours=3), _NOW) == "3 hours ago"
    assert format_relative_time(_NOW - timedelta(days=400), _NOW) == "1 year ago"


def test_model_rows_carry_layout_refs_and_columns() -> None:
    commits = [_c("b", "a", message="second\nbody"), _c("a")]
    branches = [BranchRecord("main", commits[0].id, True)]

    model, lane_count = build_history_model(commits, branches)

    assert (model.rowCount(), model.columnCount(), lane_count) == (2, 4, 1)
    first = model.index(0, 0)
    assert first.data() == "second"
    assert first.data(GRAPH_ROLE).commit_id == commits[0].id
    assert first.data(REFS_ROLE) == ("main",)
    assert model.index(1, 0).data(REFS_ROLE) == ()
    assert model.index(0, 3).data() == commits[0].short_id


def test_empty_history_builds_empty_model() -> None:
    model, lane_count = build_history_model([])

    assert (model.rowCount(), lane_count) == (0, 0)


def test_delegate_paints_a_merge_graph_without_error() -> None:
    app = QApplication.instance() or QApplication([])
    commits = [_c("m", "a", "b"), _c("a", "r"), _c("b", "r"), _c("r")]
    model, lane_count = build_history_model(
        commits, [BranchRecord("main", commits[0].id, True)]
    )
    view = QTreeView()
    view.setModel(model)
    delegate = HistoryGraphDelegate(view)
    delegate.set_lane_count(lane_count)
    image = QImage(300, 24, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    for row in range(model.rowCount()):
        option = QStyleOptionViewItem()
        option.rect = image.rect()
        option.widget = view
        option.palette = view.palette()
        option.fontMetrics = view.fontMetrics()
        delegate.paint(painter, option, model.index(row, 0))
    painter.end()

    assert delegate.sizeHint(QStyleOptionViewItem(), model.index(0, 0)).height() == 24
    assert app is not None


def test_rows_ahead_of_head_are_dimmed_and_head_is_marked() -> None:
    commits = [_c("c", "b"), _c("b", "a"), _c("a")]

    model, _lanes = build_history_model(commits, head_id=commits[1].id)

    assert [model.index(row, 0).data(DIMMED_ROLE) for row in range(3)] == [
        True,
        False,
        False,
    ]
    assert [model.index(row, 0).data(HEAD_ROLE) for row in range(3)] == [
        False,
        True,
        False,
    ]


def test_without_head_id_the_top_row_is_head_and_nothing_is_dimmed() -> None:
    commits = [_c("b", "a"), _c("a")]

    model, _lanes = build_history_model(commits)

    assert [model.index(row, 0).data(HEAD_ROLE) for row in range(2)] == [True, False]
    assert not any(model.index(row, 0).data(DIMMED_ROLE) for row in range(2))
