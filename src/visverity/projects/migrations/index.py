"""Ordered, per-step transactional index migrations."""

from collections.abc import Callable
from pathlib import Path
import sqlite3

from visverity.projects.format_versions import INDEX_SCHEMA_VERSION
from visverity.projects.index_version import (
    IndexVersionError,
    get_index_schema,
    read_index_version,
    validate_index,
)
from visverity.projects.migrations.index_v1_to_v2 import migrate_index_v1_to_v2
from visverity.projects.migrations.index_v2_to_v3 import migrate_index_v2_to_v3

INDEX_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    1: migrate_index_v1_to_v2,
    2: migrate_index_v2_to_v3,
}


def check_index_migration_path(source: int, target: int) -> None:
    """Reject unsupported targets, downgrades, or missing steps before writes."""
    get_index_schema(source)
    get_index_schema(target)
    if source > target:
        raise IndexVersionError(f"Cannot downgrade index schema {source} to {target}")
    for version in range(source, target):
        get_index_schema(version + 1)
        if version not in INDEX_MIGRATIONS:
            raise IndexVersionError(
                f"Missing index migration {version} -> {version + 1}"
            )


def migrate_index(
    connection: sqlite3.Connection, path: Path, *, target: int | None = None
) -> None:
    """Apply consecutive migrations with data and version committed together.

    A failed step rolls back independently; earlier completed steps remain
    available as validated restart points. Nested transactions are rejected.
    Steps must not commit or use executescript; the runner owns the transaction.
    """
    if connection.in_transaction:
        raise IndexVersionError("Index migrations require an autocommit connection")
    if target is None:
        target = INDEX_SCHEMA_VERSION
    version = read_index_version(connection, path)
    check_index_migration_path(version, target)
    while version < target:
        connection.execute("BEGIN IMMEDIATE")
        try:
            version = read_index_version(connection, path)
            check_index_migration_path(version, target)
            if version < target:
                INDEX_MIGRATIONS[version](connection)
                validate_index(connection, path, version + 1)
                connection.execute(f"PRAGMA user_version = {version + 1}")
                version += 1
            connection.commit()
        except Exception:
            connection.rollback()
            raise
