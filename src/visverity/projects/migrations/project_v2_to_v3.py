"""Historical project-format-2 to format-3 component migration."""

from contextlib import closing
from pathlib import Path
import sqlite3

from visverity.projects.index_version import read_index_version
from visverity.projects.migrations.index import migrate_index


def migrate_project_v2_to_v3(project_path: Path) -> None:
    """Require at least index schema 3, preserving any already-migrated index."""
    index_path = project_path / "project_index.sqlite"
    with closing(sqlite3.connect(index_path, isolation_level=None)) as connection:
        if read_index_version(connection, index_path) < 3:
            migrate_index(connection, index_path, target=3)
