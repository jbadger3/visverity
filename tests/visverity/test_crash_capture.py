from __future__ import annotations

import faulthandler
import io
import json
import os
import subprocess
import sys
import threading

import pytest
from PySide6.QtCore import QMessageLogContext, QtMsgType, qWarning

from visverity.app_support.crash_capture import CrashCapture
from visverity.app_support.logging_runtime import (
    LoggingConfig,
    configure_logging,
    shutdown_logging,
)


@pytest.fixture
def capture(tmp_path, monkeypatch):
    monkeypatch.setattr(faulthandler, "is_enabled", lambda: False)
    monkeypatch.setattr(faulthandler, "enable", lambda **kwargs: None)
    monkeypatch.setattr(faulthandler, "disable", lambda: None)
    runtime = configure_logging(LoggingConfig(tmp_path), stream=io.StringIO())
    capture = CrashCapture(runtime)
    capture.install()
    yield capture, runtime
    capture.close()
    shutdown_logging()


def records(runtime):
    return [json.loads(line) for line in runtime.log_path.read_text().splitlines()]


def test_exception_hooks_preserve_tracebacks_and_restore(capture):
    installed, runtime = capture
    try:
        raise RuntimeError("token=private")
    except RuntimeError:
        exception_type, exception, traceback = sys.exc_info()
        sys.excepthook(exception_type, exception, traceback)
        threading.excepthook(
            threading.ExceptHookArgs(
                (exception_type, exception, traceback, threading.current_thread())
            )
        )
    logged = records(runtime)
    assert [record["message"] for record in logged] == [
        "Unhandled Python exception",
        "Unhandled thread exception",
    ]
    assert all(
        "RuntimeError: token=[redacted]" in record["exception"] for record in logged
    )
    previous_sys = installed._previous_sys_hook
    previous_thread = installed._previous_thread_hook
    installed.close()
    installed.close()
    assert sys.excepthook is previous_sys
    assert threading.excepthook is previous_thread


def test_qt_warning_and_fatal_records_are_captured(capture):
    installed, runtime = capture
    qWarning("warning token=private")
    installed._qt_message(
        QtMsgType.QtFatalMsg, QMessageLogContext(), "fatal token=private"
    )
    shutdown_logging()
    logged = records(runtime)
    assert {record["level"] for record in logged} == {"WARNING", "CRITICAL"}
    assert "private" not in runtime.log_path.read_text()


def test_native_handler_keeps_file_open_until_capture_closes(capture):
    installed, _runtime = capture
    assert installed.crash_path.exists()
    assert not installed._fault_stream.closed
    installed.close()
    assert installed._fault_stream.closed


def test_console_qt_messages_do_not_feed_back_into_logging(tmp_path):
    class QtStream(io.StringIO):
        def write(self, text):
            qWarning("console emitted another Qt warning")
            return super().write(text)

    runtime = configure_logging(
        LoggingConfig(tmp_path, console=True), stream=QtStream()
    )
    installed = CrashCapture(runtime)
    installed.install()
    try:
        qWarning("original warning")
        runtime.flush_pending()
        assert [record["message"] for record in records(runtime)] == [
            "original warning"
        ]
    finally:
        installed.close()
        shutdown_logging()


def test_existing_native_handler_is_not_disabled(capture, monkeypatch):
    installed, runtime = capture
    installed.close()
    monkeypatch.setattr(faulthandler, "is_enabled", lambda: True)
    calls = []
    monkeypatch.setattr(faulthandler, "disable", lambda: calls.append("disabled"))
    installed = CrashCapture(runtime)
    installed.install()
    installed.close()
    assert calls == []
    assert installed.crash_path is None


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX fatal subprocess test; packaged Windows smoke test is separate",
)
def test_real_qt_fatal_persists_log_and_native_trace_without_console(tmp_path):
    code = """
import resource
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
import sys
from pathlib import Path
from PySide6.QtCore import qFatal
from visverity.app_support.logging_runtime import LoggingConfig, configure_logging
from visverity.app_support.crash_capture import CrashCapture
sys.stderr = None
runtime = configure_logging(LoggingConfig(Path(sys.argv[1])))
capture = CrashCapture(runtime)
capture.install()
qFatal('fatal token=private')
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        capture_output=True,
        env=dict(os.environ),
        timeout=20,
    )
    assert result.returncode != 0
    logged = [
        json.loads(line)
        for line in next(tmp_path.glob("*.jsonl")).read_text().splitlines()
    ]
    assert any(record["message"] == "fatal token=[redacted]" for record in logged)
    assert any(record["level"] == "CRITICAL" for record in logged)
    assert "Fatal Python error" in next(tmp_path.glob("crash-*.log")).read_text()
