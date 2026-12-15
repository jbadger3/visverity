"""Identify index versions using explicitly registered frozen definitions."""

from collections.abc import Callable
from pathlib import Path
import sqlite3
from typing import NamedTuple

from visverity.projects.versions import index_v1, index_v2, index_v3


class IndexVersionError(ValueError):
    """The index version or structure is unsupported."""


class IndexSchema(NamedTuple):
    """Frozen creation, archive, and validation rules for one index schema."""

    create_sql: str
    tables: tuple[str, ...]
    archive_columns: Callable[[str], frozenset[str]]
    validate: Callable[[sqlite3.Connection, Path], None]


INDEX_SCHEMAS = {
    1: IndexSchema(
        index_v1.CREATE_SQL,
        index_v1.TABLE_NAMES,
        index_v1.archive_columns,
        index_v1.validate,
    ),
    2: IndexSchema(
        index_v2.CREATE_SQL,
        index_v2.TABLE_NAMES,
        index_v2.archive_columns,
        index_v2.validate,
    ),
    3: IndexSchema(
        index_v3.CREATE_SQL,
        index_v3.TABLE_NAMES,
        index_v3.archive_columns,
        index_v3.validate,
    ),
}


def get_index_schema(version: int) -> IndexSchema:
    """Return the definition of a supported historical index schema."""
    if type(version) is not int or version not in INDEX_SCHEMAS:
        raise IndexVersionError(
            f"Unsupported project index version {version}. "
            "Use a compatible version of VisVerity; the index was not modified."
        )
    return INDEX_SCHEMAS[version]


def archive_columns(table: str, index_schema_version: int) -> frozenset[str]:
    """Return recognized CSV columns for a supported archived index schema."""
    return get_index_schema(index_schema_version).archive_columns(table)


def validate_index(connection: sqlite3.Connection, path: Path, version: int) -> None:
    """Validate a specific schema without changing the database."""
    definition = get_index_schema(version)
    try:
        definition.validate(connection, path)
    except ValueError as exc:
        raise IndexVersionError(str(exc)) from exc


def read_index_version(connection: sqlite3.Connection, path: Path) -> int:
    """Recognize a supported historical index without modifying it.

    Unversioned databases are accepted as schema 1 only after legacy validation.
    Recognizing an older version does not make it safe for current runtime use:
    the migration runner must bring it to the required schema first.
    """
    version = connection.execute("PRAGMA user_version").fetchone()[0] or 1
    validate_index(connection, path, version)
    return version
