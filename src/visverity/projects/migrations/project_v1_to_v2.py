"""Historical project-format-1 to format-2 component migration."""

from contextlib import closing
from pathlib import Path
import sqlite3

from visverity.projects.migrations.index import migrate_index
from visverity.projects.index_version import read_index_version


def migrate_project_v1_to_v2(project_path: Path) -> None:
    """Require at least index schema 2, preserving any already-migrated index."""
    index_path = project_path / "project_index.sqlite"
    with closing(sqlite3.connect(index_path, isolation_level=None)) as connection:
        if read_index_version(connection, index_path) < 2:
            migrate_index(connection, index_path, target=2)
