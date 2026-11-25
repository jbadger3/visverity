from __future__ import annotations

import faulthandler
import logging
import os
from pathlib import Path
import sys
import threading
from types import TracebackType
from typing import BinaryIO

from PySide6.QtCore import QMessageLogContext, QtMsgType, qInstallMessageHandler

from visverity.app_support.logging_runtime import LoggingRuntime


class CrashCapture:
    def __init__(self, runtime: LoggingRuntime) -> None:
        self._runtime = runtime
        self._logger = logging.getLogger("visverity.crash")
        self._guard = threading.local()
        self._installed = False
        self._fault_stream: BinaryIO | None = None
        self._owns_faulthandler = False
        self.crash_path: Path | None = None
        self._sys_hook = self._exception_hook
        self._thread_hook = self._thread_exception_hook
        self._qt_hook = self._qt_message

    def install(self) -> None:
        if self._installed:
            return
        self._previous_sys_hook = sys.excepthook
        self._previous_thread_hook = threading.excepthook
        self._previous_qt_hook = qInstallMessageHandler(self._qt_hook)
        sys.excepthook = self._sys_hook
        threading.excepthook = self._thread_hook
        self._installed = True
        self._enable_native_capture()

    def _enable_native_capture(self) -> None:
        if faulthandler.is_enabled():
            self._logger.debug("Existing native fault handler retained")
            return
        path = (
            self._runtime.config.log_dir
            / f"crash-{os.getpid()}-{self._runtime.session_id}.log"
        )
        try:
            stream = path.open("wb")
            try:
                faulthandler.enable(file=stream, all_threads=True)
            except Exception:
                stream.close()
                raise
            self._fault_stream = stream
            self._owns_faulthandler = True
            self.crash_path = path
        except (OSError, RuntimeError, ValueError):
            self._logger.warning("Native crash capture unavailable", exc_info=True)

    def _exception_hook(
        self,
        exception_type: type[BaseException],
        exception: BaseException,
        traceback: TracebackType | None,
    ) -> None:
        if issubclass(exception_type, (KeyboardInterrupt, SystemExit)):
            self._previous_sys_hook(exception_type, exception, traceback)
            return
        self._capture_exception(
            "Unhandled Python exception", exception_type, exception, traceback
        )

    def _thread_exception_hook(self, args: threading.ExceptHookArgs) -> None:
        if issubclass(args.exc_type, SystemExit):
            return
        self._capture_exception(
            "Unhandled thread exception",
            args.exc_type,
            args.exc_value,
            args.exc_traceback,
        )

    def _capture_exception(
        self,
        message: str,
        exception_type: type[BaseException],
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if getattr(self._guard, "active", False):
            return
        self._guard.active = True
        try:
            record = self._logger.makeRecord(
                self._logger.name,
                logging.ERROR,
                "",
                0,
                message,
                (),
                (exception_type, exception, traceback)
                if exception is not None
                else None,
            )
            self._runtime.emit_urgent(record)
        finally:
            self._guard.active = False

    def _qt_message(
        self, kind: QtMsgType, context: QMessageLogContext, message: str
    ) -> None:
        if getattr(self._guard, "active", False):
            return
        if self._runtime.is_logging_thread and kind != QtMsgType.QtFatalMsg:
            return
        self._guard.active = True
        try:
            levels = {
                QtMsgType.QtDebugMsg: logging.DEBUG,
                QtMsgType.QtInfoMsg: logging.INFO,
                QtMsgType.QtWarningMsg: logging.WARNING,
                QtMsgType.QtCriticalMsg: logging.ERROR,
                QtMsgType.QtFatalMsg: logging.CRITICAL,
            }
            level = levels.get(kind, logging.WARNING)
            logger = logging.getLogger("visverity.qt")
            fields = {
                "category": context.category,
                "function": context.function,
                "line": context.line,
            }
            if kind == QtMsgType.QtFatalMsg:
                self._runtime.flush_pending()
                record = logger.makeRecord(
                    logger.name,
                    level,
                    "",
                    0,
                    message,
                    (),
                    None,
                    extra={"fields": fields},
                )
                self._runtime.emit_urgent(record)
            else:
                logger.log(level, "%s", message, extra={"fields": fields})
        finally:
            self._guard.active = False

    def close(self) -> None:
        if not self._installed:
            return
        if sys.excepthook is self._sys_hook:
            sys.excepthook = self._previous_sys_hook
        if threading.excepthook is self._thread_hook:
            threading.excepthook = self._previous_thread_hook
        qInstallMessageHandler(self._previous_qt_hook)
        if self._owns_faulthandler:
            faulthandler.disable()
        if self._fault_stream is not None:
            self._fault_stream.close()
        self._installed = False
