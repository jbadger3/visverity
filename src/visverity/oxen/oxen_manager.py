"""Oxen operations and manager-owned asynchronous worker communication.

submit_request() is the process API: it returns an ID immediately and reports
typed result/error objects through requestFinished/requestFailed. Repository
execution is exclusively owned by the child process. Local user
configuration remains synchronous.
"""

from collections import deque
import codecs
import json
import logging
from pathlib import Path
import getpass

from dataclasses import replace
from typing import Callable, Sequence

import oxen
from oxen.user import config_user, current_user
from PySide6.QtCore import QObject, QProcess, QThread, QTimer, Signal

from visverity.oxen.oxen_exceptions import OxenException, OxenNoUserConfiguredError
from visverity.app_support.logging_runtime import sanitize_text
from visverity.app_support.worker_launch import build_worker_launch_config
from visverity.oxen.oxen_types import (
    PROTECTED_BRANCH as PROTECTED_BRANCH,
    BranchRecord as BranchRecord,
    CommitRecord as CommitRecord,
    DiscardResult as DiscardResult,
    HistoryView as HistoryView,
    OxenStatusSnapshot as OxenStatusSnapshot,
    OxenUser as OxenUser,
    is_commit_id_branch_name as is_commit_id_branch_name,
    parse_oxen_timestamp as parse_oxen_timestamp,
    commit_from_dict,
    history_from_dict,
    snapshot_from_dict,
)


_logger = logging.getLogger(__name__)


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


class OxenManager(QObject):
    """Own repository operations and publish snapshots to application consumers."""

    oxenSnapshotChanged = Signal(object)
    requestFinished = Signal(int, str, object)
    requestFailed = Signal(int, str, object)
    outputReceived = Signal(str)
    workerReady = Signal()
    workerStopped = Signal()
    workerFailed = Signal(object)
    busyChanged = Signal(bool)

    def __init__(self, *, worker_command: tuple[str, Sequence[str]] | None = None):
        super().__init__()
        self._active_repo_path: Path | None = None
        self._repository_ready = False
        self.last_refresh: dict = {}
        self._worker_command = worker_command
        self._process: QProcess | None = None
        self._process_ended = True
        self._worker_ready = False
        self._stopping = False
        self._faulted = False
        self._stdout_buffer = bytearray()
        self._stderr_decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._request_queue: deque[tuple[int, str, dict]] = deque()
        self._active_request: tuple[int, str, dict] | None = None
        self._retiring_result: dict | None = None
        self._next_request_id = 0
        self._busy = False
        self._request_callbacks: dict[
            int,
            tuple[
                Callable[[dict], None],
                Callable[[str], None],
                Callable[[str], None] | None,
            ],
        ] = {}
        self.requestFinished.connect(self._request_succeeded)
        self.requestFailed.connect(self._request_failed)
        self.outputReceived.connect(self._request_output)
        self._startup_timer = QTimer(self)
        self._startup_timer.setSingleShot(True)
        self._startup_timer.setInterval(15000)
        self._startup_timer.timeout.connect(
            lambda: self._fail_worker(
                "Worker startup timed out.", "worker_startup_failed"
            )
        )

    @property
    def active_repo_path(self) -> Path | None:
        """Last successfully selected repository, retained if the worker fails."""
        return self._active_repo_path

    @property
    def worker_ready(self) -> bool:
        return self._worker_ready

    @property
    def worker_running(self) -> bool:
        return not self._process_ended

    @property
    def busy(self) -> bool:
        return self._busy

    def _check_owner_thread(self) -> None:
        if QThread.currentThread() != self.thread():
            raise RuntimeError(
                "Oxen process communication must run on the manager's Qt thread."
            )

    def start_worker(self) -> None:
        """Start the child without blocking; workerReady follows its ready frame."""
        self._check_owner_thread()
        if self._process is not None and not self._process_ended:
            if self._stopping or self._faulted:
                raise RuntimeError(
                    "Wait for the previous worker to exit before starting another."
                )
            return
        if self._worker_command is None:
            executable, arguments, environment = build_worker_launch_config(
                "visverity.oxen.oxen_process_worker"
            )
        else:
            executable, arguments = self._worker_command
            environment = None
        if self._process is not None:
            self._process.deleteLater()
        process = QProcess(self)
        self._process = process
        self._process_ended = False
        self._repository_ready = False
        self._worker_ready = False
        self._faulted = False
        self._stopping = False
        self._stdout_buffer.clear()
        self._stderr_decoder.reset()
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        if environment is not None:
            process.setProcessEnvironment(environment)
        process.readyReadStandardOutput.connect(self._read_worker_stdout)
        process.readyReadStandardError.connect(self._read_worker_stderr)
        process.errorOccurred.connect(self._worker_error)
        process.finished.connect(self._worker_finished)
        self._startup_timer.start()
        QTimer.singleShot(0, lambda: process.start(executable, list(arguments)))

    def submit_request(self, action: str, data: dict | None = None) -> int:
        """Queue one JSON request; completion is always delivered asynchronously.

        Requests already in flight or queued when the child fails are failed,
        never replayed. A restarted child has no repository selected: recovery
        must explicitly reopen active_repo_path before resubmitting safe reads.
        """
        self._check_owner_thread()
        if not isinstance(action, str) or not action:
            raise ValueError("action must be a nonempty string.")
        if data is not None and not isinstance(data, dict):
            raise ValueError("data must be an object.")
        payload = json.loads(json.dumps({} if data is None else data, allow_nan=False))
        self.start_worker()
        self._next_request_id += 1
        request_id = self._next_request_id
        self._request_queue.append((request_id, action, payload))
        self._update_busy()
        QTimer.singleShot(0, self._dispatch_request)
        return request_id

    def stop_worker(self) -> None:
        """Drain accepted requests, then close stdin and observe workerStopped."""
        self._check_owner_thread()
        self._stopping = True
        self._dispatch_request()

    def request(
        self,
        action: str,
        data: dict | None = None,
        *,
        on_finished: Callable[[dict], None],
        on_failed: Callable[[str], None],
        on_output: Callable[[str], None] | None = None,
    ) -> int | None:
        """Submit with per-request callbacks, keeping correlation inside the manager.

        Submission errors use on_failed and return None. Accepted requests return
        their ID and complete asynchronously. The existing signals still carry
        every result and structured error for observers and recovery handling.
        """
        self._check_owner_thread()
        try:
            request_id = self.submit_request(action, data)
        except Exception as exc:
            on_failed(str(exc))
            return None
        self._request_callbacks[request_id] = (on_finished, on_failed, on_output)
        return request_id

    def _request_succeeded(self, request_id: int, action: str, payload: dict) -> None:
        callbacks = self._request_callbacks.pop(request_id, None)
        if callbacks is not None:
            on_finished, on_failed, on_output = callbacks
            try:
                on_finished(payload)
            except Exception as exc:
                on_failed(str(exc))

    def _request_failed(self, request_id: int, action: str, error: dict) -> None:
        callbacks = self._request_callbacks.pop(request_id, None)
        if callbacks is not None:
            message = error["message"]
            if error.get("details") and error["details"] != message:
                message += f"\n{error['details']}"
            callbacks[1](message)

    def _request_output(self, text: str) -> None:
        if self._active_request is not None:
            callbacks = self._request_callbacks.get(self._active_request[0])
            if callbacks is not None and callbacks[2] is not None:
                callbacks[2](text)

    def _update_busy(self) -> None:
        busy = self._active_request is not None or bool(self._request_queue)
        if busy != self._busy:
            self._busy = busy
            self.busyChanged.emit(busy)

    def _dispatch_request(self) -> None:
        process = self._process
        if (
            process is None
            or self._faulted
            or not self._worker_ready
            or self._active_request is not None
        ):
            return
        if not self._request_queue:
            if self._stopping:
                process.closeWriteChannel()
            return
        self._active_request = self._request_queue.popleft()
        request_id, action, data = self._active_request
        _logger.info(
            "Oxen request started",
            extra={"fields": {"request_id": request_id, "action": action}},
        )
        message = json.dumps(
            {"id": request_id, "action": action, "data": data},
            ensure_ascii=False,
            allow_nan=False,
        )
        if process.write((message + "\n").encode("utf-8")) < 0:
            self._fail_worker("Could not write to the worker.")

    def _read_worker_stdout(self) -> None:
        if self.sender() is not None and self.sender() is not self._process:
            return
        if self._process is None:
            return
        self._read_worker_stderr()
        self._stdout_buffer.extend(self._process.readAllStandardOutput().data())
        while b"\n" in self._stdout_buffer and not self._faulted:
            line, _, remaining = self._stdout_buffer.partition(b"\n")
            self._stdout_buffer[:] = remaining
            try:
                frame = json.loads(
                    line.decode("utf-8"), parse_constant=_reject_json_constant
                )
                self._accept_worker_frame(frame)
            except (ValueError, TypeError, KeyError) as exc:
                self._fail_worker(
                    f"Invalid worker response: {exc}", "worker_protocol_error"
                )

    def _accept_worker_frame(self, frame: object) -> None:
        if not isinstance(frame, dict):
            raise ValueError("Expected an object.")
        if not self._worker_ready:
            if (
                frame != {"type": "ready", "protocol_version": 1}
                or type(frame.get("protocol_version")) is not int
            ):
                raise ValueError("Expected a version-1 ready message.")
            self._startup_timer.stop()
            self._worker_ready = True
            self.workerReady.emit()
            QTimer.singleShot(0, self._dispatch_request)
            return
        request = self._active_request
        if (
            request is None
            or type(frame.get("id")) is not int
            or frame["id"] != request[0]
        ):
            raise ValueError("Unexpected response ID.")
        request_id, action, data = request
        response_type = frame.get("type")
        decoded_result: dict = {}
        if response_type == "result":
            if set(frame) != {"id", "type", "result"} or not isinstance(
                frame["result"], dict
            ):
                raise ValueError("Expected an object result.")
            decoded_result = self._decode_result(frame["result"])
            if action in ("open", "init"):
                if not isinstance(data.get("path"), str):
                    raise ValueError("Repository selection result has no request path.")
                self._active_repo_path = Path(data["path"]).resolve()
                self._repository_ready = True
                self.last_refresh = {}
            elif action == "close":
                self._active_repo_path = None
                self._repository_ready = False
                self.last_refresh = {}
            if action in ("refresh", "read_oxen_snapshot"):
                self.last_refresh = decoded_result
        elif response_type == "error":
            error = frame.get("error")
            if (
                set(frame) != {"id", "type", "error"}
                or not isinstance(error, dict)
                or set(error) != {"code", "title", "message", "details"}
                or not all(isinstance(value, str) for value in error.values())
            ):
                raise ValueError("Expected a structured error.")
            if (
                action in ("open", "init")
                and error["code"] == "repository_initialization_failed"
            ):
                self._repository_ready = False
                self.last_refresh = {}
        else:
            raise ValueError("Unexpected response type.")
        if response_type == "result" and action == "close":
            if self._process is None:
                raise ValueError("Close response has no worker process.")
            self._retiring_result = decoded_result
            self._process.closeWriteChannel()
            return
        self._active_request = None
        if response_type == "result":
            self.requestFinished.emit(request_id, action, decoded_result)
        else:
            _logger.error(
                "Oxen request failed: %s",
                frame["error"]["message"],
                extra={
                    "fields": {
                        "request_id": request_id,
                        "action": action,
                        "code": frame["error"]["code"],
                    }
                },
            )
            self.requestFailed.emit(request_id, action, frame["error"])
        self._update_busy()
        QTimer.singleShot(0, self._dispatch_request)

    def _decode_result(self, result: dict) -> dict:
        decoded = dict(result)
        if "snapshot" in decoded:
            snapshot = snapshot_from_dict(decoded["snapshot"])
            if snapshot.commit_id:
                try:
                    snapshot = replace(snapshot, current_user=self.get_current_user())
                except OxenNoUserConfiguredError:
                    pass
            decoded["snapshot"] = snapshot
        if "history" in decoded:
            decoded["history"] = history_from_dict(decoded["history"])
        if "commits" in decoded:
            decoded["commits"] = tuple(
                commit_from_dict(commit) for commit in decoded["commits"]
            )
        if "branches" in decoded:
            decoded["branches"] = tuple(
                BranchRecord(**branch) for branch in decoded["branches"]
            )
        if "item" in decoded:
            decoded["item"] = DiscardResult(**decoded["item"])
        if "items" in decoded:
            decoded["items"] = [DiscardResult(**item) for item in decoded["items"]]
        if "paths" in decoded:
            decoded["paths"] = tuple(decoded["paths"])
        return decoded

    def _read_worker_stderr(self) -> None:
        if self.sender() is not None and self.sender() is not self._process:
            return
        if self._process is not None:
            text = self._stderr_decoder.decode(
                self._process.readAllStandardError().data()
            )
            if text:
                self._publish_diagnostics(text)

    def _publish_diagnostics(self, text: str) -> None:
        safe_text = sanitize_text(text)
        fields: dict[str, object] = {"stream": "stderr"}
        if self._active_request is not None:
            fields.update(
                request_id=self._active_request[0], action=self._active_request[1]
            )
        _logger.info("%s", safe_text.rstrip(), extra={"fields": fields})
        self.outputReceived.emit(safe_text)

    def _fail_worker(self, message: str, code: str = "worker_failed") -> None:
        if self._faulted:
            return
        _logger.error(
            "Oxen worker failed: %s", message, extra={"fields": {"code": code}}
        )
        self._faulted = True
        self._repository_ready = False
        self._worker_ready = False
        self._startup_timer.stop()
        active = self._active_request
        pending = list(self._request_queue)
        self._active_request = None
        self._retiring_result = None
        self._request_queue.clear()
        if (
            self._process is not None
            and self._process.state() != QProcess.ProcessState.NotRunning
        ):
            self._process.kill()
        self.workerFailed.emit(
            {
                "code": code,
                "title": "Oxen Worker Failed",
                "message": message,
                "details": "",
            }
        )
        for request in ([active] if active is not None else []) + pending:
            request_id, action, data = request
            self.requestFailed.emit(
                request_id,
                action,
                {
                    "code": code,
                    "title": "Oxen Worker Failed",
                    "message": message,
                    "details": "Operation outcome is unknown; inspect repository state before retrying."
                    if request is active
                    else "Request was not executed.",
                },
            )
        self._update_busy()

    def _worker_error(self, error: QProcess.ProcessError) -> None:
        if self.sender() is not self._process:
            return
        if error == QProcess.ProcessError.FailedToStart:
            message = (
                self._process.errorString()
                if self._process is not None
                else "Worker failed to start."
            )
            self._fail_worker(message, "worker_startup_failed")
            self._process_ended = True
            self.workerStopped.emit()

    def _worker_finished(
        self, exit_code: int, exit_status: QProcess.ExitStatus
    ) -> None:
        if self.sender() is not self._process:
            return
        self._read_worker_stdout()
        self._read_worker_stderr()
        tail = self._stderr_decoder.decode(b"", final=True)
        if tail:
            self._publish_diagnostics(tail)
        retiring_result = self._retiring_result
        retired_request = self._active_request if retiring_result is not None else None
        if self._stdout_buffer and not self._faulted:
            self._fail_worker(
                "Worker exited with an incomplete response.", "worker_protocol_error"
            )
        elif retired_request is not None:
            if exit_code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
                self._fail_worker(
                    f"Worker failed while closing the repository with code {exit_code}."
                )
        elif (
            not self._stopping
            or self._active_request is not None
            or self._request_queue
        ):
            self._fail_worker(f"Worker exited with code {exit_code}.")
        self._startup_timer.stop()
        self._worker_ready = False
        self._repository_ready = False
        self._process_ended = True
        self._retiring_result = None
        if retired_request is not None and not self._faulted:
            self._active_request = None
            if self._request_queue:
                stopping = self._stopping
                self.start_worker()
                self._stopping = stopping
            else:
                self.workerStopped.emit()
            self.requestFinished.emit(
                retired_request[0], retired_request[1], retiring_result
            )
            self._update_busy()
        else:
            self.workerStopped.emit()

    def oxen_configured(self) -> bool:
        """Check whether Oxen has user and auth configuration."""
        return oxen.is_configured()

    def get_current_user(self) -> OxenUser:
        """Return the configured user or raise OxenNoUserConfiguredError."""
        user_config = Path(oxen.util.get_oxen_config_dir()) / "user_config.toml"
        try:
            user_config.stat()
        except FileNotFoundError as exc:
            raise OxenNoUserConfiguredError() from exc
        user = current_user()
        return OxenUser(user_id=getpass.getuser(), name=user.name, email=user.email)

    def set_user_config(self, name: str, email: str) -> None:
        """Set global Oxen user configuration, shared across repositories."""
        try:
            config_user(name, email)
        except Exception as e:
            raise OxenException(
                title="Oxen Set User Config Failed",
                user_message=str(e),
                technical_details=str(e),
            )

    @property
    def repository_ready(self) -> bool:
        return self._repository_ready

    def _command(self, action, data, callbacks):
        if callbacks:
            return self.request(action, data, **callbacks)
        return self.submit_request(action, data)

    def init(self, path: Path, **callbacks):
        return self._command("init", {"path": str(path.resolve())}, callbacks)

    def open(self, path: Path, **callbacks):
        return self._command("open", {"path": str(path.resolve())}, callbacks)

    def close(self, **callbacks):
        """Close the repository, completing only after worker exit releases native locks."""
        return self._command("close", {}, callbacks)

    def add(self, path: Path, **callbacks):
        return self._command("add", {"path": str(path.resolve())}, callbacks)

    def commit(self, message: str, **callbacks):
        return self._command("commit", {"message": message}, callbacks)

    def stage(self, paths, **callbacks):
        return self._command("stage", {"paths": list(paths)}, callbacks)

    def unstage(self, paths, **callbacks):
        return self._command("unstage", {"paths": list(paths)}, callbacks)

    def stage_all(self, **callbacks):
        return self._command("stage_all", {}, callbacks)

    def unstage_all(self, **callbacks):
        return self._command("unstage_all", {}, callbacks)

    def discard_changes(self, path, letter, **callbacks):
        return self._command(
            "discard_changes", {"rel_path": path, "letter": letter}, callbacks
        )

    def discard_many(self, items, **callbacks):
        return self._command(
            "discard_many", {"items": [list(item) for item in items]}, callbacks
        )

    def remove(self, path: Path, staged=False, **callbacks):
        return self._command(
            "remove", {"path": str(path.absolute()), "staged": staged}, callbacks
        )

    def refresh_oxen_snapshot(self, *, include_history=True, **callbacks):
        return self._command("refresh", {"include_history": include_history}, callbacks)

    def read_oxen_snapshot(self, **callbacks):
        return self._command("read_oxen_snapshot", {}, callbacks)

    def log(self, **callbacks):
        return self._command("log", {}, callbacks)

    def history(self, **callbacks):
        return self._command("history", {}, callbacks)

    def list_branches(self, **callbacks):
        return self._command("list_branches", {}, callbacks)

    def modified_paths(self, **callbacks):
        return self._command("modified_paths", {}, callbacks)

    def ensure_clean(self, action, **callbacks):
        return self._command("ensure_clean", {"action": action}, callbacks)

    def ensure_no_merge(self, action, **callbacks):
        return self._command("ensure_no_merge", {"action": action}, callbacks)

    def checkout_branch(self, name, **callbacks):
        return self._command("checkout_branch", {"name": name}, callbacks)

    def checkout_commit(self, commit_id, **callbacks):
        return self._command("checkout_commit", {"commit_id": commit_id}, callbacks)

    def create_branch(self, name, **callbacks):
        return self._command("create_branch", {"name": name}, callbacks)

    def delete_branch(self, name, **callbacks):
        return self._command("delete_branch", {"name": name}, callbacks)

    def merge_branch(self, name, **callbacks):
        return self._command("merge_branch", {"name": name}, callbacks)

    def abort_merge(self, **callbacks):
        return self._command("abort_merge", {}, callbacks)

    def is_branch_merged(self, name, **callbacks):
        return self._command("is_branch_merged", {"name": name}, callbacks)

    def is_detached(self, **callbacks):
        return self._command("is_detached", {}, callbacks)

    def detached_origin(self, **callbacks):
        return self._command("detached_origin", {}, callbacks)

    def merge_in_progress(self, **callbacks):
        return self._command("merge_in_progress", {}, callbacks)
