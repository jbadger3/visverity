"""Migrate shared classes and prepare legacy annotation counts for rebuilding."""

import sqlite3

from visverity.projects.versions.index_v2 import install_dirty_table_tracking
from visverity.projects.versions.index_v3 import COUNTS_SQL


def migrate_index_v2_to_v3(connection: sqlite3.Connection) -> None:
    """Preserve old counts until JSONL can be reconciled in a worker."""
    for (name,) in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND ("
        "name GLOB 'trg_archive_dirty_*' OR "
        "name GLOB 'trg_media_fts_*' OR "
        "name GLOB 'trg_media_tags_*' OR "
        "name GLOB 'trg_media_class_counts_*' OR "
        "name GLOB 'trg_summary_*' OR "
        "name = 'trg_classes_after_name_update')"
    ).fetchall():
        connection.execute(f'DROP TRIGGER "{name.replace(chr(34), chr(34) * 2)}"')
    for (name,) in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'media' "
        "AND sql IS NOT NULL AND (lower(sql) LIKE '%object_count%' OR lower(sql) LIKE '%has_annotations%')"
    ).fetchall():
        connection.execute(f'DROP INDEX "{name.replace(chr(34), chr(34) * 2)}"')

    connection.execute(
        "CREATE TABLE legacy_media_counts AS SELECT id AS media_id, object_count FROM media"
    )
    connection.execute(
        "CREATE TABLE legacy_class_counts AS SELECT media_id, class_id, count FROM media_class_counts"
    )
    connection.execute("DROP TABLE media_class_counts")
    connection.execute("DROP TABLE IF EXISTS media_fts")
    connection.execute("DROP TABLE IF EXISTS dataset_summary_stats")
    connection.execute("ALTER TABLE media DROP COLUMN has_annotations")
    connection.execute("ALTER TABLE media DROP COLUMN object_count")
    connection.execute("ALTER TABLE media ADD COLUMN import_id TEXT")
    connection.execute(
        "ALTER TABLE media ADD COLUMN logical_path TEXT NOT NULL DEFAULT ''"
    )
    connection.execute(
        "ALTER TABLE media ADD COLUMN is_linked INTEGER NOT NULL DEFAULT 0 "
        "CHECK(is_linked IN (0, 1))"
    )
    connection.execute(
        "UPDATE media SET logical_path = CASE "
        "WHEN substr(rel_path, 1, 6) = 'media/' THEN substr(rel_path, 7) "
        "ELSE rel_path END"
    )
    connection.execute(
        "CREATE INDEX idx_media_logical_path ON media(logical_path)"
    )
    connection.execute(
        "ALTER TABLE classes ADD COLUMN is_archived INTEGER NOT NULL DEFAULT 0 "
        "CHECK(is_archived IN (0, 1))"
    )
    connection.execute(COUNTS_SQL)
    install_dirty_table_tracking(connection)
