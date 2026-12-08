"""Historical migration from index schema 1 to schema 2."""

import sqlite3

from visverity.projects.versions.index_v2 import install_dirty_table_tracking


def migrate_index_v1_to_v2(connection: sqlite3.Connection) -> None:
    """Add CSV archive dirty-table markers and triggers for index schema 2.

    The runner owns validation, schema version stamping, and commit.
    """
    install_dirty_table_tracking(connection)
