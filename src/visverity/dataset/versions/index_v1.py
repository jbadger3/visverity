"""Frozen durable definitions for index schema 1."""

from pathlib import Path
import sqlite3

TABLE_NAMES = (
    "users",
    "annotation_runs",
    "tags",
    "classes",
    "media",
    "media_tags",
    "media_class_counts",
    "dataset_traceability_logs",
    "dataset_splits",
)

CREATE_SQL = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL, email TEXT UNIQUE,
    is_active BOOLEAN NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE annotation_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'completed')),
    oxen_commit_hash TEXT, created_at TEXT NOT NULL, completed_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_active_run ON annotation_runs(status) WHERE status = 'active';
CREATE TABLE media (
    id INTEGER PRIMARY KEY, rel_path TEXT NOT NULL UNIQUE,
    media_type TEXT NOT NULL DEFAULT 'image' CHECK(media_type IN ('image', 'video')),
    width INTEGER, height INTEGER, extra_metadata JSONB, jsondata JSONB,
    annotation_status TEXT NOT NULL DEFAULT 'unstarted'
        CHECK(annotation_status IN ('unstarted', 'in_progress', 'done', 'skipped', 'review')),
    current_run_id INTEGER REFERENCES annotation_runs(id) ON DELETE SET NULL,
    annotator_id TEXT NOT NULL DEFAULT 'local_user', object_count INTEGER NOT NULL DEFAULT 0,
    has_annotations INTEGER GENERATED ALWAYS AS (object_count > 0) STORED,
    is_deleted INTEGER NOT NULL DEFAULT 0 CHECK(is_deleted IN (0, 1)), deleted_at TEXT,
    deleted_in_run_id INTEGER REFERENCES annotation_runs(id) ON DELETE SET NULL,
    deleted_commit_hash TEXT, deletion_reason TEXT, updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, color TEXT
);
CREATE TABLE media_tags (
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY(media_id, tag_id)
);
CREATE TABLE classes (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, color TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0, jsondata JSONB
);
CREATE TABLE media_class_counts (
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    count INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(media_id, class_id)
);
CREATE TABLE dataset_traceability_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    prev_oxen_commit_hash TEXT, oxen_commit_hash TEXT, timestamp TEXT NOT NULL,
    summary JSONB, previous_entry_hash TEXT, entry_hash TEXT NOT NULL UNIQUE
);
CREATE TABLE dataset_splits (
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    split TEXT NOT NULL CHECK(split IN ('train', 'val', 'test')),
    created_at TEXT NOT NULL, PRIMARY KEY(media_id, split)
);
"""

_V1_COLUMNS = {
    "users": "id user_id name email is_active created_at updated_at",
    "annotation_runs": "id name status oxen_commit_hash created_at completed_at",
    "media": (
        "id rel_path media_type width height extra_metadata jsondata annotation_status "
        "current_run_id annotator_id object_count has_annotations is_deleted deleted_at "
        "deleted_in_run_id deleted_commit_hash deletion_reason updated_at"
    ),
    "tags": "id name color",
    "media_tags": "media_id tag_id",
    "classes": "id name color sort_order jsondata",
    "media_class_counts": "media_id class_id count",
    "dataset_traceability_logs": (
        "id user_id prev_oxen_commit_hash oxen_commit_hash timestamp summary "
        "previous_entry_hash entry_hash"
    ),
    "dataset_splits": "media_id split created_at",
}
_V1_PRIMARY_KEYS = {
    "users": ("id",),
    "annotation_runs": ("id",),
    "media": ("id",),
    "tags": ("id",),
    "media_tags": ("media_id", "tag_id"),
    "classes": ("id",),
    "media_class_counts": ("media_id", "class_id"),
    "dataset_traceability_logs": ("id",),
    "dataset_splits": ("media_id", "split"),
}
_V1_ALLOWED_EXTRA_COLUMNS = {"media": {"checksum"}}
_V1_INTEGER_COLUMNS = {
    "users": "id",
    "annotation_runs": "id",
    "media": (
        "id width height current_run_id object_count has_annotations is_deleted "
        "deleted_in_run_id"
    ),
    "tags": "id",
    "media_tags": "media_id tag_id",
    "classes": "id sort_order",
    "media_class_counts": "media_id class_id count",
    "dataset_traceability_logs": "id",
    "dataset_splits": "media_id",
}
_V1_JSON_COLUMNS = {
    "media": "extra_metadata jsondata",
    "classes": "jsondata",
    "dataset_traceability_logs": "summary",
}
_V1_UNIQUE_COLUMNS = {
    "users": {("user_id",), ("email",)},
    "media": {("rel_path",)},
    "tags": {("name",)},
    "classes": {("name",)},
    "dataset_traceability_logs": {("entry_hash",)},
}
_V1_FOREIGN_KEYS = {
    "media": {
        ("current_run_id", "annotation_runs", "id", "SET NULL"),
        ("deleted_in_run_id", "annotation_runs", "id", "SET NULL"),
    },
    "media_tags": {
        ("media_id", "media", "id", "CASCADE"),
        ("tag_id", "tags", "id", "CASCADE"),
    },
    "media_class_counts": {
        ("media_id", "media", "id", "CASCADE"),
        ("class_id", "classes", "id", "CASCADE"),
    },
    "dataset_traceability_logs": {("user_id", "users", "user_id", "RESTRICT")},
    "dataset_splits": {("media_id", "media", "id", "CASCADE")},
}


def archive_columns(table: str) -> frozenset[str]:
    """Return recognized CSV columns for a schema-1 table."""
    return frozenset(_V1_COLUMNS[table].split()) | _V1_ALLOWED_EXTRA_COLUMNS.get(
        table, set()
    )


def validate(connection: sqlite3.Connection, path: Path) -> None:
    """Validate schema-1 durable tables without modifying the database."""
    for table, required in _V1_COLUMNS.items():
        columns = connection.execute(f'PRAGMA table_xinfo("{table}")').fetchall()
        names = {row[1] for row in columns}
        missing = set(required.split()) - names
        unexpected = (
            names - set(required.split()) - _V1_ALLOWED_EXTRA_COLUMNS.get(table, set())
        )
        primary_key = tuple(
            row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]
        )
        integer_columns = set(_V1_INTEGER_COLUMNS[table].split())
        json_columns = set(_V1_JSON_COLUMNS.get(table, "").split())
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
            for name in required.split()
        }
        wrong_type = any(
            row[2].upper() != expected_types[row[1]]
            for row in columns
            if row[1] in expected_types
        )
        if (
            missing
            or unexpected
            or wrong_type
            or primary_key != _V1_PRIMARY_KEYS[table]
        ):
            raise ValueError(
                f"Unrecognized dataset index structure in {path} (table {table}). "
                "The index was not modified; inspect it before recovery."
            )
        if (
            table == "media"
            and next(row[6] for row in columns if row[1] == "has_annotations") != 3
        ):
            raise ValueError(
                f"Unrecognized dataset index structure in {path} (media.has_annotations). "
                "The index was not modified; inspect it before recovery."
            )

    for table, expected in _V1_UNIQUE_COLUMNS.items():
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
                f"Unrecognized dataset index constraints in {path} (table {table}). "
                "The index was not modified; inspect it before recovery."
            )

    for table, expected in _V1_FOREIGN_KEYS.items():
        foreign_keys = {
            (row[3], row[2], row[4], row[6])
            for row in connection.execute(f'PRAGMA foreign_key_list("{table}")')
        }
        if not expected <= foreign_keys:
            raise ValueError(
                f"Unrecognized dataset index relationships in {path} (table {table}). "
                "The index was not modified; inspect it before recovery."
            )
