from pathlib import Path
import re
import shutil, getpass

from dataclasses import dataclass
from typing import Sequence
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


@dataclass(frozen=True)
class HistoryView:
    commits: tuple[CommitRecord, ...]  # newest first; while detached this may include commits newer than HEAD
    head_id: str | None
    is_detached: bool


_TIMESTAMP_PATTERN = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})(?:\.(\d+))? ([+-])(\d{2}):(\d{2})(?::(\d{2}))?$"
)
# Oxen checks out a commit id by creating a branch named after it.
# Oxen ids are 128-bit hex without zero padding, so they can be shorter than 32 characters.
_COMMIT_ID_NAME = re.compile(r"^[0-9a-f]{24,32}$")
PROTECTED_BRANCH = "main"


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


def _merge_paths(*groups) -> tuple[str, ...]:
    """Union of path lists in first-seen order; status reports staged and unstaged changes separately."""
    return tuple(dict.fromkeys(str(path) for group in groups for path in group))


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
    # (path, letter) pairs: staged letters are A/M/D, unstaged letters are M/D/U.
    staged: tuple[tuple[str, str], ...] = ()
    unstaged: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class _StatusParts:
    staged_added: tuple[str, ...]
    staged_modified: tuple[str, ...]
    staged_removed: tuple[str, ...]
    unstaged_modified: tuple[str, ...]
    unstaged_removed: tuple[str, ...]
    untracked: tuple[str, ...]

    def pending(self) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        """(added, removed, modified, untracked) with staged and unstaged changes combined."""
        return (
            self.staged_added,
            _merge_paths(self.staged_removed, self.unstaged_removed),
            _merge_paths(self.staged_modified, self.unstaged_modified),
            self.untracked,
        )

    def staged(self) -> tuple[tuple[str, str], ...]:
        return (
            *((path, "A") for path in self.staged_added),
            *((path, "M") for path in self.staged_modified),
            *((path, "D") for path in self.staged_removed),
        )

    def unstaged(self) -> tuple[tuple[str, str], ...]:
        return (
            *((path, "M") for path in self.unstaged_modified),
            *((path, "D") for path in self.unstaged_removed),
            *((path, "U") for path in self.untracked),
        )


class OxenManager(QObject):
    oxenSnapshotChanged = Signal(object) # OxenStatusSnapshot
    def __init__(self):
        super().__init__()
        self._repo = None
        # Oxen's log only reaches back from HEAD, so the history seen before detaching is kept to show what lies ahead.
        self._detached_context: tuple[CommitRecord, ...] | None = None
        self._detached_origin: str | None = None

    @property
    def repo(self) -> Repo | None:
        return self._repo

    def init(self, path: Path) -> None:
        """Initialize the Oxen repository."""
        self._repo = None  # Oxen holds a database lock until the old handle is freed.
        try:
            self._repo = Repo(str(path))
            self._repo.init()
        except Exception as e:
            self._repo = None
            raise OxenInitializationError(str(path), str(e))

    def open(self, path: Path) -> None:
        """Attach to an already-initialized Oxen repository without re-initializing it."""
        self._repo = None  # Oxen holds a database lock until the old handle is freed.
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

    def add_many(self, paths: Sequence[Path]) -> None:
        """Add several paths and refresh the status snapshot once."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        try:
            for path in paths:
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
        return self.discard_many([(rel_path, letter)])[0]

    def discard_many(self, items: Sequence[tuple[str, str]]) -> list[DiscardResult]:
        """Discard several (repo-relative path, letter) changes with a single snapshot refresh."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        root = Path(self._repo.path)
        try:
            for rel_path, letter in items:
                if letter == "A":
                    self._repo.restore(str(root / rel_path), staged=True)
            deleted = [str(root / rel_path) for rel_path, letter in items if letter in ("A", "U")]
            if deleted:
                self._repo.clean(deleted, force=True)
            for rel_path, letter in items:
                if letter not in ("A", "U"):
                    self._repo.restore(str(root / rel_path))
        except Exception as e:
            raise OxenException(
                title="Oxen Discard Changes Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        self.refresh_oxen_snapshot()
        return [DiscardResult(rel_path=rel_path.replace("\\", "/"), letter=letter) for rel_path, letter in items]

    def commit(self, message: str) -> None:
        """Commit changes to the Oxen repository with a message."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        self.ensure_no_merge("committing")
        try:
            self._repo.commit(message)
        except Exception as e:
            raise OxenException(
                title="Oxen Commit Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        self.refresh_oxen_snapshot()

    def log(self) -> tuple[CommitRecord, ...]:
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

    def _untracked_files(self) -> tuple[str, ...]:
        """Untracked files; clean() reports a wholly untracked directory as one entry, so expand those."""
        result = self._repo.clean()
        root = Path(self._repo.path)
        files = [str(f) for f in result.files]
        for directory in result.dirs:
            files.extend(
                path.relative_to(root).as_posix()
                for path in sorted((root / str(directory)).rglob("*"))
                if path.is_file()
            )
        return tuple(files)

    def _read_status_parts(self) -> _StatusParts:
        status = self._repo.status()
        return _StatusParts(
            staged_added=tuple(str(p) for p in status.added_files()),
            staged_modified=tuple(str(p) for p in status.modified_files()),
            staged_removed=tuple(str(p) for p in status.removed_files()),
            unstaged_modified=tuple(str(p) for p in getattr(status, "unstaged_modified_files", lambda: ())()),
            unstaged_removed=tuple(str(p) for p in getattr(status, "unstaged_removed_files", lambda: ())()),
            untracked=self._untracked_files(),
        )

    def _read_pending_changes(self) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        """Return (added, removed, modified, untracked) paths for the open repo."""
        return self._read_status_parts().pending()

    def stage(self, rel_paths: Sequence[str]) -> None:
        """Stage repo-relative paths, including deleted files."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        root = Path(self._repo.path)
        try:
            for rel_path in rel_paths:
                target = root / rel_path
                if target.exists():
                    self._repo.add(str(target))
                else:
                    # A deleted file cannot be added; rm with staged=True records the removal without touching disk.
                    self._repo.rm(str(target), staged=True)
        except Exception as e:
            raise OxenException(title="Oxen Stage Failed", user_message=str(e), technical_details=str(e))
        self._refresh_if_committed()

    def unstage(self, rel_paths: Sequence[str]) -> None:
        """Unstage repo-relative paths; the working tree is left as it is."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        root = Path(self._repo.path)
        try:
            for rel_path in rel_paths:
                self._repo.restore(str(root / rel_path), staged=True)
        except Exception as e:
            raise OxenException(title="Oxen Unstage Failed", user_message=str(e), technical_details=str(e))
        self._refresh_if_committed()

    def stage_all(self) -> None:
        if self._repo is None:
            raise OxenRepoNotSetError()
        try:
            self._repo.add(str(self._repo.path))
        except Exception as e:
            raise OxenException(title="Oxen Stage Failed", user_message=str(e), technical_details=str(e))
        self._refresh_if_committed()

    def unstage_all(self) -> None:
        if self._repo is None:
            raise OxenRepoNotSetError()
        try:
            self._repo.restore(str(self._repo.path), staged=True)
        except Exception as e:
            raise OxenException(title="Oxen Unstage Failed", user_message=str(e), technical_details=str(e))
        self._refresh_if_committed()

    def merge_in_progress(self) -> bool:
        """True while an unresolved merge is recorded; Oxen reports no conflict through its API."""
        if self._repo is None:
            return False
        return (Path(self._repo.path) / ".oxen" / "MERGE_HEAD").exists()

    def ensure_no_merge(self, action: str) -> None:
        """Raise unless no merge is pending; a commit made mid-merge silently becomes a merge commit."""
        if self.merge_in_progress():
            raise OxenException(
                title="Oxen Merge In Progress",
                user_message=f"A merge is in progress. Abort it before {action}.",
                technical_details="MERGE_HEAD exists"
            )

    def abort_merge(self) -> None:
        """Abandon a pending merge and put the working tree back on HEAD.

        Oxen's Python API has no abort, so this removes the merge state and reverts the changes the merge
        applied. Every uncommitted change is discarded, including untracked files.
        """
        if self._repo is None:
            raise OxenRepoNotSetError()
        if not self.merge_in_progress():
            return
        root = Path(self._repo.path)
        try:
            (root / ".oxen" / "MERGE_HEAD").unlink(missing_ok=True)
            shutil.rmtree(root / ".oxen" / "merge", ignore_errors=True)
            status = self._repo.status()
            staged = [*status.added_files(), *status.modified_files(), *status.removed_files()]
            for path in staged:
                self._repo.restore(str(root / path), staged=True)
            for path in [*staged, *status.unstaged_modified_files(), *status.unstaged_removed_files()]:
                self._repo.restore(str(root / path))
            self._repo.clean(force=True)
        except Exception as e:
            raise OxenException(
                title="Oxen Abort Merge Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        self.refresh_oxen_snapshot()

    def ensure_clean(self, action: str) -> None:
        """Raise OxenException unless the working tree has no pending changes; action completes 'before ...'."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        self.ensure_no_merge(action)
        try:
            pending = self._read_pending_changes()
        except Exception as e:
            raise OxenException(
                title="Oxen Status Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        if any(pending):
            raise OxenException(
                title="Oxen Pending Changes",
                user_message=f"Commit or discard all pending changes before {action}.",
                technical_details=f"pending changes: {pending}"
            )

    def _current_branch_name(self) -> str | None:
        current = self._repo.current_branch
        return str(current.name) if current is not None else None

    def _drop_detached_branch(self, previous: str | None) -> None:
        # Oxen emulates a detached HEAD with a branch named after the commit; remove it once left.
        if previous is None or not is_commit_id_branch_name(previous) or previous == self._current_branch_name():
            return
        self._detached_context = None
        self._detached_origin = None
        try:
            self._repo.branch(previous, delete=True)
        except Exception:
            pass

    def checkout_branch(self, name: str) -> None:
        """Check out an existing branch; refuses while any file change is pending."""
        self.ensure_clean("switching branches")
        previous = self._current_branch_name()
        try:
            self._repo.checkout(name)
        except Exception as e:
            raise OxenException(
                title="Oxen Checkout Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        self._drop_detached_branch(previous)
        self.refresh_oxen_snapshot()

    def checkout_commit(self, commit_id: str) -> None:
        """Check out a commit (detached HEAD); refuses while any file change is pending."""
        self.ensure_clean("checking out a commit")
        previous = self._current_branch_name()
        was_detached = previous is not None and is_commit_id_branch_name(previous)
        context = self._detached_context if was_detached and self._detached_context else self.log()
        origin = self._detached_origin if was_detached else previous
        try:
            self._repo.checkout(commit_id)
        except Exception as e:
            # Oxen raises for a commit id but still moves HEAD onto a branch named after it.
            if self._current_branch_name() != commit_id:
                raise OxenException(
                    title="Oxen Checkout Failed",
                    user_message=str(e),
                    technical_details=str(e)
                )
        self._drop_detached_branch(previous)
        self._detached_context = context if any(commit.id == commit_id for commit in context) else None
        self._detached_origin = origin
        self.refresh_oxen_snapshot()

    def is_detached(self) -> bool:
        if self._repo is None:
            return False
        name = self._current_branch_name()
        return name is not None and is_commit_id_branch_name(name)

    def detached_origin(self) -> str | None:
        """Branch that was checked out before detaching; unknown after the app restarts."""
        return self._detached_origin if self.is_detached() else None

    def history(self) -> HistoryView:
        """Commit history for display; while detached, includes remembered commits ahead of HEAD."""
        commits = self.log()
        head_id = commits[0].id if commits else None
        detached = self.is_detached()
        context = self._detached_context
        if detached and context and any(commit.id == head_id for commit in context):
            commits = context
        return HistoryView(commits=commits, head_id=head_id, is_detached=detached)

    def modified_paths(self) -> tuple[str, ...]:
        """Staged and unstaged modified paths."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        return self._read_pending_changes()[2]

    def merge_branch(self, name: str) -> None:
        """Merge a branch into the current branch; refuses while any file change is pending."""
        self.ensure_clean("merging")
        current = self._current_branch_name()
        if current is None or is_commit_id_branch_name(current):
            raise OxenException(
                title="Oxen Merge Failed",
                user_message="Check out a branch before merging into it.",
                technical_details=f"current branch: {current!r}"
            )
        if name == current:
            raise OxenException(
                title="Oxen Merge Failed",
                user_message="A branch cannot be merged into itself.",
                technical_details=name
            )
        try:
            self._repo.merge(name)
        except Exception as e:
            raise OxenException(
                title="Oxen Merge Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        if self.merge_in_progress():
            # Oxen returns normally on conflicts and leaves a half-applied merge behind, so undo it.
            self.abort_merge()
            raise OxenException(
                title="Oxen Merge Conflicts",
                user_message=(
                    f"'{name}' cannot be merged into '{current}' because both branches changed some of the "
                    "same files. The merge was cancelled and nothing was changed."
                ),
                technical_details="merge left MERGE_HEAD; aborted"
            )
        self.refresh_oxen_snapshot()

    def is_branch_merged(self, name: str) -> bool:
        """True when the branch tip is reachable from the checked-out commit."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        branch = next((b for b in self.list_branches() if b.name == name), None)
        if branch is None:
            raise OxenException(
                title="Oxen Branch Not Found",
                user_message=f"The branch '{name}' does not exist.",
                technical_details=name
            )
        # Ids lose leading zeros in some listings, so compare them as numbers.
        reachable = {int(commit.id, 16) for commit in self.log()}
        return int(branch.commit_id, 16) in reachable

    def delete_branch(self, name: str) -> None:
        """Delete a branch; Oxen itself refuses branches that are not fully merged."""
        if self._repo is None:
            raise OxenRepoNotSetError()
        if name == PROTECTED_BRANCH:
            raise OxenException(
                title="Oxen Delete Branch Failed",
                user_message=f"The '{PROTECTED_BRANCH}' branch cannot be deleted.",
                technical_details=name
            )
        if name == self._current_branch_name():
            raise OxenException(
                title="Oxen Delete Branch Failed",
                user_message="The current branch cannot be deleted. Check out another branch first.",
                technical_details=name
            )
        try:
            self._repo.branch(name, delete=True)
        except Exception as e:
            raise OxenException(
                title="Oxen Delete Branch Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        self.refresh_oxen_snapshot()

    def create_branch(self, name: str) -> None:
        """Create a branch at the current commit and switch to it; refuses while any file change is pending."""
        name = name.strip()
        if not name or is_commit_id_branch_name(name):
            raise OxenException(
                title="Oxen Create Branch Failed",
                user_message="Enter a valid branch name.",
                technical_details=f"invalid branch name: {name!r}"
            )
        self.ensure_clean("creating a branch")
        previous = self._current_branch_name()
        try:
            self._repo.checkout(name, create=True)
        except Exception as e:
            raise OxenException(
                title="Oxen Create Branch Failed",
                user_message=str(e),
                technical_details=str(e)
            )
        self._drop_detached_branch(previous)
        self.refresh_oxen_snapshot()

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
            parts = self._read_status_parts()
            added, removed, modified, untracked = parts.pending()
            merge_in_progress = self.merge_in_progress()
            if len(added) > 0 or len(removed) > 0 or len(modified) > 0 or len(untracked) > 0 or merge_in_progress:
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
                is_repo_clean = is_repo_clean,
                merge_in_progress=merge_in_progress,
                staged=parts.staged(),
                unstaged=parts.unstaged(),
            )
            self.oxenSnapshotChanged.emit(snapshot)
        except Exception as e:
            raise OxenException(
                title="Oxen Refresh Status Failed",
                user_message=str(e),
                technical_details=str(e)
            )
