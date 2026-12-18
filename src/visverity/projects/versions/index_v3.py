"""Frozen durable definitions for representation-specific annotation counts."""

from pathlib import Path
import sqlite3

from visverity.projects.versions import index_v1, index_v2

TABLE_NAMES = index_v1.TABLE_NAMES

CLASSES_SQL = """
CREATE TABLE classes (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, color TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0, jsondata JSONB,
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK(is_archived IN (0, 1))
)
"""

COUNTS_SQL = """
CREATE TABLE media_class_counts (
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    annotation_type TEXT NOT NULL CHECK(annotation_type IN ('bbox', 'mask', 'polygon', 'keypoints', 'caption', 'image_class')),
    class_id INTEGER NOT NULL,
    class_reference_id INTEGER GENERATED ALWAYS AS (CASE WHEN annotation_type = 'caption' THEN NULL ELSE class_id END) VIRTUAL REFERENCES classes(id) ON DELETE RESTRICT,
    count INTEGER NOT NULL CHECK(count > 0),
    CHECK(annotation_type != 'caption' OR class_id = -1),
    PRIMARY KEY(media_id, annotation_type, class_id)
)
"""

_OLD_CLASSES_SQL = """CREATE TABLE classes (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, color TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0, jsondata JSONB
)"""
_OLD_COUNTS_SQL = """CREATE TABLE media_class_counts (
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    count INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(media_id, class_id)
)"""
CREATE_SQL = (
    index_v1.CREATE_SQL.replace(_OLD_CLASSES_SQL, CLASSES_SQL.strip())
    .replace(_OLD_COUNTS_SQL, COUNTS_SQL.strip())
    .replace(
        "id INTEGER PRIMARY KEY, rel_path TEXT NOT NULL UNIQUE,",
        "id INTEGER PRIMARY KEY, rel_path TEXT NOT NULL UNIQUE,\n"
        "    import_id TEXT, logical_path TEXT NOT NULL,\n"
        "    is_linked INTEGER NOT NULL DEFAULT 0 CHECK(is_linked IN (0, 1)),",
    )
    .replace(
        "annotator_id TEXT NOT NULL DEFAULT 'local_user', object_count INTEGER NOT NULL DEFAULT 0,\n"
        "    has_annotations INTEGER GENERATED ALWAYS AS (object_count > 0) STORED,",
        "annotator_id TEXT NOT NULL DEFAULT 'local_user',",
    )
    + index_v2.TRACKING_TABLE_SQL
    + ";CREATE INDEX idx_media_logical_path ON media(logical_path);"
)

_COLUMNS = dict(index_v1._V1_COLUMNS)
_COLUMNS["media"] = _COLUMNS["media"].replace("object_count has_annotations ", "")
_COLUMNS["media"] += " import_id logical_path is_linked"
_COLUMNS["classes"] += " is_archived"
_COLUMNS["media_class_counts"] = (
    "media_id annotation_type class_id class_reference_id count"
)
_INTEGER_COLUMNS = dict(index_v1._V1_INTEGER_COLUMNS)
_INTEGER_COLUMNS["media"] = _INTEGER_COLUMNS["media"].replace(
    "object_count has_annotations ", ""
)
_INTEGER_COLUMNS["media"] += " is_linked"
_INTEGER_COLUMNS["classes"] += " is_archived"
_INTEGER_COLUMNS["media_class_counts"] += " class_reference_id"
_PRIMARY_KEYS = dict(index_v1._V1_PRIMARY_KEYS)
_PRIMARY_KEYS["media_class_counts"] = ("media_id", "annotation_type", "class_id")
_UNIQUE_COLUMNS: dict[str, set[tuple[str, ...]]] = dict(index_v1._V1_UNIQUE_COLUMNS)


def archive_columns(table: str) -> frozenset[str]:
    """Return recognized CSV columns for a schema-3 table."""
    columns = set(_COLUMNS[table].split())
    if table == "media_class_counts":
        columns.remove("class_reference_id")
    return frozenset(columns) | index_v1._V1_ALLOWED_EXTRA_COLUMNS.get(table, set())


def validate(connection: sqlite3.Connection, path: Path) -> None:
    """Validate schema-3 durable tables and archive tracking."""
    for table, required in _COLUMNS.items():
        columns = connection.execute(f'PRAGMA table_xinfo("{table}")').fetchall()
        names = {row[1] for row in columns}
        required_names = set(required.split())
        primary_key = tuple(
            row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]
        )
        integer_columns = set(_INTEGER_COLUMNS[table].split())
        json_columns = set(index_v1._V1_JSON_COLUMNS.get(table, "").split())
        expected_types = {
            name: (
                "INTEGER"
                if name in integer_columns
                else "JSONB"
                if name in json_columns
                else "BOOLEAN"
                if table == "users" and name == "is_active"
                else "TEXT"
            )
            for name in required_names
        }
        if (
            required_names - names
            or names
            - required_names
            - index_v1._V1_ALLOWED_EXTRA_COLUMNS.get(table, set())
            or primary_key != _PRIMARY_KEYS[table]
            or any(
                row[2].upper() != expected_types[row[1]]
                for row in columns
                if row[1] in expected_types
            )
            or (
                table == "media_class_counts"
                and next(row[6] for row in columns if row[1] == "class_reference_id")
                != 2
            )
        ):
            raise ValueError(
                f"Unrecognized project index structure in {path} (table {table}). "
                "The index was not modified; inspect it before recovery."
            )

    for table, expected in _UNIQUE_COLUMNS.items():
        unique_columns = {
            tuple(
                row[2]
                for row in connection.execute(
                    "SELECT * FROM pragma_index_info(?)", (index[1],)
                )
            )
            for index in connection.execute(f'PRAGMA index_list("{table}")')
            if index[2] and not index[4]
        }
        if not expected <= unique_columns:
            raise ValueError(
                f"Unrecognized project index constraints in {path} (table {table}). "
                "The index was not modified; inspect it before recovery."
            )

    foreign_key_requirements = dict(index_v1._V1_FOREIGN_KEYS)
    foreign_key_requirements["media_class_counts"] = {
        ("media_id", "media", "id", "CASCADE"),
        ("class_reference_id", "classes", "id", "RESTRICT"),
    }
    for table, expected in foreign_key_requirements.items():
        foreign_keys = {
            (row[3], row[2], row[4], row[6])
            for row in connection.execute(f'PRAGMA foreign_key_list("{table}")')
        }
        if not expected <= foreign_keys:
            raise ValueError(
                f"Unrecognized project index relationships in {path} (table {table}). "
                "The index was not modified; inspect it before recovery."
            )

    tracking = connection.execute(
        'PRAGMA table_xinfo("archive_dirty_tables")'
    ).fetchall()
    if (
        len(tracking) != 1
        or tracking[0][1] != "table_name"
        or tracking[0][2].upper() != "TEXT"
        or tracking[0][3] != 1
        or tracking[0][5] != 1
    ):
        raise ValueError(
            f"Unrecognized project index tracking structure in {path}. "
            "The index was not modified; inspect it before recovery."
        )
