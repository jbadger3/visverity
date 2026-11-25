from __future__ import annotations

from datetime import datetime, timezone
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import re
import sys
from tempfile import NamedTemporaryFile
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from visverity.app_support.logging_runtime import (
    LoggingRuntime,
    diagnostic_files,
    sanitize_text,
)
from visverity.services.settings import settings_defaults as defaults


_PATH = re.compile(r"(?<![\w:])(?:[A-Za-z]:[\\/]|\\\\|/)[^\s\"'<>]*")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_QUOTED_SECRET = re.compile(
    r"\b(password|passwd|token|api[_-]?key|secret|authorization|prompt)\s*[:=]\s*([\"']).*?\2",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_SENSITIVE_ASSIGNMENT = re.compile(
    r"\b(password|passwd|token|api[_-]?key|secret|authorization|prompt|annotations?|masks?|images?)"
    r"[\"']?\s*[:=].*",
    re.IGNORECASE,
)
_RECORD_KEYS = {
    "timestamp",
    "level",
    "logger",
    "session_id",
    "process",
    "thread",
    "message",
    "exception",
    "extension_id",
}
_FIELD_KEYS = {
    "job_id",
    "category",
    "request_id",
    "action",
    "code",
    "state",
    "stream",
    "worker",
    "session",
    "operation",
    "line",
    "package_count",
    "pre",
    "return_code",
}
_PROVIDER_KEYS = {
    "version",
    "status",
    "code",
    "enabled",
    "available",
    "count",
    "duration_ms",
}


def sanitize_support_text(text: str) -> str:
    text = _QUOTED_SECRET.sub(r"\1=[redacted]", text)
    text = _SENSITIVE_ASSIGNMENT.sub(r"\1=[redacted]", text)
    text = sanitize_text(text)
    text = _URL.sub("<url>", text)
    text = _PATH.sub("<path>", text)
    text = _EMAIL.sub("<email>", text)
    text = re.sub(r"<home>[^\s\"'<>]*", "<path>", text)
    return text


def _safe_value(value: Any) -> str | int | float | bool | None:
    if isinstance(value, str):
        return sanitize_support_text(value[:4096])
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        import math

        return value if math.isfinite(value) else None
    return None


def _safe_exception(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if line.startswith("    "):
            continue
        lines.append(sanitize_support_text(line))
    return "\n".join(lines)[:65536]


def _sanitize_record(record: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        key: _safe_value(value) for key, value in record.items() if key in _RECORD_KEYS
    }
    if isinstance(record.get("exception"), str):
        result["exception"] = _safe_exception(record["exception"])
    fields = record.get("fields")
    if isinstance(fields, dict):
        result["fields"] = {
            key: _safe_value(value)
            for key, value in fields.items()
            if key in _FIELD_KEYS
        }
    return result


def _read_tail(path: Path) -> bytes:
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        offset = max(0, size - defaults.DIAGNOSTICS_EXPORT_FILE_BYTES)
        stream.seek(offset)
        data = stream.read(defaults.DIAGNOSTICS_EXPORT_FILE_BYTES)
    if offset:
        data = data.partition(b"\n")[2]
    return data


def _log_payload(path: Path) -> bytes:
    lines = []
    for line in _read_tail(path).splitlines():
        try:
            record = json.loads(line)
        except (ValueError, UnicodeDecodeError, RecursionError):
            continue
        if isinstance(record, dict):
            lines.append(
                json.dumps(_sanitize_record(record), ensure_ascii=True, allow_nan=False)
            )
    return ("\n".join(lines) + "\n").encode("utf-8")


def _crash_payload(path: Path) -> bytes:
    lines = []
    for line in _read_tail(path).decode("utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith(
            ("File ", "Thread ", "Current thread ", "Fatal Python error:", "  File ")
        ):
            lines.append(sanitize_support_text(line))
    return ("\n".join(lines) + "\n").encode("utf-8")


def _version(name: str) -> str:
    try:
        return sanitize_support_text(metadata.version(name))[:64]
    except metadata.PackageNotFoundError:
        return "not installed"


def environment_manifest(runtime: LoggingRuntime) -> dict[str, Any]:
    from PySide6.QtCore import qVersion

    ort = sys.modules.get("onnxruntime")
    providers = []
    if ort is not None:
        try:
            providers = [
                value
                for value in ort.get_available_providers()
                if isinstance(value, str)
                and re.fullmatch(r"[A-Za-z]+ExecutionProvider", value)
            ]
        except Exception:
            pass
    return {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "application_version": _version("visverity"),
        "os": {"system": platform.system(), "release": platform.release()},
        "python_version": platform.python_version(),
        "qt_version": qVersion(),
        "package_versions": {
            name: _version(name)
            for name in (
                "PySide6-Essentials",
                "numpy",
                "onnxruntime",
                "onnxruntime-gpu",
                "onnxruntime-directml",
                "oxenai",
            )
        },
        "onnx_providers": providers,
        "extensions": runtime.extension_versions,
        "dropped_log_records": runtime.dropped_records,
    }


def export_diagnostics(
    runtime: LoggingRuntime, destination: Path, *, include_crashes: bool = False
) -> Path:
    if destination.resolve().parent == runtime.config.log_dir.resolve():
        raise ValueError("Export diagnostics outside the internal logs directory")
    runtime.flush_pending()
    manifest = environment_manifest(runtime)
    contributions = runtime.collect_provider_diagnostics()
    providers = {}
    provider_bytes = 0
    for extension_id, contributions_by_name in contributions.items():
        for name, fields in contributions_by_name.items():
            safe_fields = {
                key: _safe_value(value)
                for key, value in fields.items()
                if (
                    key in _PROVIDER_KEYS
                    or key.endswith(("_version", "_count", "_enabled"))
                )
                and (
                    not isinstance(value, str)
                    or re.fullmatch(r"[A-Za-z0-9_.+-]{1,64}", value)
                )
            }
            encoded_size = len(json.dumps(safe_fields).encode("utf-8"))
            if provider_bytes + encoded_size > 256 * 1024:
                continue
            provider_bytes += encoded_size
            providers.setdefault(sanitize_support_text(extension_id), {})[
                sanitize_support_text(name)
            ] = safe_fields
    manifest["extension_diagnostics"] = providers
    manifest["includes_sanitized_crashes"] = include_crashes
    runtime.flush_pending()
    candidates = []
    for path in diagnostic_files(runtime.config.log_dir):
        try:
            candidates.append((path.stat().st_mtime, path))
        except OSError:
            continue
    files = [path for _modified, path in sorted(candidates, reverse=True)]
    entries: list[tuple[str, bytes]] = []
    total = 0
    for path in files:
        is_crash = path.name.startswith("crash-")
        if is_crash and not include_crashes:
            continue
        try:
            payload = _crash_payload(path) if is_crash else _log_payload(path)
        except OSError:
            continue
        if (
            len(payload) > defaults.DIAGNOSTICS_EXPORT_FILE_BYTES
            or total + len(payload) > defaults.DIAGNOSTICS_EXPORT_BYTES
        ):
            continue
        suffix = "log" if is_crash else "jsonl"
        entries.append((f"logs/diagnostic-{len(entries) + 1:02d}.{suffix}", payload))
        total += len(payload)
        if len(entries) >= defaults.DIAGNOSTICS_EXPORT_FILES:
            break
    manifest["exported_files"] = len(entries)
    manifest_bytes = json.dumps(
        manifest, ensure_ascii=True, allow_nan=False, indent=2
    ).encode("utf-8")
    if len(manifest_bytes) > 1024 * 1024:
        raise ValueError("Diagnostic manifest exceeds 1 MB")
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            prefix=".visverity-diagnostics-",
            suffix=".zip",
            dir=destination.parent,
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", manifest_bytes)
            for name, payload in entries:
                archive.writestr(name, payload)
        os.replace(temporary, destination)
        return destination
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
