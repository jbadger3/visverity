from __future__ import annotations

import copy
import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import math
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
import os
from pathlib import Path
from queue import Full, Queue
import re
import sys
import time
from threading import Lock, get_ident
from types import MappingProxyType
from typing import Any, Callable, Mapping, TextIO, cast
from uuid import uuid4
from visverity.services.settings import settings_defaults as defaults


_URL_CREDENTIALS = re.compile(r"(https?://)[^\s/@]+(?::[^\s/@]*)?@", re.IGNORECASE)
_SECRETS = re.compile(
    r"\b(password|passwd|token|api[_-]?key|secret|authorization)\s*([=:])\s*"
    r"(?:Bearer\s+)?[^\s&,;]+",
    re.IGNORECASE,
)
_PRIVATE_KEYS = {
    "password",
    "passwd",
    "token",
    "api_key",
    "secret",
    "authorization",
    "image",
    "mask",
    "annotations",
    "prompt",
}
_DIAGNOSTIC_FILE = re.compile(
    r"(?:visverity|crash)-(\d+)-([a-f0-9]{32})(?:\.jsonl(?:\.\d+)?|\.emergency\.jsonl(?:\.\d+)?|\.log)$"
)


def _lock_session(stream: Any) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            stream.seek(0)
            if not stream.read(1):
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def diagnostic_files(directory: Path) -> list[Path]:
    try:
        return [
            path
            for path in directory.iterdir()
            if _DIAGNOSTIC_FILE.fullmatch(path.name)
            and not path.is_symlink()
            and path.is_file()
        ]
    except OSError:
        return []


def prune_diagnostics(config: LoggingConfig) -> None:
    sessions: dict[tuple[str, str], list[Path]] = {}
    for path in diagnostic_files(config.log_dir):
        match = _DIAGNOSTIC_FILE.fullmatch(path.name)
        if match is not None:
            sessions.setdefault((match[1], match[2]), []).append(path)
    inactive: list[tuple[float, int, list[Path]]] = []
    leases: list[Any] = []
    lease_paths: list[Path] = []
    try:
        for (pid, session), paths in sessions.items():
            lease_path = config.log_dir / f"session-{pid}-{session}.lock"
            if lease_path.is_symlink():
                continue
            try:
                lease = lease_path.open("a+b")
                if not _lock_session(lease):
                    lease.close()
                    continue
                leases.append(lease)
                lease_paths.append(lease_path)
                stats = [path.stat() for path in paths]
                inactive.append(
                    (
                        max(stat.st_mtime for stat in stats),
                        sum(stat.st_size for stat in stats),
                        paths,
                    )
                )
            except OSError:
                continue
        inactive.sort(key=lambda item: item[0], reverse=True)
        total = 0
        cutoff = time.time() - config.retention_days * 86400
        for index, (modified, size, paths) in enumerate(inactive):
            total += size
            if (
                modified >= cutoff
                and index < config.retention_sessions
                and total <= config.retention_bytes
            ):
                continue
            for path in paths:
                try:
                    path.unlink()
                except OSError:
                    pass
    finally:
        for lease in leases:
            lease.close()
        for path in lease_paths:
            try:
                path.unlink()
            except OSError:
                pass


def sanitize_text(value: str) -> str:
    text = _URL_CREDENTIALS.sub(r"\1[redacted]@", value)
    text = _SECRETS.sub(r"\1\2[redacted]", text)
    home = str(Path.home())
    if home not in ("/", "."):
        text = text.replace(home, "<home>")
    return text


def _safe_fields(fields: dict[str, Any]) -> dict[str, str | int | float | bool | None]:
    result: dict[str, str | int | float | bool | None] = {}
    remaining_bytes = 60000
    for key, value in fields.items():
        if len(result) >= 128:
            break
        if not isinstance(key, str) or len(key) > 128:
            continue
        safe_value: str | int | float | bool | None
        if key.lower() in _PRIVATE_KEYS:
            safe_value = "[redacted]"
        elif isinstance(value, float) and not math.isfinite(value):
            safe_value = None
        elif value is None or isinstance(value, (bool, int, float)):
            safe_value = value
        elif isinstance(value, str):
            safe_value = sanitize_text(value[:4096])
        else:
            continue
        try:
            encoded_size = len(json.dumps({key: safe_value}).encode("utf-8"))
        except ValueError:
            continue
        if encoded_size > remaining_bytes:
            break
        remaining_bytes -= encoded_size
        result[key] = safe_value
    return result


def parse_level(level: str) -> int:
    levels = {
        "DEBUG": logging.DEBUG,
        "INFO": logging.INFO,
        "WARNING": logging.WARNING,
        "ERROR": logging.ERROR,
        "CRITICAL": logging.CRITICAL,
    }
    try:
        return levels[level.upper()]
    except (KeyError, AttributeError) as exc:
        raise ValueError(f"Unsupported logging level: {level}") from exc


@dataclass(frozen=True, slots=True)
class LoggingConfig:
    log_dir: Path
    level: str = "INFO"
    max_bytes: int = 10 * 1024 * 1024
    backup_count: int = 5
    queue_capacity: int = 4096
    console: bool = False
    retention_days: int = defaults.LOG_RETENTION_DAYS
    retention_sessions: int = defaults.LOG_RETENTION_SESSIONS
    retention_bytes: int = defaults.LOG_RETENTION_BYTES

    def __post_init__(self) -> None:
        parse_level(self.level)
        if self.max_bytes < 1 or self.backup_count < 1 or self.queue_capacity < 1:
            raise ValueError(
                "Log size, backup count, and queue capacity must be positive"
            )
        if min(self.retention_days, self.retention_sessions, self.retention_bytes) < 1:
            raise ValueError("Retention limits must be positive")


class JsonLogFormatter(logging.Formatter):
    def __init__(self, session_id: str) -> None:
        super().__init__()
        self._session_id = session_id

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(
                record.created, timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "session_id": self._session_id,
            "process": record.process,
            "thread": record.threadName,
            "message": sanitize_text(record.getMessage())[:16384],
        }
        if record.exc_text:
            payload["exception"] = sanitize_text(record.exc_text)[:65536]
        elif record.exc_info:
            payload["exception"] = sanitize_text(self.formatException(record.exc_info))[
                :65536
            ]
        fields = getattr(record, "fields", {})
        if isinstance(fields, dict):
            payload["fields"] = _safe_fields(fields)
        extension_id = getattr(record, "extension_id", None)
        if isinstance(extension_id, str):
            payload["extension_id"] = sanitize_text(extension_id)
        return json.dumps(payload, ensure_ascii=True, allow_nan=False)


class _DiagnosticQueueHandler(QueueHandler):
    def __init__(
        self, queue: Queue[logging.LogRecord], emergency: logging.Handler
    ) -> None:
        super().__init__(queue)
        self._emergency = emergency
        self._drop_lock = Lock()
        self._dropped = 0

    @property
    def dropped_records(self) -> int:
        with self._drop_lock:
            return self._dropped

    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        prepared = copy.copy(record)
        prepared.msg = record.getMessage()
        prepared.args = None
        if record.exc_info:
            prepared.exc_text = logging.Formatter().formatException(record.exc_info)
        prepared.exc_info = None
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            prepared.fields = _safe_fields(fields)
        return prepared

    def enqueue(self, record: logging.LogRecord) -> None:
        queue = cast(Queue[logging.LogRecord], self.queue)
        if record.levelno <= logging.DEBUG and queue.qsize() >= max(
            1, queue.maxsize * 3 // 4
        ):
            with self._drop_lock:
                self._dropped += 1
            return
        try:
            self.queue.put_nowait(record)
        except Full:
            with self._drop_lock:
                self._dropped += 1
            if record.levelno >= logging.ERROR:
                self._emergency.handle(record)


class _DrainableQueueListener(QueueListener):
    def enqueue_sentinel(self) -> None:
        cast(Queue[Any], self.queue).put(getattr(self, "_sentinel"))


class _SafeStreamHandler(logging.StreamHandler):
    def handleError(self, record: logging.LogRecord) -> None:
        return

    def flush(self) -> None:
        try:
            super().flush()
        except (OSError, ValueError):
            pass


class _SafeFileHandler(RotatingFileHandler):
    def __init__(self, *args: Any, emergency: logging.Handler, **kwargs: Any) -> None:
        self._emergency = emergency
        super().__init__(*args, **kwargs)

    def handleError(self, record: logging.LogRecord) -> None:
        self._emergency.handle(record)

    def flush(self) -> None:
        try:
            super().flush()
        except (OSError, ValueError):
            self._emergency.handle(
                logging.LogRecord(
                    "visverity.logging",
                    logging.WARNING,
                    "",
                    0,
                    "Unable to flush log file",
                    (),
                    None,
                )
            )


class _ExtensionSinkHandler(logging.Handler):
    def __init__(
        self, formatter: JsonLogFormatter, on_failure: Callable[[], None]
    ) -> None:
        super().__init__()
        self.setFormatter(formatter)
        self._on_failure = on_failure
        self._sinks: dict[str, Callable[[Mapping[str, Any]], None]] = {}
        self._sink_lock = Lock()

    def register(
        self, callback: Callable[[Mapping[str, Any]], None]
    ) -> Callable[[], None]:
        key = uuid4().hex
        with self._sink_lock:
            self._sinks[key] = callback

        def unregister() -> None:
            with self._sink_lock:
                self._sinks.pop(key, None)

        return unregister

    def emit(self, record: logging.LogRecord) -> None:
        if record.thread == get_ident():
            return
        event = json.loads(self.format(record))
        event["fields"] = MappingProxyType(event.get("fields", {}))
        immutable_event = MappingProxyType(event)
        with self._sink_lock:
            sinks = tuple(self._sinks.items())
        for key, callback in sinks:
            try:
                callback(immutable_event)
            except Exception:
                with self._sink_lock:
                    self._sinks.pop(key, None)
                self._on_failure()

    def close(self) -> None:
        with self._sink_lock:
            self._sinks.clear()
        super().close()


class LoggingRuntime:
    def __init__(self, config: LoggingConfig, *, stream: TextIO | None = None) -> None:
        self.config = config
        self.session_id = uuid4().hex
        self.log_path: Path | None = None
        self._closed = False
        self._session_lease: Any = None
        self._lease_path = (
            config.log_dir / f"session-{os.getpid()}-{self.session_id}.lock"
        )
        self._logger = logging.getLogger("visverity")
        self._previous_level = self._logger.level
        self._previous_propagate = self._logger.propagate
        self._component_levels: dict[str, int] = {}
        self._provider_lock = Lock()
        self._providers: dict[tuple[str, str], Callable[[], dict[str, Any]]] = {}
        self._extension_versions: dict[str, str] = {}
        formatter = JsonLogFormatter(self.session_id)
        console_stream = stream if stream is not None else sys.stderr
        console: logging.Handler = (
            _SafeStreamHandler(console_stream)
            if console_stream is not None
            else logging.NullHandler()
        )
        console.setFormatter(formatter)
        self._emergency = console
        handlers: list[logging.Handler] = []
        try:
            config.log_dir.mkdir(parents=True, exist_ok=True)
            self._session_lease = self._lease_path.open("a+b")
            if not _lock_session(self._session_lease):
                raise OSError("Could not acquire diagnostic session lease")
            prune_diagnostics(config)
            path = config.log_dir / f"visverity-{os.getpid()}-{self.session_id}.jsonl"
            file_handler = _SafeFileHandler(
                path,
                maxBytes=config.max_bytes,
                backupCount=config.backup_count,
                encoding="utf-8",
                emergency=console,
            )
            file_handler.setFormatter(formatter)
            handlers.append(file_handler)
            self.log_path = path
            emergency_file = _SafeFileHandler(
                path.with_suffix(".emergency.jsonl"),
                maxBytes=config.max_bytes,
                backupCount=1,
                encoding="utf-8",
                delay=True,
                emergency=console,
            )
            emergency_file.setFormatter(formatter)
            self._emergency = emergency_file
        except OSError:
            if self._session_lease is not None:
                self._session_lease.close()
                self._session_lease = None
            console.handle(
                logging.LogRecord(
                    "visverity.logging",
                    logging.WARNING,
                    "",
                    0,
                    "File logging unavailable; using console diagnostics",
                    (),
                    None,
                )
            )
        if config.console or not handlers:
            handlers.append(console)
        self._sink_handler = _ExtensionSinkHandler(formatter, self._sink_failed)
        handlers.append(self._sink_handler)
        self._handlers = handlers
        queue: Queue[logging.LogRecord] = Queue(config.queue_capacity)
        self._queue_handler = _DiagnosticQueueHandler(queue, self._emergency)
        self._listener = _DrainableQueueListener(
            queue, *handlers, respect_handler_level=True
        )
        self._logger.setLevel(parse_level(config.level))
        self._logger.propagate = False
        self._logger.addHandler(self._queue_handler)
        self._listener.start()

    def _sink_failed(self) -> None:
        record = logging.LogRecord(
            "visverity.logging",
            logging.ERROR,
            "",
            0,
            "Extension log sink disabled after failure",
            (),
            sys.exc_info(),
        )
        self.emit_urgent(record)

    def emit_urgent(self, record: logging.LogRecord) -> None:
        for handler in self._handlers:
            if handler is not self._sink_handler:
                handler.handle(record)

    def flush_pending(self) -> None:
        thread = self._listener._thread
        if thread is not None and thread.ident != get_ident():
            cast(Queue[logging.LogRecord], self._queue_handler.queue).join()

    @property
    def is_logging_thread(self) -> bool:
        thread = self._listener._thread
        return thread is not None and thread.ident == get_ident()

    @property
    def dropped_records(self) -> int:
        return self._queue_handler.dropped_records

    @property
    def level(self) -> str:
        return logging.getLevelName(self._logger.level)

    def set_level(self, level: str, *, component: str | None = None) -> None:
        if self._closed:
            raise RuntimeError("Logging runtime is closed")
        numeric_level = parse_level(level)
        if component is None:
            self._logger.setLevel(numeric_level)
        else:
            if not component.startswith("visverity."):
                raise ValueError("Component logger must be in the visverity namespace")
            logger = logging.getLogger(component)
            self._component_levels.setdefault(component, logger.level)
            logger.setLevel(numeric_level)

    def register_sink(
        self, callback: Callable[[Mapping[str, Any]], None]
    ) -> Callable[[], None]:
        if self._closed:
            raise RuntimeError("Logging runtime is closed")
        return self._sink_handler.register(callback)

    def register_provider(
        self,
        extension_id: str,
        name: str,
        provider: Callable[[], dict[str, Any]],
    ) -> Callable[[], None]:
        if self._closed:
            raise RuntimeError("Logging runtime is closed")
        if not name or len(name) > 128:
            raise ValueError(
                "Diagnostic provider name must contain 1 to 128 characters"
            )
        key = (extension_id, name)
        with self._provider_lock:
            if key in self._providers:
                raise ValueError("Diagnostic provider is already registered")
            if len(self._providers) >= 32:
                raise ValueError("At most 32 diagnostic providers may be registered")
            self._providers[key] = provider

        def unregister() -> None:
            with self._provider_lock:
                if self._providers.get(key) is provider:
                    self._providers.pop(key)

        return unregister

    def register_extension_version(self, extension_id: str, version: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", extension_id):
            raise ValueError("Invalid extension identity")
        if not isinstance(version, str) or not re.fullmatch(
            r"[A-Za-z0-9_.+-]{1,64}", version
        ):
            raise ValueError("Invalid extension version")
        with self._provider_lock:
            if (
                extension_id not in self._extension_versions
                and len(self._extension_versions) >= 128
            ):
                raise ValueError("At most 128 extension versions may be registered")
            self._extension_versions[extension_id] = version

    @property
    def extension_versions(self) -> dict[str, str]:
        with self._provider_lock:
            return dict(self._extension_versions)

    def collect_provider_diagnostics(self) -> dict[str, dict[str, Any]]:
        if self._closed:
            raise RuntimeError("Logging runtime is closed")
        with self._provider_lock:
            providers = tuple(self._providers.items())
        collected: dict[str, dict[str, Any]] = {}
        for (extension_id, name), provider in providers:
            try:
                contribution = provider()
                if not isinstance(contribution, dict) or len(contribution) > 128:
                    raise ValueError(
                        "Provider must return a dictionary with at most 128 scalar fields"
                    )
                fields = _safe_fields(contribution)
                if len(json.dumps(fields).encode("utf-8")) > 65536:
                    raise ValueError("Diagnostic contribution exceeds 64 KB")
                collected.setdefault(extension_id, {})[name] = fields
            except Exception:
                logging.getLogger("visverity.logging").exception(
                    "Diagnostic provider failed",
                    extra={"extension_id": extension_id},
                )
        return collected

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._logger.removeHandler(self._queue_handler)
        self._listener.stop()
        if self.dropped_records:
            record = logging.LogRecord(
                "visverity.logging",
                logging.WARNING,
                "",
                0,
                "Logging queue overflow: %s records dropped",
                (self.dropped_records,),
                None,
            )
            for handler in self._handlers:
                handler.handle(record)
        for handler in self._handlers:
            handler.flush()
            handler.close()
        self._queue_handler.close()
        self._emergency.close()
        with self._provider_lock:
            self._providers.clear()
        self._logger.setLevel(self._previous_level)
        self._logger.propagate = self._previous_propagate
        for name, level in self._component_levels.items():
            logging.getLogger(name).setLevel(level)
        if self._session_lease is not None:
            self._session_lease.close()
            try:
                self._lease_path.unlink()
            except OSError:
                pass
        prune_diagnostics(self.config)


_runtime: LoggingRuntime | None = None


def configure_logging(
    config: LoggingConfig, *, stream: TextIO | None = None
) -> LoggingRuntime:
    global _runtime
    if _runtime is not None:
        if _runtime.config == config:
            return _runtime
        raise RuntimeError(
            "Logging is already configured; use set_level or shut it down first"
        )
    _runtime = LoggingRuntime(config, stream=stream)
    return _runtime


def get_logging_runtime() -> LoggingRuntime:
    if _runtime is None:
        raise RuntimeError("Application logging has not been configured")
    return _runtime


def parse_logging_arguments(
    argv: list[str],
) -> tuple[list[str], str, dict[str, str], bool]:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--log-level", default=os.getenv("VISVERITY_LOG_LEVEL", "INFO"))
    parser.add_argument("--log-component", action="append", default=[])
    parser.add_argument("--log-console", action="store_true")
    options, remaining = parser.parse_known_args(argv[1:])
    parse_level(options.log_level)
    components: dict[str, str] = {}
    for specification in options.log_component:
        component, separator, level = specification.partition("=")
        if not separator or not component.startswith("visverity."):
            raise ValueError(
                "Component logging uses --log-component visverity.component=LEVEL"
            )
        parse_level(level)
        components[component] = level
    return (
        argv[:1] + remaining,
        options.log_level.upper(),
        components,
        options.log_console,
    )


def shutdown_logging() -> None:
    global _runtime
    runtime, _runtime = _runtime, None
    if runtime is not None:
        runtime.close()
