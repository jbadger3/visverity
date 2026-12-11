"""Oxen worker process and its version-1 communication contract.

Status
------
The standalone worker implements the lifecycle, read, and mutation commands
documented below, stdout isolation, and the ready handshake.
Application repository operations use OxenManager's asynchronous process
transport. This worker directly owns the native repository and
has no dependency on the manager, application services, or Qt.

Ownership and transport
-----------------------
OxenManager owns one persistent QProcess and queues requests in process mode. This child
will own the live repository handle and execute the requested Oxen API calls
one at a time. Project index export/rebuild and UI work remain in the application.

Messages are UTF-8 JSON Lines: one JSON object followed by a newline, flushed
immediately. Receivers buffer incomplete frames, including split UTF-8 bytes,
and handle multiple frames in one read. JSON strings escape embedded newlines.
Only JSON-compatible values cross the boundary, never Repo, QObject, or Path.

Stdout is reserved for protocol frames. Before importing Oxen,
the child must preserve a dedicated protocol writer and redirect native fd 1
and ordinary Python stdout to stderr. QProcess must keep its channels separate.
Stderr carries diagnostic/progress text, not authoritative operation results.
Diagnostic capture must not mirror text to protocol stdout. The parent must
continuously drain both channels.

Envelopes
---------
Startup, emitted once before accepting commands::

    {"type": "ready", "protocol_version": 1}

Request::

    {"id": 1, "action": "open", "data": {"path": "/absolute/project/path"}}
    {"id": 2, "action": "refresh", "data": {"include_history": true}}
    {"id": 3, "action": "stage", "data": {"paths": ["media/image.png"]}}

Successful terminal response::

    {"id": 1, "type": "result", "result": {}}

Failed terminal response::

    {"id": 3, "type": "error", "error": {
        "code": "repository_not_open", "title": "Repository Not Open",
        "message": "Open a repository before staging files.", "details": ""
    }}

Each example is transmitted on one physical line. All envelope fields shown
are required. IDs are positive integers (not booleans), assigned by the parent
and unique throughout the manager's lifetime, including child restarts. Data
and result are objects. Error fields are strings; details may be empty.

The parent waits for a compatible ready frame before sending requests. Every
valid accepted request produces exactly one result or error with the same ID.
Malformed JSON uses id=null; an invalid envelope echoes its ID only if valid.
Unknown actions produce unknown_action; invalid envelopes/arguments produce
invalid_request; execution failures use a stable domain code or operation_failed.
Recoverable request errors do not end the loop. A broken protocol or unexpected
child exit fails pending requests; mutations are not automatically replayed.

Action interface
----------------
Dispatch uses an explicit allowlist, not arbitrary getattr. The current
implementation supports the actions below. Unless specified, an action returns
{} and requires an open repo. Mutations never refresh status implicitly.

Repository lifecycle (no open repo required):
    init/open: {"path": absolute_path}; replace the child repository handle.
    close: {}; release the handle but leave the process running.
    A valid init/open request releases the previous handle before attempting
    the new repository. If it fails, no repository remains selected. Invalid
    request envelopes or argument types leave the current selection unchanged.

Reads:
    refresh: {"include_history": bool}; return {"snapshot": snapshot}.
        When true, also return history, branches, and detached_origin. With no
        commits these are empty history/branches and null origin. With no open
        repo the snapshot is the existing "No repo set" placeholder.
    read_oxen_snapshot: {}; return {"snapshot": snapshot}; supports no open repo.
    log: {}; return {"commits": [commit_record, ...]}.
    list_branches: {}; return {"branches": [branch_record, ...]}.
    history: {}; return {"history": history_view}.
    modified_paths: {}; return {"paths": [repo_relative_path, ...]}.
    is_detached/merge_in_progress: {}; return {"value": bool}; false without repo.
    detached_origin: {}; return {"origin": branch_name_or_null}; null without repo.
    is_branch_merged: {"name": str}; return {"value": bool}.

Mutations:
    add: {"path": absolute_path}.
    remove: {"path": absolute_path, "staged": bool}.
    stage/unstage: {"paths": [repo_relative_path, ...]}.
    stage_all/unstage_all/abort_merge: {}.
    commit: {"message": nonblank_string}; refuses while MERGE_HEAD exists.
    add/commit do not automatically refresh repository status.
    checkout_branch/create_branch/merge_branch/delete_branch: {"name": str}.
    checkout_commit: {"commit_id": str}.
    discard_changes: {"rel_path": str, "letter": str}; return {"item": discard_result}.
    discard_many: {"items": [[rel_path, letter], ...]}; return {"items": [discard_result, ...]}.
    ensure_clean/ensure_no_merge: {"action": str}; raise a domain error if unsafe.
    complete_checkout: {}; restore absent project directories reported deleted by Oxen.

User configuration:
    oxen_configured, get_current_user, and set_user_config remain synchronous
    on OxenManager, not worker actions. Worker snapshots leave current_user
    null; the manager can attach its locally configured user when publishing.

Paths for repository-local actions are relative to the open repository, not
the child's working directory. Unknown fields and incorrect argument types
are rejected. No implicit defaults are required in request data.

Result values
-------------
Records use the field names in oxen_types dataclasses. Tuples become JSON
arrays; timestamps become ISO-8601 strings with UTC offsets (or null); optional
values become null. The parent reconstructs shared dataclasses and tuples.
No-commit history is {"commits": [], "head_id": null, "is_detached": false}.
History read from an already-detached repository contains HEAD-reachable
commits only; its original branch is unknown (detached_origin is null). A worker
that performs checkout remembers history ahead of HEAD and the original branch
until leaving detached state or closing/replacing its repository.

Mutations have one terminal outcome. Follow-up refresh is a separate request,
so a refresh failure cannot relabel a successful mutation as failed. Existing
manager snapshot signals are an in-process detail, not unsolicited wire
responses. A mutation error may still mean partial changes; it is not rollback.

Lifecycle
---------
The parent serializes close/open with repository operations and associates
queued work with its project generation. It ignores obsolete read results
without sending obsolete mutations into a newly opened repository. There is
no concurrent repository execution or forced cancellation in version 1.

EOF closes the repository and exits. For normal shutdown, the parent drains
active work, closes stdin, and observes child exit while its Qt event loop is
still running. After a successful close response, the manager also closes stdin
and waits for process exit before publishing completion: Oxen's process-local
database caches can retain file locks after the Python repository is released.
Later manager requests start a fresh worker. Startup failure, protocol failure,
or a child crash must finish pending application requests exactly once. A crash during mutation has an
unknown outcome and requires inspection/recovery, not an automatic retry.
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import datetime
import json
import logging
import faulthandler
import os
from pathlib import Path, PureWindowsPath
import shutil
import sys
from typing import TYPE_CHECKING, Any, Callable, TextIO
from uuid import uuid4

from visverity.app_support.logging_runtime import JsonLogFormatter, _SafeStreamHandler

from visverity.oxen.oxen_exceptions import (
    OxenException,
    OxenInitializationError,
    OxenRepoNotSetError,
)
from visverity.oxen.oxen_types import (
    PROTECTED_BRANCH,
    BranchRecord,
    CommitRecord,
    DiscardResult,
    HistoryView,
    OxenStatusSnapshot,
    is_commit_id_branch_name,
    parse_oxen_timestamp,
)

if TYPE_CHECKING:
    from oxen import Repo

_logger = logging.getLogger(__name__)


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def _json_value(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Cannot serialize {type(value).__name__}")


class OxenProcessWorker:
    """Execute a serial JSON Lines session using child-local repository state."""

    def __init__(
        self,
        input_stream: TextIO,
        output_stream: TextIO,
        *,
        repo_factory: Callable[[str], Repo] | None = None,
    ) -> None:
        if repo_factory is None:
            from oxen import Repo

            repo_factory = Repo
        self._repo_factory = repo_factory
        self._repo: Repo | None = None
        self._detached_context: tuple[CommitRecord, ...] | None = None
        self._detached_origin: str | None = None
        self._input_stream = input_stream
        self._output_stream = output_stream
        self._handlers = {
            "init": self._init,
            "open": self._open,
            "close": self._close,
            "add": self._add,
            "commit": self._commit,
            "refresh": self._refresh,
            "read_oxen_snapshot": self._snapshot,
            "log": self._log,
            "list_branches": self._list_branches,
            "history": self._history,
            "stage": self._stage,
            "unstage": self._unstage,
            "stage_all": self._stage_all,
            "unstage_all": self._unstage_all,
            "discard_changes": self._discard_changes,
            "discard_many": self._discard_many,
            "remove": self._remove,
            "modified_paths": self._modified_paths,
            "checkout_branch": self._checkout_branch,
            "checkout_commit": self._checkout_commit,
            "create_branch": self._create_branch,
            "delete_branch": self._delete_branch,
            "merge_branch": self._merge_branch,
            "abort_merge": self._abort_merge,
            "merge_in_progress": self._merge_in_progress,
            "ensure_clean": self._ensure_clean,
            "ensure_no_merge": self._ensure_no_merge,
            "complete_checkout": self._complete_checkout,
            "is_detached": self._is_detached,
            "detached_origin": self._origin,
            "is_branch_merged": self._is_branch_merged,
        }

    def send_response(self, response: dict[str, Any]) -> None:
        message = json.dumps(
            response, default=_json_value, ensure_ascii=False, allow_nan=False
        )
        self._output_stream.write(message + "\n")
        self._output_stream.flush()

    def send_error(
        self,
        request_id: int | None,
        code: str,
        message: str,
        *,
        title: str = "Invalid Request",
        details: str = "",
    ) -> None:
        self.send_response(
            {
                "id": request_id,
                "type": "error",
                "error": {
                    "code": code,
                    "title": title,
                    "message": message,
                    "details": details,
                },
            }
        )

    def handle_request(self, request: Any) -> None:
        request_id = request.get("id") if isinstance(request, dict) else None
        if type(request_id) is not int or request_id <= 0:
            request_id = None
        if (
            not isinstance(request, dict)
            or set(request) != {"id", "action", "data"}
            or request_id is None
            or not isinstance(request["action"], str)
            or not request["action"]
            or not isinstance(request["data"], dict)
        ):
            self.send_error(
                request_id,
                "invalid_request",
                "Expected a positive integer id, string action, and object data.",
            )
            return

        action, data = request["action"], request["data"]
        handler = self._handlers.get(action)
        if handler is None:
            self.send_error(
                request_id, "unknown_action", f"Unsupported action: {action}"
            )
            return
        try:
            self._validate_data(action, data)
        except ValueError as exc:
            self.send_error(request_id, "invalid_request", str(exc))
            return

        try:
            result = handler(data)
            response = {"id": request_id, "type": "result", "result": result}
        except OxenException as exc:
            code = "operation_failed"
            if isinstance(exc, OxenInitializationError):
                code = "repository_initialization_failed"
            elif isinstance(exc, OxenRepoNotSetError):
                code = "repository_not_open"
            self.send_error(
                request_id,
                code,
                exc.user_message,
                title=exc.title,
                details=exc.technical_details,
            )
            return
        except Exception as exc:
            _logger.exception(
                "Oxen operation failed",
                extra={"fields": {"request_id": request_id, "action": action}},
            )
            self.send_error(
                request_id,
                "operation_failed",
                str(exc),
                title="Oxen Operation Failed",
                details=type(exc).__name__,
            )
            return
        try:
            self.send_response(response)
        except (TypeError, ValueError) as exc:
            self.send_error(
                request_id,
                "operation_failed",
                str(exc),
                title="Oxen Response Failed",
                details=type(exc).__name__,
            )

    @staticmethod
    def _validate_data(action: str, data: dict[str, Any]) -> None:
        fields = {
            "init": {"path"},
            "open": {"path"},
            "close": set(),
            "add": {"path"},
            "commit": {"message"},
            "refresh": {"include_history"},
            "read_oxen_snapshot": set(),
            "log": set(),
            "list_branches": set(),
            "history": set(),
            "stage": {"paths"},
            "unstage": {"paths"},
            "stage_all": set(),
            "unstage_all": set(),
            "discard_changes": {"rel_path", "letter"},
            "discard_many": {"items"},
            "remove": {"path", "staged"},
            "modified_paths": set(),
            "checkout_branch": {"name"},
            "checkout_commit": {"commit_id"},
            "create_branch": {"name"},
            "delete_branch": {"name"},
            "merge_branch": {"name"},
            "abort_merge": set(),
            "merge_in_progress": set(),
            "ensure_clean": {"action"},
            "ensure_no_merge": {"action"},
            "complete_checkout": set(),
            "is_detached": set(),
            "detached_origin": set(),
            "is_branch_merged": {"name"},
        }
        if set(data) != fields[action]:
            raise ValueError(f"Unexpected or missing arguments for {action}.")
        if action in ("init", "open", "add", "remove"):
            path = data["path"]
            if (
                not isinstance(path, str)
                or not path
                or "\0" in path
                or not Path(path).is_absolute()
            ):
                raise ValueError("path must be an absolute path string.")
            if action == "remove" and type(data["staged"]) is not bool:
                raise ValueError("staged must be a boolean.")
        elif action == "commit":
            message = data["message"]
            if not isinstance(message, str) or not message.strip() or "\0" in message:
                raise ValueError(
                    "message must be a nonblank string without null characters."
                )
        elif action == "refresh" and type(data["include_history"]) is not bool:
            raise ValueError("include_history must be a boolean.")
        elif action in ("stage", "unstage"):
            if not isinstance(data["paths"], list):
                raise ValueError("paths must be an array of repository-relative paths.")
            for path in data["paths"]:
                OxenProcessWorker._validate_relative_path(path)
        elif action in ("discard_changes", "discard_many"):
            items = (
                [[data["rel_path"], data["letter"]]]
                if action == "discard_changes"
                else data["items"]
            )
            if not isinstance(items, list):
                raise ValueError("items must be an array of [path, letter] pairs.")
            for item in items:
                if (
                    not isinstance(item, list)
                    or len(item) != 2
                    or item[1] not in ("A", "U", "M", "D")
                ):
                    raise ValueError(
                        "Discard items require a path and an A/U/M/D change letter."
                    )
                OxenProcessWorker._validate_relative_path(item[0])
        elif action in (
            "checkout_branch",
            "create_branch",
            "delete_branch",
            "merge_branch",
            "is_branch_merged",
        ):
            name = data["name"]
            if not isinstance(name, str) or not name.strip() or "\0" in name:
                raise ValueError(
                    "name must be a nonblank string without null characters."
                )
            if action == "create_branch" and is_commit_id_branch_name(name.strip()):
                raise ValueError("A branch name cannot be a commit ID.")
        elif action == "checkout_commit":
            if not isinstance(data["commit_id"], str) or not is_commit_id_branch_name(
                data["commit_id"]
            ):
                raise ValueError("commit_id must be an Oxen hexadecimal commit ID.")
        elif action in ("ensure_clean", "ensure_no_merge"):
            if (
                not isinstance(data["action"], str)
                or not data["action"].strip()
                or "\0" in data["action"]
            ):
                raise ValueError(
                    "action must be a nonblank string without null characters."
                )

    @staticmethod
    def _validate_relative_path(path: Any) -> None:
        if not isinstance(path, str) or not path or "\0" in path:
            raise ValueError("Expected a nonempty repository-relative path string.")
        normalized = path.replace("\\", "/")
        parts = Path(normalized).parts
        if (
            Path(normalized).is_absolute()
            or PureWindowsPath(normalized).drive
            or not parts
            or ".." in parts
            or parts[0].lower() == ".oxen"
        ):
            raise ValueError(
                "Paths must stay inside the repository and outside .oxen metadata."
            )

    def _require_repo(self) -> Repo:
        if self._repo is None:
            raise OxenRepoNotSetError()
        return self._repo

    def _release_repo(self) -> None:
        self._repo = None
        self._detached_context = None
        self._detached_origin = None

    def _relative_targets(self, paths: list[str]) -> list[Path]:
        root = Path(self._require_repo().path).resolve()
        for path in paths:
            self._validate_relative_path(path)
        targets = [root / path.replace("\\", "/") for path in paths]
        for target in targets:
            resolved = target.resolve()
            if (
                not resolved.is_relative_to(root)
                or resolved == root
                or resolved == root / ".oxen"
                or (root / ".oxen") in resolved.parents
            ):
                raise OxenException(
                    title="Invalid Repository Path",
                    user_message=f"Unsafe repository path: {target}",
                    technical_details="Path resolves outside the working tree or into repository metadata.",
                )
        return targets

    def _init(self, data: dict[str, Any]) -> dict[str, Any]:
        path = Path(data["path"])
        self._release_repo()
        try:
            self._repo = self._repo_factory(str(path))
            self._repo.init()
        except Exception as exc:
            self._repo = None
            raise OxenInitializationError(str(path), str(exc)) from exc
        return {}

    def _open(self, data: dict[str, Any]) -> dict[str, Any]:
        path = Path(data["path"])
        self._release_repo()
        if not (path / ".oxen").is_dir():
            raise OxenInitializationError(
                str(path), "The path is not an initialized Oxen repository."
            )
        try:
            self._repo = self._repo_factory(str(path))
        except Exception as exc:
            raise OxenInitializationError(str(path), str(exc)) from exc
        return {}

    def _close(self, data: dict[str, Any]) -> dict[str, Any]:
        self._release_repo()
        return {}

    def _add(self, data: dict[str, Any]) -> dict[str, Any]:
        if self._repo is None:
            raise OxenRepoNotSetError()
        try:
            self._repo.add(data["path"])
        except Exception as exc:
            raise OxenException(
                title="Oxen Add Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        return {}

    def _commit(self, data: dict[str, Any]) -> dict[str, Any]:
        if self._repo is None:
            raise OxenRepoNotSetError()
        self._ensure_no_merge_action("committing")
        try:
            self._repo.commit(data["message"])
        except Exception as exc:
            raise OxenException(
                title="Oxen Commit Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        return {}

    def _stage(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        targets = self._relative_targets(data["paths"])
        try:
            for target in targets:
                if target.exists():
                    repo.add(str(target))
                else:
                    repo.rm(str(target), staged=True)
        except Exception as exc:
            raise OxenException(
                title="Oxen Stage Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        return {}

    def _unstage(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        targets = self._relative_targets(data["paths"])
        try:
            for target in targets:
                repo.restore(str(target), staged=True)
        except Exception as exc:
            raise OxenException(
                title="Oxen Unstage Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        return {}

    def _stage_all(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        try:
            repo.add(str(repo.path))
        except Exception as exc:
            raise OxenException(
                title="Oxen Stage Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        return {}

    def _unstage_all(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        try:
            repo.restore(str(repo.path), staged=True)
        except Exception as exc:
            raise OxenException(
                title="Oxen Unstage Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        return {}

    def _discard_items(self, items: list[list[str]]) -> list[DiscardResult]:
        repo = self._require_repo()
        targets = self._relative_targets([item[0] for item in items])
        try:
            for target, (_, letter) in zip(targets, items):
                if letter == "A":
                    repo.restore(str(target), staged=True)
            deleted = [
                str(target)
                for target, (_, letter) in zip(targets, items)
                if letter in ("A", "U")
            ]
            if deleted:
                repo.clean(deleted, force=True)
            for target, (_, letter) in zip(targets, items):
                if letter not in ("A", "U"):
                    repo.restore(str(target))
        except Exception as exc:
            raise OxenException(
                title="Oxen Discard Changes Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        return [
            DiscardResult(rel_path=path.replace("\\", "/"), letter=letter)
            for path, letter in items
        ]

    def _discard_changes(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"item": self._discard_items([[data["rel_path"], data["letter"]]])[0]}

    def _discard_many(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"items": self._discard_items(data["items"])}

    def _remove(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        root = Path(repo.path).resolve()
        target = self._relative_targets(
            [Path(data["path"]).relative_to(root).as_posix()]
        )[0]
        try:
            if data["staged"]:
                repo.rm(str(target), staged=True)
            elif target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink(missing_ok=True)
        except Exception as exc:
            raise OxenException(
                title="Oxen Remove Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        return {}

    def _modified_paths(self, data: dict[str, Any]) -> dict[str, Any]:
        self._require_repo()
        return {"paths": self._read_snapshot().modified}

    def _has_merge(self) -> bool:
        return (
            self._repo is not None
            and (Path(self._repo.path) / ".oxen" / "MERGE_HEAD").exists()
        )

    def _ensure_no_merge_action(self, action: str) -> None:
        if self._has_merge():
            raise OxenException(
                title="Oxen Merge In Progress",
                user_message=f"A merge is in progress. Abort it before {action}.",
                technical_details="MERGE_HEAD exists",
            )

    def _ensure_clean_action(self, action: str) -> None:
        self._require_repo()
        self._ensure_no_merge_action(action)
        snapshot = self._read_snapshot()
        if not snapshot.is_repo_clean:
            raise OxenException(
                title="Oxen Pending Changes",
                user_message=f"Commit or discard all pending changes before {action}.",
                technical_details=f"staged={snapshot.staged}, unstaged={snapshot.unstaged}",
            )

    def _ensure_clean(self, data: dict[str, Any]) -> dict[str, Any]:
        self._ensure_clean_action(data["action"])
        return {}

    def _ensure_no_merge(self, data: dict[str, Any]) -> dict[str, Any]:
        self._ensure_no_merge_action(data["action"])
        return {}

    def _complete_checkout(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        root = Path(repo.path)
        removed = {
            str(path).replace("\\", "/").rstrip("/")
            for path in repo.status().unstaged_removed_files()
        }
        for name in ("media", "annotations"):
            directory = root / name
            if (
                name in removed
                and not directory.exists()
                and not directory.is_symlink()
            ):
                repo.restore(str(directory))
        return {}

    def _merge_in_progress(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"value": self._has_merge()}

    def _current_branch_name(self) -> str | None:
        current = self._require_repo().current_branch
        return str(current.name) if current is not None else None

    def _detached(self) -> bool:
        name = self._current_branch_name() if self._repo is not None else None
        return name is not None and is_commit_id_branch_name(name)

    def _is_detached(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"value": self._detached()}

    def _origin(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"origin": self._detached_origin if self._detached() else None}

    def _drop_detached_branch(self, previous: str | None) -> None:
        if (
            previous is None
            or not is_commit_id_branch_name(previous)
            or previous == self._current_branch_name()
        ):
            return
        self._detached_context = None
        self._detached_origin = None
        try:
            self._require_repo().branch(previous, delete=True)
        except Exception:
            pass

    def _checkout_branch(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        self._ensure_clean_action("switching branches")
        previous = self._current_branch_name()
        try:
            repo.checkout(data["name"])
        except Exception as exc:
            raise OxenException(
                title="Oxen Checkout Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        self._drop_detached_branch(previous)
        return {}

    def _checkout_commit(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        self._ensure_clean_action("checking out a commit")
        commit_id = data["commit_id"]
        previous = self._current_branch_name()
        was_detached = previous is not None and is_commit_id_branch_name(previous)
        context = (
            self._detached_context
            if was_detached and self._detached_context
            else self._read_log()
        )
        origin = self._detached_origin if was_detached else previous
        try:
            repo.checkout(commit_id)
        except Exception as exc:
            if self._current_branch_name() != commit_id:
                raise OxenException(
                    title="Oxen Checkout Failed",
                    user_message=str(exc),
                    technical_details=str(exc),
                ) from exc
        self._drop_detached_branch(previous)
        self._detached_context = (
            context if any(commit.id == commit_id for commit in context) else None
        )
        self._detached_origin = origin
        return {}

    def _create_branch(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        self._ensure_clean_action("creating a branch")
        previous = self._current_branch_name()
        try:
            repo.checkout(data["name"].strip(), create=True)
        except Exception as exc:
            raise OxenException(
                title="Oxen Create Branch Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        self._drop_detached_branch(previous)
        return {}

    def _delete_branch(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        name = data["name"]
        if name == PROTECTED_BRANCH or name == self._current_branch_name():
            raise OxenException(
                title="Oxen Delete Branch Failed",
                user_message="The main or current branch cannot be deleted.",
                technical_details=name,
            )
        try:
            repo.branch(name, delete=True)
        except Exception as exc:
            raise OxenException(
                title="Oxen Delete Branch Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        return {}

    def _is_branch_merged(self, data: dict[str, Any]) -> dict[str, Any]:
        branch = next(
            (branch for branch in self._read_branches() if branch.name == data["name"]),
            None,
        )
        if branch is None:
            raise OxenException(
                title="Oxen Branch Not Found",
                user_message=f"The branch '{data['name']}' does not exist.",
                technical_details=data["name"],
            )
        return {
            "value": int(branch.commit_id, 16)
            in {int(commit.id, 16) for commit in self._read_log()}
        }

    def _merge_branch(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        self._ensure_clean_action("merging")
        current = self._current_branch_name()
        name = data["name"]
        if current is None or is_commit_id_branch_name(current) or name == current:
            raise OxenException(
                title="Oxen Merge Failed",
                user_message="Check out a branch and select a different branch to merge.",
                technical_details=f"current={current}, source={name}",
            )
        try:
            repo.merge(name)
        except Exception as exc:
            raise OxenException(
                title="Oxen Merge Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        if self._has_merge():
            self._abort_merge({})
            raise OxenException(
                title="Oxen Merge Conflicts",
                user_message=f"'{name}' could not be merged into '{current}' because of conflicts. The merge was cancelled.",
                technical_details="merge left MERGE_HEAD; aborted",
            )
        return {}

    def _abort_merge(self, data: dict[str, Any]) -> dict[str, Any]:
        repo = self._require_repo()
        if not self._has_merge():
            return {}
        root = Path(repo.path)
        try:
            (root / ".oxen" / "MERGE_HEAD").unlink(missing_ok=True)
            shutil.rmtree(root / ".oxen" / "merge", ignore_errors=True)
            status = repo.status()
            staged = [
                *status.added_files(),
                *status.modified_files(),
                *status.removed_files(),
            ]
            for path in staged:
                repo.restore(str(root / path), staged=True)
            for path in [
                *staged,
                *status.unstaged_modified_files(),
                *status.unstaged_removed_files(),
            ]:
                repo.restore(str(root / path))
            repo.clean(force=True)
        except Exception as exc:
            raise OxenException(
                title="Oxen Abort Merge Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc
        return {}

    def _read_snapshot(self) -> OxenStatusSnapshot:
        repo = self._repo
        if repo is None:
            return OxenStatusSnapshot(branch_name="No repo set")
        try:
            current = repo.current_branch
            branch_name = str(current.name) if current is not None else "No commits"
            status = repo.status()
            staged = tuple(
                (str(path), letter)
                for paths, letter in (
                    (status.added_files(), "A"),
                    (status.modified_files(), "M"),
                    (status.removed_files(), "D"),
                )
                for path in paths
            )
            untracked_result = repo.clean()
            root = Path(repo.path)
            untracked = [str(path) for path in untracked_result.files]
            for directory in untracked_result.dirs:
                untracked.extend(
                    path.relative_to(root).as_posix()
                    for path in sorted((root / str(directory)).rglob("*"))
                    if path.is_file()
                )
            unstaged = tuple(
                (str(path), letter)
                for paths, letter in (
                    (getattr(status, "unstaged_modified_files", lambda: ())(), "M"),
                    (getattr(status, "unstaged_removed_files", lambda: ())(), "D"),
                    (untracked, "U"),
                )
                for path in paths
            )
            added = tuple(path for path, letter in staged if letter == "A")
            removed = tuple(
                dict.fromkeys(
                    path for path, letter in (*staged, *unstaged) if letter == "D"
                )
            )
            modified = tuple(
                dict.fromkeys(
                    path for path, letter in (*staged, *unstaged) if letter == "M"
                )
            )
            merge_in_progress = (root / ".oxen" / "MERGE_HEAD").exists()
            return OxenStatusSnapshot(
                branch_name=branch_name,
                commit_id=str(current.commit_id) if current is not None else "",
                is_detached=current is not None
                and is_commit_id_branch_name(branch_name),
                branches=tuple(
                    (str(branch.name), str(branch.commit_id))
                    for branch in repo.branches()
                )
                if current is not None
                else (),
                added=added,
                removed=removed,
                modified=modified,
                untracked=tuple(untracked),
                staged=staged,
                unstaged=unstaged,
                merge_in_progress=merge_in_progress,
                is_repo_clean=not (staged or unstaged or merge_in_progress),
            )
        except Exception as exc:
            raise OxenException(
                title="Oxen Refresh Status Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc

    def _snapshot(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"snapshot": self._read_snapshot()}

    def _refresh(self, data: dict[str, Any]) -> dict[str, Any]:
        snapshot = self._read_snapshot()
        result: dict[str, Any] = {"snapshot": snapshot}
        if data["include_history"]:
            if not snapshot.commit_id:
                result.update(
                    history=HistoryView((), None, False),
                    branches=(),
                    detached_origin=None,
                )
            else:
                result.update(
                    history=self._read_history(),
                    branches=self._read_branches(),
                    detached_origin=self._detached_origin if self._detached() else None,
                )
        return result

    def _read_log(self) -> tuple[CommitRecord, ...]:
        repo = self._repo
        if repo is None:
            raise OxenRepoNotSetError()
        try:
            if repo.current_branch is None:
                return ()
            return tuple(
                CommitRecord(
                    id=str(commit.id),
                    parent_ids=tuple(str(parent) for parent in commit.parent_ids),
                    message=str(commit.message),
                    author=str(commit.author),
                    email=str(commit.email),
                    timestamp=parse_oxen_timestamp(commit.timestamp),
                )
                for commit in repo.log()
            )
        except Exception as exc:
            raise OxenException(
                title="Oxen Log Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc

    def _log(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"commits": self._read_log()}

    def _read_branches(self) -> tuple[BranchRecord, ...]:
        repo = self._repo
        if repo is None:
            raise OxenRepoNotSetError()
        try:
            current = repo.current_branch
            if current is None:
                return ()
            return tuple(
                BranchRecord(
                    name=str(branch.name),
                    commit_id=str(branch.commit_id),
                    is_current=str(branch.name) == str(current.name),
                )
                for branch in repo.branches()
                if not is_commit_id_branch_name(str(branch.name))
            )
        except Exception as exc:
            raise OxenException(
                title="Oxen List Branches Failed",
                user_message=str(exc),
                technical_details=str(exc),
            ) from exc

    def _list_branches(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"branches": self._read_branches()}

    def _read_history(self) -> HistoryView:
        repo = self._repo
        if repo is None:
            raise OxenRepoNotSetError()
        commits = self._read_log()
        current = repo.current_branch
        head_id = commits[0].id if commits else None
        detached = current is not None and is_commit_id_branch_name(str(current.name))
        if (
            detached
            and self._detached_context
            and any(commit.id == head_id for commit in self._detached_context)
        ):
            commits = self._detached_context
        return HistoryView(
            commits=commits,
            head_id=head_id,
            is_detached=detached,
        )

    def _history(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"history": self._read_history()}

    def run(self) -> None:
        try:
            self.send_response({"type": "ready", "protocol_version": 1})
            for line in self._input_stream:
                try:
                    request = json.loads(line, parse_constant=_reject_json_constant)
                except ValueError as exc:
                    self.send_error(None, "invalid_request", str(exc))
                    continue
                self.handle_request(request)
        finally:
            self._release_repo()


def main() -> int:
    sys.stdout.flush()
    sys.stderr.flush()
    # grab handles to stdin and stdout
    with (
        os.fdopen(
            os.dup(sys.stdout.fileno()), "w", encoding="utf-8", newline="\n"
        ) as output_stream,
        os.fdopen(
            os.dup(sys.stdin.fileno()), "r", encoding="utf-8", errors="strict"
        ) as input_stream,
    ):
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        sys.stdout = sys.stderr

        handler = _SafeStreamHandler(sys.stderr)
        handler.setFormatter(JsonLogFormatter(uuid4().hex))
        logger = logging.getLogger("visverity")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        logger.addHandler(handler)
        faulthandler.enable(file=sys.stderr, all_threads=True)
        worker = OxenProcessWorker(input_stream, output_stream)
        try:
            worker.run()
        except BrokenPipeError:
            return 1
        except Exception:
            _logger.exception("Oxen worker terminated unexpectedly")
            return 1
        finally:
            logger.removeHandler(handler)
            handler.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
