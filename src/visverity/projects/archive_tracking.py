"""Local, transactional tracking of tables whose CSV archives may be stale."""

from pathlib import Path
import sqlite3

from visverity.projects.format_versions import INDEX_SCHEMA_VERSION
from visverity.projects.index_version import (
    IndexVersionError,
    read_index_version,
    validate_index,
)
from visverity.projects.versions.index_v2 import (
    TRACKING_TRIGGERS,
    install_dirty_table_tracking,
)


def initialize_archive_tracking(connection: sqlite3.Connection, path: Path) -> None:
    """Add CSV archive dirty-table tracking and stamp a newly created index.

    The caller owns the creation transaction.
    """
    if not connection.in_transaction:
        raise IndexVersionError("Fresh index creation requires a transaction")
    install_dirty_table_tracking(connection)
    validate_index(connection, path, INDEX_SCHEMA_VERSION)
    connection.execute(f"PRAGMA user_version = {INDEX_SCHEMA_VERSION}")


def ensure_archive_tracking(connection: sqlite3.Connection, path: Path) -> None:
    """Restore missing dirty-table triggers and mark all archived tables dirty.

    Leave intact tracking unchanged; never advance the index schema version.
    """
    version = read_index_version(connection, path)
    if version != INDEX_SCHEMA_VERSION:
        raise IndexVersionError("Migrate the index before repairing archive tracking")
    existing = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger'"
        )
    }
    if TRACKING_TRIGGERS.keys() <= existing:
        return

    connection.execute("BEGIN IMMEDIATE")
    try:
        if read_index_version(connection, path) != INDEX_SCHEMA_VERSION:
            raise IndexVersionError("Index version changed during tracking repair")
        install_dirty_table_tracking(connection)
        validate_index(connection, path, INDEX_SCHEMA_VERSION)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
