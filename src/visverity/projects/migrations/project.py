"""Ordered project migrations with durable completion checkpoints."""

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any

from visverity.projects.format_versions import PROJECT_FORMATS
from visverity.projects.index_archive import ArchiveRecoveryError, write_json
from visverity.projects.index_version import read_index_version
from visverity.projects.migrations.project_v1_to_v2 import migrate_project_v1_to_v2
from visverity.projects.migrations.project_v2_to_v3 import migrate_project_v2_to_v3

PROJECT_MIGRATIONS: dict[int, Callable[[Path], None]] = {
    1: migrate_project_v1_to_v2,
    2: migrate_project_v2_to_v3,
}


def check_project_migration_path(source: int, target: int) -> None:
    """Check that every project transition is registered before making changes."""
    if (
        type(source) is not int
        or type(target) is not int
        or source not in PROJECT_FORMATS
        or target not in PROJECT_FORMATS
        or source > target
    ):
        raise ArchiveRecoveryError(
            f"Unsupported project migration {source} -> {target}"
        )
    for version in range(source, target):
        if version not in PROJECT_MIGRATIONS or version + 1 not in PROJECT_FORMATS:
            raise ArchiveRecoveryError(
                f"Missing project migration {version} -> {version + 1}"
            )


def validate_project_components(
    project_path: Path, version: int, *, target: int | None = None
) -> None:
    """Validate index progress, allowing components already advanced by recovery.

    Intermediate steps may encounter an index rebuilt to the final schema.
    Final validation requires the exact target schema.
    """
    path = project_path / "project_index.sqlite"
    with closing(
        sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    ) as connection:
        actual = read_index_version(connection, path)
    expected = PROJECT_FORMATS[version].index_schema
    maximum = PROJECT_FORMATS[target if target is not None else version].index_schema
    if not expected <= actual <= maximum:
        raise ArchiveRecoveryError(
            f"Project format {version} requires migrated index schema {expected}, found {actual}"
        )


def run_project_migrations(
    project_path: Path,
    journal_path: Path,
    state: dict[str, Any],
    *,
    target: int,
) -> None:
    """Run retryable project steps, checkpointing only validated completions.

    Steps must tolerate a retry if the process stops after their changes commit
    but before this journal advances. Index steps achieve that through their
    transactional schema version. File migrations must provide equivalent safety.
    """
    source = state.get("source_version")
    completed = state.get("completed_version")
    recorded_target = state.get("project_format_version")
    if (
        type(source) is not int
        or type(completed) is not int
        or type(recorded_target) is not int
        or not source <= completed <= recorded_target <= target
    ):
        raise ArchiveRecoveryError(f"Invalid migration progress: {journal_path}")
    check_project_migration_path(source, target)
    if recorded_target != target:
        state["project_format_version"] = target
        write_json(journal_path, state)
    while completed < target:
        PROJECT_MIGRATIONS[completed](project_path)
        validate_project_components(project_path, completed + 1, target=target)
        completed += 1
        state["completed_version"] = completed
        write_json(journal_path, state)
    validate_project_components(project_path, target)
