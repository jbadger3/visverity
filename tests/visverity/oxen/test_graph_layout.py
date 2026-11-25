from __future__ import annotations

from visverity.oxen.graph_layout import GraphSegment, compute_graph_layout
from visverity.oxen.oxen_manager import CommitRecord


def _c(commit_id: str, *parents: str) -> CommitRecord:
    return CommitRecord(
        commit_id, tuple(parents), commit_id, "a", "a@example.com", None
    )


def _pairs(segments) -> set[tuple[int, int]]:
    return {(seg.from_lane, seg.to_lane) for seg in segments}


def test_empty_history_has_no_rows() -> None:
    assert compute_graph_layout([]) == []


def test_linear_history_stays_in_one_lane() -> None:
    rows = compute_graph_layout([_c("c3", "c2"), _c("c2", "c1"), _c("c1")])

    assert [row.lane for row in rows] == [0, 0, 0]
    assert all(row.lane_count == 1 for row in rows)
    assert rows[0].incoming == ()
    assert _pairs(rows[0].outgoing) == {(0, 0)}
    assert _pairs(rows[1].incoming) == {(0, 0)}
    assert rows[2].outgoing == ()
    assert len({row.color for row in rows}) == 1


def test_branch_that_forks_from_main_joins_back_at_the_fork_point() -> None:
    # main: m3 -> c2; feat: f1 -> c2
    rows = compute_graph_layout(
        [_c("m3", "c2"), _c("f1", "c2"), _c("c2", "c1"), _c("c1")]
    )
    m3, f1, c2, c1 = rows

    assert (m3.lane, f1.lane, c2.lane, c1.lane) == (0, 1, 0, 0)
    assert _pairs(f1.passthrough) == {(0, 0)}
    assert _pairs(f1.outgoing) == {(1, 0)}
    assert f1.lane_count == 2
    assert c1.lane_count == 1


def test_merge_commit_opens_a_second_lane_for_its_second_parent() -> None:
    rows = compute_graph_layout(
        [_c("M", "m3", "f1"), _c("m3", "c2"), _c("f1", "c2"), _c("c2", "c1"), _c("c1")]
    )
    merge, m3, f1, c2, _c1 = rows

    assert merge.is_merge
    assert _pairs(merge.outgoing) == {(0, 0), (0, 1)}
    assert merge.outgoing[0].color == merge.color
    assert merge.outgoing[1].color != merge.color
    assert (m3.lane, f1.lane, c2.lane) == (0, 1, 0)
    assert _pairs(m3.passthrough) == {(1, 1)}
    assert _pairs(f1.incoming) == {(1, 1)}
    assert _pairs(f1.outgoing) == {(1, 0)}
    assert not m3.is_merge


def test_two_unmerged_lines_run_side_by_side() -> None:
    rows = compute_graph_layout([_c("a2", "a1"), _c("b2", "b1"), _c("a1"), _c("b1")])
    a2, b2, a1, b1 = rows

    assert (a2.lane, b2.lane, a1.lane, b1.lane) == (0, 1, 0, 1)
    assert _pairs(a1.passthrough) == {(1, 1)}
    assert a1.outgoing == ()
    assert _pairs(b1.incoming) == {(1, 1)}
    assert a2.color != b2.color


def test_freed_lane_is_reused_by_a_later_branch_tip() -> None:
    rows = compute_graph_layout(
        [_c("a2", "a1"), _c("b2", "a1"), _c("a1", "r"), _c("x", "r"), _c("r")]
    )

    assert rows[1].lane == 1
    assert rows[3].lane == 0 or rows[3].lane == 1
    assert max(row.lane_count for row in rows) == 2


def test_truncated_history_keeps_the_line_going_past_the_last_row() -> None:
    rows = compute_graph_layout([_c("c3", "c2"), _c("c2", "c1")])

    assert _pairs(rows[-1].outgoing) == {(0, 0)}


def test_segments_are_graph_segments() -> None:
    rows = compute_graph_layout([_c("c2", "c1"), _c("c1")])

    assert isinstance(rows[0].outgoing[0], GraphSegment)
