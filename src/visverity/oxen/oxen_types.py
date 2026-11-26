"""Shared Oxen values and parsing helpers, independent of Qt and native Oxen."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


PROTECTED_BRANCH = "main"
_TIMESTAMP_PATTERN = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2}) (\d{1,2}):(\d{2}):(\d{2})(?:\.(\d+))? ([+-])(\d{2}):(\d{2})(?::(\d{2}))?$"
)
_COMMIT_ID_NAME = re.compile(r"^[0-9a-f]{24,32}$")


@dataclass(frozen=True)
class OxenUser:
    user_id: str
    name: str
    email: str


@dataclass(frozen=True)
class DiscardResult:
    rel_path: str
    letter: str


@dataclass(frozen=True)
class CommitRecord:
    id: str
    parent_ids: tuple[str, ...]
    message: str
    author: str
    email: str
    timestamp: datetime | None

    @property
    def short_id(self) -> str:
        return self.id[:7]

    @property
    def is_merge(self) -> bool:
        return len(self.parent_ids) > 1


@dataclass(frozen=True)
class BranchRecord:
    name: str
    commit_id: str
    is_current: bool


@dataclass(frozen=True)
class HistoryView:
    """Display history, including remembered commits ahead of a detached HEAD."""

    commits: tuple[CommitRecord, ...]
    head_id: str | None
    is_detached: bool


@dataclass(frozen=True)
class OxenStatusSnapshot:
    branch_name: str = "main"
    commit_id: str = ""
    branches: tuple[tuple[str, str], ...] = ()
    current_user: OxenUser | None = None
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    modified: tuple[str, ...] = ()
    untracked: tuple[str, ...] = ()
    is_repo_clean: bool = True
    merge_in_progress: bool = False
    staged: tuple[tuple[str, str], ...] = ()
    unstaged: tuple[tuple[str, str], ...] = ()


def parse_oxen_timestamp(value: str) -> datetime | None:
    """Parse an Oxen timestamp with its UTC offset; return None if unrecognized."""
    match = _TIMESTAMP_PATTERN.match(str(value).strip())
    if match is None:
        return None
    year, month, day, hour, minute, second, fraction, sign, off_h, off_m, off_s = (
        match.groups()
    )
    offset = timedelta(hours=int(off_h), minutes=int(off_m), seconds=int(off_s or 0))
    if sign == "-":
        offset = -offset
    microsecond = int((fraction or "0")[:6].ljust(6, "0"))
    return datetime(
        int(year),
        int(month),
        int(day),
        int(hour),
        int(minute),
        int(second),
        microsecond,
        tzinfo=timezone(offset),
    )


def is_commit_id_branch_name(name: str) -> bool:
    return _COMMIT_ID_NAME.match(name) is not None


def commit_from_dict(value: dict) -> CommitRecord:
    timestamp = value["timestamp"]
    return CommitRecord(
        id=value["id"],
        parent_ids=tuple(value["parent_ids"]),
        message=value["message"],
        author=value["author"],
        email=value["email"],
        timestamp=datetime.fromisoformat(timestamp) if timestamp is not None else None,
    )


def snapshot_from_dict(value: dict) -> OxenStatusSnapshot:
    fields = dict(value)
    for name in ("added", "removed", "modified", "untracked"):
        fields[name] = tuple(fields[name])
    for name in ("branches", "staged", "unstaged"):
        fields[name] = tuple(tuple(item) for item in fields[name])
    if fields["current_user"] is not None:
        fields["current_user"] = OxenUser(**fields["current_user"])
    return OxenStatusSnapshot(**fields)


def history_from_dict(value: dict) -> HistoryView:
    return HistoryView(
        commits=tuple(commit_from_dict(commit) for commit in value["commits"]),
        head_id=value["head_id"],
        is_detached=value["is_detached"],
    )
