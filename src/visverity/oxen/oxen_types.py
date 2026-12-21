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
    """Immutable repository status returned by the Oxen worker.

    Checkout identity describes the selected revision, not permission to edit.
    In particular, a non-detached checkout does not establish that the dataset
    format is compatible or that dataset preparation has succeeded.

    Attributes:
        branch_name: SDK-reported branch name, a commit-ID-shaped name for a
            detached checkout, or a status label when no commit is selected.
        commit_id: Checked-out commit ID, or an empty string when unavailable.
        branches: Available branch names paired with their tip commit IDs,
            including any SDK-created commit-checkout branches.
        current_user: Configured Oxen identity, attached by the manager when
            available; otherwise None.
        added: Repository-relative paths of staged additions.
        removed: Repository-relative paths of staged or unstaged deletions,
            without duplicates.
        modified: Repository-relative paths of staged or unstaged modifications,
            without duplicates.
        untracked: Untracked file paths relative to the repository, including
            files inside untracked directories.
        is_repo_clean: Whether Oxen reports no staged changes, unstaged changes,
            untracked files, or merge in progress. This does not account for
            unexported metadata in the local dataset index.
        merge_in_progress: Whether the repository has an active merge marker.
        staged: Repository-relative paths paired with staged status letters:
            A (added), M (modified), or D (deleted).
        unstaged: Repository-relative paths paired with unstaged status letters:
            M (modified), D (deleted), or U (untracked).
        is_detached: Set to True by the worker for individual commit-ID checkouts,
            even when a named branch points to that same commit. The current SDK
            represents these checkouts with a commit-ID-shaped branch name.
            False for named-branch checkouts and when no commit is selected.
            This flag identifies checkout mode; it does not enforce read-only
            access.
    """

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
    is_detached: bool = False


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
    """Decode repository status with explicit checkout identity.

    Args:
        value: Status snapshot received from the Oxen worker.

    Returns:
        The decoded status snapshot.

    Raises:
        ValueError: If detached checkout state is missing or not boolean.
    """
    if not isinstance(value.get("is_detached"), bool):
        raise ValueError("Oxen status snapshot requires a boolean is_detached field.")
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
