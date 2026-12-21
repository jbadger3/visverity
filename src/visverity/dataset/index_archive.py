"""Validated CSV archives with stable paths and rollback-only publication."""

from contextlib import contextmanager
import csv
import hashlib
import logging
import os
from pathlib import Path
import shutil
from threading import RLock
from typing import Any, Iterator

import orjson

from visverity.dataset.format_versions import (
    MIN_SUPPORTED_DATASET_FORMAT_VERSION,
    DATASET_FORMATS,
)
from visverity.dataset.index_version import archive_columns, get_index_schema
from visverity.dataset.schema import TABLE_NAMES

MANIFEST_NAME = "manifest.jsonl"
ARCHIVE_FILES = tuple(f"{table}.csv" for table in TABLE_NAMES) + (MANIFEST_NAME,)
_LOCKS: dict[Path, RLock] = {}
_LOCKS_GUARD = RLock()
_logger = logging.getLogger(__name__)


class ArchiveRecoveryError(ValueError):
    """An archive cannot safely be read or recovered."""


class UnsupportedArchiveVersionError(ArchiveRecoveryError):
    """The archive requires a different application version."""


@contextmanager
def archive_lock(metadata_dir: Path) -> Iterator[None]:
    """Serialize archive operations within the application."""
    key = metadata_dir.resolve()
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(key, RLock())
    with lock:
        yield


def sync_directory(path: Path) -> None:
    """Persist directory entries where the platform supports directory fsync."""
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def sync_file(path: Path) -> None:
    """Flush an already-written file to persistent storage."""
    with path.open("rb+") as handle:
        os.fsync(handle.fileno())


def write_json(
    path: Path, payload: object, *, temporary_dir: Path | None = None
) -> None:
    """Atomically replace a small JSON document using a durable sibling file."""
    temporary = (temporary_dir or path.parent) / (path.name + ".tmp")
    with temporary.open("wb") as handle:
        handle.write(orjson.dumps(payload) + b"\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)
    sync_directory(path.parent)


def file_record(path: Path) -> dict[str, int | str]:
    """Return a file's byte size and SHA-256 digest."""
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    return {"size_bytes": path.stat().st_size, "sha256": digest}


def _read_document(path: Path) -> dict[str, Any]:
    try:
        lines = path.read_bytes().splitlines()
        if len(lines) != 1:
            raise ValueError("expected exactly one JSON object")
        value = orjson.loads(lines[0])
        if not isinstance(value, dict):
            raise ValueError("expected a JSON object")
    except (OSError, ValueError) as exc:
        raise ArchiveRecoveryError(f"Invalid archive metadata {path}: {exc}") from exc
    return value


def _check_records(
    directory: Path,
    records: dict[str, Any],
    expected: set[str],
    *,
    verify_checksums: bool = True,
) -> None:
    if set(records) != expected:
        raise ArchiveRecoveryError(f"Incomplete file inventory: {directory}")
    for name in sorted(expected):
        path = directory / name
        record = records[name]
        if (
            not isinstance(record, dict)
            or type(record.get("size_bytes")) is not int
            or record["size_bytes"] < 0
            or not isinstance(record.get("sha256"), str)
            or len(record["sha256"]) != 64
            or any(
                character not in "0123456789abcdef" for character in record["sha256"]
            )
            or path.is_symlink()
            or not path.is_file()
            or record["size_bytes"] != path.stat().st_size
            or (verify_checksums and record != file_record(path))
        ):
            raise ArchiveRecoveryError(f"Missing or mismatched archive file: {path}")


def validate_archive(
    metadata_dir: Path,
    *,
    allow_legacy: bool = True,
    verify_checksums: bool = True,
) -> dict[str, Any] | None:
    """Validate archive versions, inventory, file sizes, and CSV headers.

    Manifest checksums are verified by default for recovery and upgrades.
    Routine exports disable checksum verification to avoid full-file scans.
    CSV parsing and relational integrity are additionally checked when building
    a replacement index. Legacy archives must include every archived table.
    """
    if not metadata_dir.is_dir() or metadata_dir.is_symlink():
        raise ArchiveRecoveryError(
            f"Missing dataset metadata directory: {metadata_dir}"
        )
    manifest_path = metadata_dir / MANIFEST_NAME
    if manifest_path.exists():
        manifest = _read_document(manifest_path)
        dataset_version = manifest.get("dataset_format_version")
        index_version = manifest.get("index_schema_version")
        if (
            type(dataset_version) is not int
            or dataset_version < MIN_SUPPORTED_DATASET_FORMAT_VERSION
            or dataset_version not in DATASET_FORMATS
            or type(index_version) is not int
            or index_version
            not in DATASET_FORMATS[dataset_version].compatible_index_schemas
            or not isinstance(manifest.get("files"), dict)
        ):
            raise UnsupportedArchiveVersionError(
                f"Unsupported archive versions: {manifest_path}"
            )
        _check_records(
            metadata_dir,
            manifest["files"],
            {f"{table}.csv" for table in get_index_schema(index_version).tables},
            verify_checksums=verify_checksums,
        )
    elif allow_legacy:
        manifest = None
    else:
        raise ArchiveRecoveryError(f"Missing archive manifest: {manifest_path}")

    for table in get_index_schema(
        manifest["index_schema_version"] if manifest is not None else 1
    ).tables:
        path = metadata_dir / f"{table}.csv"
        if not path.is_file() or path.is_symlink():
            raise ArchiveRecoveryError(f"Missing required archive file: {path}")
        with path.open("r", encoding="utf-8", newline="") as handle:
            try:
                header = next(csv.reader(handle, delimiter="|", strict=True))
            except (StopIteration, csv.Error, UnicodeError) as exc:
                raise ArchiveRecoveryError(f"Invalid CSV header: {path}") from exc
        required = (
            {"media_id", "tag_id"}
            if table == "media_tags"
            else {"media_id", "class_id", "count"}
            if table == "media_class_counts"
            else {"media_id", "split", "created_at"}
            if table == "dataset_splits"
            else {"id", "rel_path"}
            if table == "media"
            else {"id", "name"}
            if table in ("classes", "tags", "annotation_runs")
            else {"id", "user_id", "name"}
            if table == "users"
            else {"id", "user_id", "timestamp", "entry_hash"}
        )
        allowed = archive_columns(
            table, manifest["index_schema_version"] if manifest is not None else 1
        )
        if manifest is not None:
            required = set(allowed) - ({"checksum"} if table == "media" else set())
        if (
            len(header) != len(set(header))
            or not required <= set(header)
            or not set(header) <= allowed
        ):
            raise ArchiveRecoveryError(f"Unrecognized CSV columns: {path}")
    return manifest


def recovery_dir(metadata_dir: Path) -> Path:
    """Return the ignored workspace for this archive's temporary recovery data."""
    return metadata_dir.parent / ".visverity-recovery" / f"archive-{metadata_dir.name}"


def _cleanup(workspace: Path) -> None:
    shutil.rmtree(workspace)
    sync_directory(workspace.parent)
    if not any(workspace.parent.iterdir()):
        workspace.parent.rmdir()
        sync_directory(workspace.parent.parent)


def recover_archive(metadata_dir: Path) -> None:
    """Roll back an interrupted replacement before permitting archive use.

    Recovery copies are copied, not consumed, so interrupted rollback is
    retryable. An initial export without a previous archive is removed and
    reported rather than silently interpreted as a legacy archive.
    """
    with archive_lock(metadata_dir):
        workspace = recovery_dir(metadata_dir)
        if workspace.parent.is_symlink() or workspace.is_symlink():
            raise ArchiveRecoveryError(
                f"Recovery workspace must not be a symlink: {workspace}"
            )
        if not workspace.exists():
            return
        journal_path = workspace / "journal.json"
        if not journal_path.exists():
            _cleanup(workspace)
            return
        journal = _read_document(journal_path)
        previous = journal.get("previous")
        complete = journal.get("previous_complete")
        if (
            not isinstance(previous, dict)
            or not set(previous) <= set(ARCHIVE_FILES)
            or type(complete) is not bool
            or (
                complete
                and not {f"{table}.csv" for table in TABLE_NAMES} <= set(previous)
            )
        ):
            raise ArchiveRecoveryError(f"Invalid rollback journal: {journal_path}")
        _check_records(workspace / "previous", previous, set(previous))
        metadata_dir.mkdir(parents=True, exist_ok=True)
        for name in ARCHIVE_FILES:
            target = metadata_dir / name
            if name in previous:
                temporary = workspace / "restore.tmp"
                shutil.copyfile(workspace / "previous" / name, temporary)
                sync_file(temporary)
                temporary.replace(target)
            else:
                target.unlink(missing_ok=True)
        sync_directory(metadata_dir)
        if complete:
            validate_archive(metadata_dir)
        journal_path.unlink()
        sync_directory(workspace)
        _cleanup(workspace)
        if not complete:
            raise ArchiveRecoveryError(
                f"Interrupted export: no usable previous recovery archive in {metadata_dir}. "
                "The live index was retained; export it again."
            )


@contextmanager
def preparing_archive(metadata_dir: Path) -> Iterator[Path]:
    """Prepare temporary files and retain rollback state on failed publication."""
    recover_archive(metadata_dir)
    workspace = recovery_dir(metadata_dir)
    workspace.mkdir(parents=True)
    sync_directory(workspace.parent)
    sync_directory(workspace.parent.parent)
    prepared = workspace / "new"
    prepared.mkdir()
    try:
        yield prepared
    finally:
        if workspace.exists() and not (workspace / "journal.json").exists():
            _cleanup(workspace)


def publish_archive(
    metadata_dir: Path,
    prepared: Path,
    *,
    reused_files: frozenset[str] = frozenset(),
    verify_checksums: bool = False,
) -> None:
    """Publish CSVs with rollback records, reusing known manifest checksums.

    Reused files were copied from this archive unchanged and need no replacement.
    Files without manifest records are hashed to protect their rollback copies.
    Recovery always verifies rollback checksums before restoring files.
    """
    validate_archive(prepared, allow_legacy=False, verify_checksums=verify_checksums)
    manifest_record = file_record(prepared / MANIFEST_NAME)
    workspace = prepared.parent
    previous_dir = workspace / "previous"
    previous_dir.mkdir()
    previous: dict[str, dict[str, int | str]] = {}
    try:
        previous_manifest = validate_archive(
            metadata_dir, verify_checksums=verify_checksums
        )
    except UnsupportedArchiveVersionError:
        raise
    except ArchiveRecoveryError as exc:
        has_previous = False
        previous_manifest = None
        _logger.info("Refreshing unavailable recovery archive: %s", exc)
    else:
        has_previous = True
    for name in ARCHIVE_FILES:
        source = metadata_dir / name
        if source.is_symlink() or (source.exists() and not source.is_file()):
            raise ArchiveRecoveryError(f"Archive path is not a regular file: {source}")
        if source.exists():
            shutil.copyfile(source, previous_dir / name)
            sync_file(previous_dir / name)
            previous[name] = (
                previous_manifest["files"][name]
                if previous_manifest is not None and name != MANIFEST_NAME
                else file_record(previous_dir / name)
            )
    sync_directory(previous_dir)
    sync_directory(prepared)
    write_json(
        workspace / "journal.json",
        {"previous": previous, "previous_complete": has_previous},
    )
    metadata_dir.mkdir(parents=True, exist_ok=True)
    sync_directory(metadata_dir.parent)
    for name in ARCHIVE_FILES:
        if name in previous and (
            name in reused_files
            or (name == MANIFEST_NAME and previous[name] == manifest_record)
        ):
            continue
        temporary = workspace / "publish.tmp"
        shutil.copyfile(prepared / name, temporary)
        sync_file(temporary)
        temporary.replace(metadata_dir / name)
    sync_directory(metadata_dir)
    validate_archive(
        metadata_dir, allow_legacy=False, verify_checksums=verify_checksums
    )
    (workspace / "journal.json").unlink()
    sync_directory(workspace)
