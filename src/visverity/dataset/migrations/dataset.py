"""Ordered dataset migrations with durable completion checkpoints."""

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any

from visverity.dataset.format_versions import (
    DATASET_FORMATS,
    DATASET_INDEX_FILENAME,
    MIN_SUPPORTED_DATASET_FORMAT_VERSION,
)
from visverity.dataset.index_archive import ArchiveRecoveryError, write_json
from visverity.dataset.index_version import read_index_version

DATASET_MIGRATIONS: dict[int, Callable[[Path], None]] = {}


def check_dataset_migration_path(source: int, target: int) -> None:
    """Check that every dataset transition is registered before making changes."""
    if (
        type(source) is not int
        or type(target) is not int
        or source < MIN_SUPPORTED_DATASET_FORMAT_VERSION
        or source not in DATASET_FORMATS
        or target not in DATASET_FORMATS
        or source > target
    ):
        raise ArchiveRecoveryError(
            f"Unsupported dataset migration {source} -> {target}"
        )
    for version in range(source, target):
        if version not in DATASET_MIGRATIONS or version + 1 not in DATASET_FORMATS:
            raise ArchiveRecoveryError(
                f"Missing dataset migration {version} -> {version + 1}"
            )


def validate_dataset_components(
    dataset_path: Path, version: int, *, target: int | None = None
) -> None:
    """Validate index progress, allowing components already advanced by recovery.

    Intermediate steps may encounter an index rebuilt to the final schema.
    Final validation requires the exact target schema.
    """
    path = dataset_path / DATASET_INDEX_FILENAME
    with closing(
        sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    ) as connection:
        actual = read_index_version(connection, path)
    expected = DATASET_FORMATS[version].index_schema
    maximum = DATASET_FORMATS[target if target is not None else version].index_schema
    if not expected <= actual <= maximum:
        raise ArchiveRecoveryError(
            f"Dataset format {version} requires migrated index schema {expected}, found {actual}"
        )


def run_dataset_migrations(
    dataset_path: Path,
    journal_path: Path,
    state: dict[str, Any],
    *,
    target: int,
) -> None:
    """Run retryable dataset steps, checkpointing only validated completions.

    Steps must tolerate a retry if the process stops after their changes commit
    but before this journal advances. Index steps achieve that through their
    transactional schema version. File migrations must provide equivalent safety.
    """
    source = state.get("source_version")
    completed = state.get("completed_version")
    recorded_target = state.get("dataset_format_version")
    if (
        type(source) is not int
        or type(completed) is not int
        or type(recorded_target) is not int
        or not source <= completed <= recorded_target <= target
    ):
        raise ArchiveRecoveryError(f"Invalid migration progress: {journal_path}")
    check_dataset_migration_path(source, target)
    if recorded_target != target:
        state["dataset_format_version"] = target
        write_json(journal_path, state)
    while completed < target:
        DATASET_MIGRATIONS[completed](dataset_path)
        validate_dataset_components(dataset_path, completed + 1, target=target)
        completed += 1
        state["completed_version"] = completed
        write_json(journal_path, state)
    validate_dataset_components(dataset_path, target)
