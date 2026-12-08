"""Frozen schema-2 bookkeeping over the unchanged schema-1 durable tables."""

from pathlib import Path
import sqlite3

from visverity.projects.versions import index_v1

TABLE_NAMES = index_v1.TABLE_NAMES
archive_columns = index_v1.archive_columns
TRACKING_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS archive_dirty_tables (
    table_name TEXT NOT NULL PRIMARY KEY
)
"""
CREATE_SQL = index_v1.CREATE_SQL + TRACKING_TABLE_SQL + ";"
TRACKING_TRIGGERS = {
    f"trg_archive_dirty_{table}_{operation.lower()}": (
        f'CREATE TRIGGER IF NOT EXISTS "trg_archive_dirty_{table}_{operation.lower()}" '
        f'AFTER {operation} ON "{table}" FOR EACH ROW BEGIN '
        "INSERT INTO archive_dirty_tables(table_name) "
        f"SELECT '{table}' WHERE NOT EXISTS "
        f"(SELECT 1 FROM archive_dirty_tables WHERE table_name = '{table}'); END"
    )
    for table in TABLE_NAMES
    for operation in ("INSERT", "UPDATE", "DELETE")
}


def install_dirty_table_tracking(connection: sqlite3.Connection) -> None:
    """Create schema-2 dirty-table markers and triggers for CSV archive freshness.

    Mark every archived table dirty so its CSV will be refreshed.
    The caller owns the transaction and schema version update, if any.
    """
    connection.execute(TRACKING_TABLE_SQL)
    for statement in TRACKING_TRIGGERS.values():
        connection.execute(statement)
    connection.executemany(
        "INSERT OR IGNORE INTO archive_dirty_tables(table_name) VALUES (?)",
        ((table,) for table in TABLE_NAMES),
    )


def validate(connection: sqlite3.Connection, path: Path) -> None:
    """Validate schema-2 durable tables and the dirty-table marker structure."""
    index_v1.validate(connection, path)
    columns = connection.execute(
        'PRAGMA table_xinfo("archive_dirty_tables")'
    ).fetchall()
    if (
        len(columns) != 1
        or columns[0][1] != "table_name"
        or columns[0][2].upper() != "TEXT"
        or columns[0][3] != 1
        or columns[0][5] != 1
    ):
        raise ValueError(
            f"Unrecognized project index tracking structure in {path}. "
            "The index was not modified; inspect it before recovery."
        )
