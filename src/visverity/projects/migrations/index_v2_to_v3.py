"""Historical migration from index schema 2 to schema 3."""

import sqlite3

from visverity.projects.versions.index_v3 import PENDING_TABLE_SQL


def migrate_index_v2_to_v3(connection: sqlite3.Connection) -> None:
    """Add local pending-media reconciliation bookkeeping."""
    connection.execute(PENDING_TABLE_SQL)
