"""Frozen schema-3 definitions, including local reconciliation bookkeeping."""

from pathlib import Path
import sqlite3

from visverity.projects.versions import index_v2

TABLE_NAMES = index_v2.TABLE_NAMES
archive_columns = index_v2.archive_columns
PENDING_TABLE_SQL = """
CREATE TABLE pending_annotation_reconciliation (
    media_id INTEGER NOT NULL PRIMARY KEY REFERENCES media(id) ON DELETE CASCADE,
    restore_sha256 TEXT
)
"""
CREATE_SQL = index_v2.CREATE_SQL + PENDING_TABLE_SQL + ";"


def validate(connection: sqlite3.Connection, path: Path) -> None:
    """Validate schema-3 durable and local bookkeeping structures."""
    index_v2.validate(connection, path)
    columns = connection.execute(
        'PRAGMA table_xinfo("pending_annotation_reconciliation")'
    ).fetchall()
    foreign_keys = connection.execute(
        'PRAGMA foreign_key_list("pending_annotation_reconciliation")'
    ).fetchall()
    if (
        len(columns) != 2
        or columns[0][1] != "media_id"
        or columns[0][2].upper() != "INTEGER"
        or columns[0][3] != 1
        or columns[0][5] != 1
        or columns[0][6] != 0
        or columns[1][1] != "restore_sha256"
        or columns[1][2].upper() != "TEXT"
        or columns[1][3] != 0
        or columns[1][4] is not None
        or columns[1][5] != 0
        or columns[1][6] != 0
        or len(foreign_keys) != 1
        or foreign_keys[0][2:7] != ("media", "media_id", "id", "NO ACTION", "CASCADE")
    ):
        raise ValueError(
            f"Unrecognized project index reconciliation structure in {path}. "
            "The index was not modified; inspect it before recovery."
        )
