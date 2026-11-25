from __future__ import annotations

import io
import json
import logging
import sys
import os
import time
from pathlib import Path
from queue import Queue

import pytest

from visverity.app_support.logging_runtime import (
    JsonLogFormatter,
    LoggingConfig,
    _DiagnosticQueueHandler,
    _SafeStreamHandler,
    _lock_session,
    configure_logging,
    parse_logging_arguments,
    prune_diagnostics,
    shutdown_logging,
)
from visverity.extensions.api.diagnostics import DiagnosticsExtensionFacade


@pytest.fixture(autouse=True)
def reset_logging():
    shutdown_logging()
    yield
    shutdown_logging()


def read_records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_persists_info_and_traceback_but_not_debug(tmp_path):
    runtime = configure_logging(LoggingConfig(tmp_path))
    logger = logging.getLogger("visverity.test")
    logger.debug("hidden")
    logger.info("started", extra={"fields": {"job_id": "job-1"}})
    try:
        raise ValueError("broken")
    except ValueError:
        logger.exception("job failed")
    shutdown_logging()
    records = read_records(runtime.log_path)
    assert [record["message"] for record in records] == ["started", "job failed"]
    assert records[0]["fields"] == {"job_id": "job-1"}
    assert records[0]["session_id"] == runtime.session_id
    assert "Traceback" in records[1]["exception"]
    assert "ValueError: broken" in records[1]["exception"]


def test_component_debug_and_repeated_setup(tmp_path):
    config = LoggingConfig(tmp_path)
    runtime = configure_logging(config)
    assert configure_logging(config) is runtime
    with pytest.raises(RuntimeError):
        configure_logging(LoggingConfig(tmp_path, level="DEBUG"))
    runtime.set_level("DEBUG", component="visverity.sam")
    logging.getLogger("visverity.sam.test").debug("visible")
    logging.getLogger("visverity.other").debug("hidden")
    shutdown_logging()
    assert [record["message"] for record in read_records(runtime.log_path)] == [
        "visible"
    ]
    assert logging.getLogger("visverity.sam").level == logging.NOTSET


def test_redacts_credentials_home_and_sensitive_fields(tmp_path):
    runtime = configure_logging(LoggingConfig(tmp_path))
    logging.getLogger("visverity.test").warning(
        "https://alice:password@example.com/simple?token=secret %s",
        Path.home(),
        extra={"fields": {"prompt": "private", "token": "secret", "object": object()}},
    )
    shutdown_logging()
    text = runtime.log_path.read_text()
    assert (
        "alice" not in text and "password@" not in text and "token=secret" not in text
    )
    assert str(Path.home()) not in text
    assert read_records(runtime.log_path)[0]["fields"] == {
        "prompt": "[redacted]",
        "token": "[redacted]",
    }


def test_rotation_and_idempotent_shutdown(tmp_path):
    runtime = configure_logging(LoggingConfig(tmp_path, max_bytes=500, backup_count=2))
    for index in range(20):
        logging.getLogger("visverity.test").info("message %s", index)
    shutdown_logging()
    runtime.close()
    assert 1 < len(list(tmp_path.iterdir())) <= 3
    assert read_records(runtime.log_path)[-1]["message"] == "message 19"


def test_unwritable_destination_falls_back_to_console(tmp_path):
    destination = tmp_path / "file"
    destination.touch()
    stream = io.StringIO()
    configure_logging(LoggingConfig(destination), stream=stream)
    logging.getLogger("visverity.test").error("still available")
    shutdown_logging()
    assert "File logging unavailable" in stream.getvalue()
    assert "still available" in stream.getvalue()


def test_full_queue_counts_drops_and_preserves_errors_on_emergency_stream():
    queue = Queue(1)
    stream = io.StringIO()
    emergency = logging.StreamHandler(stream)
    emergency.setFormatter(JsonLogFormatter("session"))
    handler = _DiagnosticQueueHandler(queue, emergency)
    for level in (logging.DEBUG, logging.INFO, logging.ERROR):
        handler.handle(
            logging.LogRecord("visverity.test", level, "", 0, "message", (), None)
        )
    assert handler.dropped_records == 2
    assert json.loads(stream.getvalue())["level"] == "ERROR"


def test_pro_logging_sinks_are_sanitized_immutable_and_failure_isolated(tmp_path):
    runtime = configure_logging(LoggingConfig(tmp_path))
    diagnostics = DiagnosticsExtensionFacade("visverity.pro")
    received = []

    def failing_sink(event):
        raise RuntimeError("sink failed token=private")

    diagnostics.register_sink(failing_sink)
    diagnostics.register_sink(received.append)
    diagnostics.logger.error(
        "pro failure token=private",
        extra={"extension_id": "spoofed", "fields": {"job_id": "job-2"}},
    )
    diagnostics.logger.info("still logging")
    shutdown_logging()
    assert [event["message"] for event in received] == [
        "pro failure token=[redacted]",
        "still logging",
    ]
    assert received[0]["extension_id"] == "visverity.pro"
    assert received[0]["fields"]["job_id"] == "job-2"
    with pytest.raises(TypeError):
        received[0]["fields"]["job_id"] = "modified"
    assert "private" not in runtime.log_path.read_text()
    assert any(
        record["message"] == "Extension log sink disabled after failure"
        for record in read_records(runtime.log_path)
    )


def test_sink_cleanup_and_provider_isolation(tmp_path):
    runtime = configure_logging(LoggingConfig(tmp_path))
    diagnostics = DiagnosticsExtensionFacade("visverity.pro")
    events = []
    cleanup = diagnostics.register_sink(events.append)
    cleanup()
    cleanup()
    diagnostics.logger.info("not forwarded")
    provider_cleanup = diagnostics.register_provider(
        "version", lambda: {"version": "1.0", "token": "private"}
    )
    diagnostics.register_provider("broken", lambda: 1 / 0)
    assert runtime.collect_provider_diagnostics() == {
        "visverity.pro": {"version": {"version": "1.0", "token": "[redacted]"}},
    }
    provider_cleanup()
    provider_cleanup()
    assert runtime.collect_provider_diagnostics() == {}
    shutdown_logging()
    assert events == []


def test_nonfinite_fields_do_not_break_listener(tmp_path):
    runtime = configure_logging(LoggingConfig(tmp_path))
    logging.getLogger("visverity.test").info(
        "valid JSON", extra={"fields": {"score": float("nan")}}
    )
    logging.getLogger("visverity.test").info("still alive")
    shutdown_logging()
    assert read_records(runtime.log_path)[0]["fields"]["score"] is None
    assert read_records(runtime.log_path)[1]["message"] == "still alive"


def test_logging_arguments_leave_qt_arguments_untouched(monkeypatch):
    monkeypatch.setenv("VISVERITY_LOG_LEVEL", "WARNING")
    assert parse_logging_arguments(["visverity", "-platform", "offscreen"]) == (
        ["visverity", "-platform", "offscreen"],
        "WARNING",
        {},
        False,
    )
    assert parse_logging_arguments(
        [
            "visverity",
            "--log-level",
            "DEBUG",
            "--log-component",
            "visverity.sam=ERROR",
            "--log-console",
        ]
    ) == (["visverity"], "DEBUG", {"visverity.sam": "ERROR"}, True)
    with pytest.raises(ValueError):
        parse_logging_arguments(["visverity", "--log-component", "other=DEBUG"])


def test_debug_pressure_reserves_queue_space_for_normal_events():
    queue = Queue(4)
    handler = _DiagnosticQueueHandler(queue, logging.NullHandler())
    for index in range(4):
        handler.handle(
            logging.LogRecord(
                "visverity.test", logging.DEBUG, "", 0, "debug %s", (index,), None
            )
        )
    assert handler.dropped_records == 1
    handler.handle(
        logging.LogRecord("visverity.test", logging.INFO, "", 0, "important", (), None)
    )
    assert queue.qsize() == 4


def test_emergency_errors_persist_without_a_console(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stderr", None)
    runtime = configure_logging(LoggingConfig(tmp_path))
    handler = _DiagnosticQueueHandler(Queue(1), runtime._emergency)
    handler.handle(
        logging.LogRecord(
            "visverity.test", logging.INFO, "", 0, "fills queue", (), None
        )
    )
    handler.handle(
        logging.LogRecord(
            "visverity.test", logging.ERROR, "", 0, "token=private", (), None
        )
    )
    shutdown_logging()
    record = read_records(runtime.log_path.with_suffix(".emergency.jsonl"))[0]
    assert record["message"] == "token=[redacted]"


def test_closed_console_does_not_raise():
    stream = io.StringIO()
    stream.close()
    handler = _SafeStreamHandler(stream)
    handler.handle(
        logging.LogRecord("visverity.test", logging.ERROR, "", 0, "failure", (), None)
    )


def test_file_write_failure_uses_sanitized_fallback(tmp_path):
    stream = io.StringIO()
    runtime = configure_logging(LoggingConfig(tmp_path), stream=stream)
    runtime._handlers[0].stream.close()
    logging.getLogger("visverity.test").error("token=private")
    shutdown_logging()
    assert "token=[redacted]" in stream.getvalue()
    assert "token=private" not in stream.getvalue()


@pytest.mark.parametrize("console", [False, True])
@pytest.mark.parametrize("console_state", ["working", "missing", "closed", "broken"])
def test_file_logging_and_pro_sinks_work_with_any_console(
    tmp_path, monkeypatch, console, console_state
):
    class BrokenStream(io.StringIO):
        def write(self, text):
            raise BrokenPipeError("Console pipe disconnected")

    stream = BrokenStream() if console_state == "broken" else io.StringIO()
    if console_state == "closed":
        stream.close()
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None if console_state == "missing" else stream)
    runtime = configure_logging(LoggingConfig(tmp_path, console=console))
    events = []
    diagnostics = DiagnosticsExtensionFacade("visverity.pro")
    diagnostics.register_sink(events.append)
    diagnostics.logger.info("started")
    try:
        raise RuntimeError("token=private")
    except RuntimeError:
        diagnostics.logger.exception("failed")
    shutdown_logging()
    records = read_records(runtime.log_path)
    assert [record["message"] for record in records] == ["started", "failed"]
    assert "RuntimeError: token=[redacted]" in records[1]["exception"]
    assert [event["message"] for event in events] == ["started", "failed"]
    if console_state == "working":
        console_records = [json.loads(line) for line in stream.getvalue().splitlines()]
        assert console_records == (records if console else [])


def test_retention_prunes_old_sessions_but_not_live_unrelated_or_symlink_files(
    tmp_path,
):
    old = tmp_path / f"visverity-123-{'a' * 32}.jsonl"
    crash = tmp_path / f"crash-123-{'a' * 32}.log"
    live = tmp_path / f"visverity-456-{'b' * 32}.jsonl"
    for path in (old, crash, live):
        path.write_text("old")
        os.utime(path, (0, 0))
    unrelated = tmp_path / "package_install.log"
    unrelated.write_text("keep")
    linked = tmp_path / f"visverity-999-{'c' * 32}.jsonl"
    linked.symlink_to(unrelated)
    lease = (tmp_path / f"session-456-{'b' * 32}.lock").open("a+b")
    assert _lock_session(lease)
    try:
        prune_diagnostics(LoggingConfig(tmp_path))
        assert not old.exists() and not crash.exists()
        assert live.exists() and unrelated.exists() and linked.is_symlink()
    finally:
        lease.close()


def test_retention_limits_session_count_and_total_bytes(tmp_path):
    paths = []
    for index in range(3):
        path = tmp_path / f"visverity-123-{index:032x}.jsonl"
        path.write_text("x" * 10)
        os.utime(path, (time.time() - index, time.time() - index))
        paths.append(path)
    prune_diagnostics(LoggingConfig(tmp_path, retention_sessions=2, retention_bytes=15))
    assert [path.exists() for path in paths] == [True, False, False]
