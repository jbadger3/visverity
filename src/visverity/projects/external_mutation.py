"""Process-safe project mutation locks and asynchronous external leases."""

import errno
import os
from pathlib import Path
from threading import Lock
from typing import BinaryIO

if os.name == "nt":
    import msvcrt
else:
    import fcntl

_guard = Lock()
_leases: dict[Path, object] = {}
_locks: dict[Path, tuple[BinaryIO, int]] = {}
PROJECT_LOCK_FILENAME = ".visverity-annotation.lock"


class ExternalMutationInProgress(RuntimeError):
    """The project is being changed by an external operation."""


def _lock_file(stream: BinaryIO, key: Path) -> None:
    try:
        if os.name == "nt":
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) or getattr(
            exc, "winerror", None
        ) in (33, 36):
            raise ExternalMutationInProgress(
                f"Project is being modified by another process: {key}"
            ) from exc
        raise


def _acquire_project_lock(key: Path) -> None:
    entry = _locks.get(key)
    if entry is not None:
        stream, count = entry
        _locks[key] = (stream, count + 1)
        return
    stream = (key / PROJECT_LOCK_FILENAME).open("a+b")
    try:
        _lock_file(stream, key)
        _locks[key] = (stream, 1)
    except BaseException:
        stream.close()
        raise


def _release_project_lock(key: Path) -> None:
    entry = _locks.get(key)
    if entry is None:
        raise RuntimeError(f"Project lock is not held: {key}")
    stream, count = entry
    if count > 1:
        _locks[key] = (stream, count - 1)
    else:
        del _locks[key]
        stream.close()


def acquire_project_lock(path: Path) -> None:
    """Acquire a nonblocking, process-reentrant lock for a project.

    Every successful acquisition must be paired with ``release_project_lock``.
    The stable lock file must not be deleted, even after release.
    """
    key = path.resolve()
    with _guard:
        _acquire_project_lock(key)


def release_project_lock(path: Path) -> None:
    """Release one acquisition of the project lock."""
    key = path.resolve()
    with _guard:
        _release_project_lock(key)


def _after_fork_in_child() -> None:
    # Closing inherited descriptors (without unlocking) preserves parent locks.
    global _guard, _locks, _leases
    for stream, _ in _locks.values():
        stream.close()
    _guard = Lock()
    _locks = {}
    _leases = {}


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork_in_child)


def check_external_mutation(path: Path) -> None:
    """Raise if an external operation currently holds the project lease."""
    key = path.resolve()
    with _guard:
        if key in _leases:
            raise ExternalMutationInProgress(
                f"Project is being modified by an external operation: {key}"
            )


class ExternalMutationLease:
    """Own a nonblocking project lock and lease across asynchronous callbacks.

    Begin while holding the project's annotation mutation lock. Ordinary project
    operations must check the lease both before and after acquiring that lock.
    """

    def __init__(self, path: Path) -> None:
        self._key = path.resolve()
        self._token = object()

    def begin(self) -> None:
        """Acquire the lease, or fail immediately if another operation owns it."""
        with _guard:
            if self._key in _leases:
                raise ExternalMutationInProgress(
                    f"Project is being modified by an external operation: {self._key}"
                )
            _acquire_project_lock(self._key)
            try:
                _leases[self._key] = self._token
            except BaseException:
                _release_project_lock(self._key)
                raise

    def end(self) -> None:
        """Release this lease if it is still owned by this instance."""
        with _guard:
            if _leases.get(self._key) is self._token:
                del _leases[self._key]
                _release_project_lock(self._key)
