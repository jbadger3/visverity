"""Lane assignment for drawing a commit graph; pure Python so it can be tested without Qt."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple, Sequence

from visverity.oxen.oxen_manager import CommitRecord


class GraphSegment(NamedTuple):
    from_lane: int
    to_lane: int
    color: (
        int  # index into the delegate's palette; stable for the life of a lane's line
    )


@dataclass(frozen=True)
class GraphRow:
    commit_id: str
    lane: int
    color: int
    is_merge: bool
    # Lines from the row's top edge down to the commit dot (children arriving).
    incoming: tuple[GraphSegment, ...]
    # Lines from the commit dot down to the row's bottom edge (parents leaving).
    outgoing: tuple[GraphSegment, ...]
    # Lines of other branches crossing this row untouched.
    passthrough: tuple[GraphSegment, ...]
    lane_count: int


def compute_graph_layout(commits: Sequence[CommitRecord]) -> list[GraphRow]:
    """Assign each commit (newest first) a lane and the line segments to draw in its row."""
    lanes: list[str | None] = []  # commit id each lane is waiting to reach
    colors: list[int] = []
    next_color = 0
    rows: list[GraphRow] = []

    def free_lane() -> int:
        for index, waiting in enumerate(lanes):
            if waiting is None:
                return index
        lanes.append(None)
        colors.append(0)
        return len(lanes) - 1

    for commit in commits:
        arriving = [
            index for index, waiting in enumerate(lanes) if waiting == commit.id
        ]
        passthrough = tuple(
            GraphSegment(index, index, colors[index])
            for index, waiting in enumerate(lanes)
            if waiting is not None and waiting != commit.id
        )

        if arriving:
            lane = arriving[0]
            color = colors[lane]
        else:
            lane = free_lane()
            color = next_color
            next_color += 1
        incoming = tuple(GraphSegment(index, lane, colors[index]) for index in arriving)

        for index in arriving:
            lanes[index] = None
        lanes[lane] = None

        outgoing: list[GraphSegment] = []
        for position, parent in enumerate(commit.parent_ids):
            if parent in lanes:
                target = lanes.index(parent)
            else:
                target = lane if position == 0 and lanes[lane] is None else free_lane()
                lanes[target] = parent
                if position == 0:
                    colors[target] = color
                else:
                    colors[target] = next_color
                    next_color += 1
            outgoing.append(GraphSegment(lane, target, colors[target]))

        while lanes and lanes[-1] is None:
            lanes.pop()
            colors.pop()

        used = [lane + 1, *(seg.from_lane + 1 for seg in passthrough)]
        used += [max(seg.from_lane, seg.to_lane) + 1 for seg in (*incoming, *outgoing)]
        rows.append(
            GraphRow(
                commit_id=commit.id,
                lane=lane,
                color=color,
                is_merge=len(commit.parent_ids) > 1,
                incoming=incoming,
                outgoing=tuple(outgoing),
                passthrough=passthrough,
                lane_count=max(used),
            )
        )
    return rows
