from pathlib import Path
import re
import shutil, getpass

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import oxen
from oxen import Repo
from oxen.user import config_user, current_user
from PySide6.QtCore import QObject, Signal, Slot

from visverity.oxen.oxen_exceptions import OxenException, OxenInitializationError, OxenRepoNotSetError, OxenNoUserConfiguredError

@dataclass(frozen=True)
class OxenUser:
    user_id: str
    name: str
    email: str


@dataclass(frozen=True)
class DiscardResult:
    rel_path: str  # repo-relative, forward slashes
    letter: str  # A, D, M or U, the change that was discarded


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


_TIMESTAMP_PATTERN = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})(?:\.(\d+))? ([+-])(\d{2}):(\d{2})(?::(\d{2}))?$"
)
# Oxen checks out a commit id by creating a branch named after it.
_COMMIT_ID_NAME = re.compile(r"^[0-9a-f]{32}$")


def parse_oxen_timestamp(value: str) -> datetime | None:
    """Parse Oxen's '2026-10-22 19:09:14.228 +00:00:00' style timestamps; None when unrecognized."""
    match = _TIMESTAMP_PATTERN.match(str(value).strip())
    if match is None:
        return None
    year, month, day, hour, minute, second, fraction, sign, off_h, off_m, off_s = match.groups()
    offset = timedelta(hours=int(off_h), minutes=int(off_m), seconds=int(off_s or 0))
    if sign == "-":
        offset = -offset
    microsecond = int((fraction or "0")[:6].ljust(6, "0"))
    return datetime(
        int(year), int(month), int(day), int(hour), int(minute), int(second), microsecond,
        tzinfo=timezone(offset),
    )


def is_commit_id_branch_name(name: str) -> bool:
    return _COMMIT_ID_NAME.match(name) is not None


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


class OxenManager(QObject):
    oxenSnapshotChanged = Signal(object) # OxenStatusSnapshot
    def __init__(self):
        super().__init__()
        self._repo = None

    @property
    def repo(self) -> Repo | None:
        return self._repo

    def init(self, path: Path) -> None:
        """Initialize the Oxen repository."""
        try:
            self._repo = Repo(str(path))
            self._repo.init()
        except Exception as e:
            raise OxenInitializationError(str(path), str(e))

    def open(self, path: Path) -> None:
        """Attach to an already-initialized Oxen repository without re-initializing it."""
        try:
            self._repo = Repo(str(path))
        except Exception as e:
            raise OxenInitializationError(str(path), str(e))

    def close(self) -> None:
        """Detach the currently open Oxen repository."""
        self._repo = None

    def oxen_configured(self) -> bool:
        """Checks the status of Oxen configuration. Returns True if both the user and auth are configured."""
        return oxen.is_configured()

    def get_current_user(self) -> OxenUser:
        """Get the currently configured Oxen user.

            Raises OxenNoUserConfiguredError if no user is configured.
        """
        try:
            user = current_user()
            return OxenUser(user_id=getpass.getuser(), name=user.name, email=user.email)
        except Exception:
            raise OxenNoUserConfiguredError() 

    def set_user_config(self, name: str, email: str) -> None:
        """Set the user configuration for Oxen.
        
        Notes:
            This will configure the global Oxen user settings, 
            which by defaults saves the config to $HOME/.config/oxen/user_config.toml 
        """
        try:
            config_user(name, email)
        except Exception as e:
            raise OxenException(
                title="Oxen Set User Config Failed",
                user_message=str(e),
                technical_details=str(e)
            )

    def add(self, path: Path) -> None:
        """Add a file or directory to the Oxen repository."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        try:
            self._repo.add(str(path))
        except Exception as e:
            raise OxenException(
                title="Oxen Add Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        self._refresh_if_committed()

    def remove(self, path: Path, staged: bool = False) -> None:
        """Remove a file or directory from the Oxen repository.
        
        Notes:
        The Repo.rm deletes the underlying file and places and places a reference to the file in
        the files_added section of the PyStagedData, which is unexpected behavior...so instead
        we use Path to remove the file/directory...which results in the correct tracking by Oxen.
        """
        if self._repo is None:
            raise OxenRepoNotSetError()
        try:
            if staged:
                self._repo.rm(str(path), staged=staged)
            elif path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
            
        except Exception as e:
            raise OxenException(
                title="Oxen Remove Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        self._refresh_if_committed()

    def discard_changes(self, rel_path: str, letter: str) -> DiscardResult:
        """Discard working-tree (and staged) changes for a repo-relative path.

        Untracked (U) and newly added (A) files have no committed version to restore, so they are deleted.
        """
        if self._repo is None:
            raise OxenRepoNotSetError()
        abs_path = str(Path(self._repo.path) / rel_path)
        try:
            if letter == "A":
                self._repo.restore(abs_path, staged=True)
            if letter in ("A", "U"):
                self._repo.clean([abs_path], force=True)
            else:
                self._repo.restore(abs_path)
        except Exception as e:
            raise OxenException(
                title="Oxen Discard Changes Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        self.refresh_oxen_snapshot()
        return DiscardResult(rel_path=rel_path.replace("\\", "/"), letter=letter)

    def commit(self, message: str) -> None:
        """Commit changes to the Oxen repository with a message."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        try:
            self._repo.commit(message)
        except Exception as e:
            raise OxenException(
                title="Oxen Commit Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        self.refresh_oxen_snapshot()

    def log(self, limit: int | None = None) -> tuple[CommitRecord, ...]:
        """Return commits reachable from HEAD, newest first; an empty repo has none."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        try:
            commits = self._repo.log()
        except Exception as e:
            raise OxenException(
                title="Oxen Log Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        if limit is not None:
            commits = commits[:limit]
        return tuple(
            CommitRecord(
                id=str(commit.id),
                parent_ids=tuple(str(parent) for parent in commit.parent_ids),
                message=str(commit.message),
                author=str(commit.author),
                email=str(commit.email),
                timestamp=parse_oxen_timestamp(commit.timestamp),
            )
            for commit in commits
        )

    def list_branches(self) -> tuple[BranchRecord, ...]:
        """Return real branches; branches named after a commit id are checkout artifacts and are hidden."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        try:
            current = self._repo.current_branch
            current_name = current.name if current is not None else None
            branches = self._repo.branches()
        except Exception as e:
            raise OxenException(
                title="Oxen List Branches Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        return tuple(
            BranchRecord(name=str(branch.name), commit_id=str(branch.commit_id), is_current=str(branch.name) == current_name)
            for branch in branches
            if not is_commit_id_branch_name(str(branch.name))
        )

    def _refresh_if_committed(self) -> None:
        # current_branch is None until the first commit, and the snapshot needs a branch.
        if self._repo is not None and self._repo.current_branch is None:
            return
        self.refresh_oxen_snapshot()

    def refresh_oxen_snapshot(self) -> None:
        """Refresh the status of the Oxen repository."""

        try:
            if self._repo is None:
                snapshot = OxenStatusSnapshot(branch_name="No repo set")
                self.oxenSnapshotChanged.emit(snapshot)
                return
            current_branch = self._repo.current_branch
            branch_name = current_branch.name
            commit_id = current_branch.commit_id
            branches= tuple([(str(branch.name), str(branch.commit_id)) for branch in  self._repo.branches()])
            if oxen.is_configured():
                oxen_user = current_user()
                current_oxen_user = OxenUser(user_id=getpass.getuser(), name=oxen_user.name, email=oxen_user.email)
            else:
                current_oxen_user = None
            status = self._repo.status()
            added = tuple(status.added_files())
            removed = tuple(status.removed_files())
            modified = tuple(status.modified_files())
            clean_result = self._repo.clean()
            untracked = tuple([str(f) for f in clean_result.files])
            if len(added) > 0 or len(removed) > 0 or len(modified) > 0 or len(untracked) > 0:
                is_repo_clean = False
            else:
                is_repo_clean = True
            snapshot = OxenStatusSnapshot(
                branch_name=branch_name,
                commit_id=commit_id,
                branches=branches,
                current_user=current_oxen_user,
                added=added,
                removed=removed,
                modified=modified,
                untracked=untracked,
                is_repo_clean = is_repo_clean
            )
            self.oxenSnapshotChanged.emit(snapshot)
        except Exception as e:
            raise OxenException(
                title="Oxen Refresh Status Failed",
                user_message=str(e),
                technical_details=str(e)
            )
