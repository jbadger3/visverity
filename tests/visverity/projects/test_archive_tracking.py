from pathlib import Path
import sqlite3

import pytest

from visverity.projects.archive_tracking import ensure_archive_tracking
from visverity.projects.index_version import read_index_version
from visverity.projects.migrations.index import migrate_index
from visverity.projects.project_index import ProjectIndex
from visverity.projects.schema import FTS_REBUILD_SQL, TABLE_NAMES
from visverity.projects.versions import index_v1


_INSERTS = {
    "users": (
        "INSERT INTO users(id, user_id, name) VALUES (?, ?, 'User')",
        lambda value: (value, f"user{value}"),
    ),
    "annotation_runs": (
        "INSERT INTO annotation_runs(id, name, status, created_at) "
        "VALUES (?, 'Run', 'completed', '2026-01-01')",
        lambda value: (value,),
    ),
    "tags": (
        "INSERT INTO tags(id, name) VALUES (?, ?)",
        lambda value: (value, f"tag{value}"),
    ),
    "classes": (
        "INSERT INTO classes(id, name) VALUES (?, ?)",
        lambda value: (value, f"class{value}"),
    ),
    "media": (
        "INSERT INTO media(id, rel_path, logical_path, updated_at) VALUES (?, ?, ?, '2026-01-01')",
        lambda value: (value, f"media/{value}.png", f"{value}.png"),
    ),
    "media_tags": (
        "INSERT INTO media_tags(media_id, tag_id) VALUES (?, 1)",
        lambda value: (value,),
    ),
    "media_class_counts": (
        "INSERT INTO media_class_counts(media_id, annotation_type, class_id, count) VALUES (?, 'bbox', 1, 1)",
        lambda value: (value,),
    ),
    "dataset_traceability_logs": (
        "INSERT INTO dataset_traceability_logs(id, user_id, timestamp, entry_hash) "
        "VALUES (?, 'user1', '2026-01-01', ?)",
        lambda value: (value, f"hash{value}"),
    ),
    "dataset_splits": (
        "INSERT INTO dataset_splits(media_id, split, created_at) "
        "VALUES (?, 'train', '2026-01-01')",
        lambda value: (value,),
    ),
}
_UPDATE_COLUMNS = {
    "users": "name",
    "annotation_runs": "name",
    "tags": "color",
    "classes": "color",
    "media": "updated_at",
    "media_tags": "tag_id",
    "media_class_counts": "count",
    "dataset_traceability_logs": "summary",
    "dataset_splits": "created_at",
}


@pytest.fixture
def index(tmp_path: Path):
    index = ProjectIndex(tmp_path / "index.sqlite")
    index.initialize()
    connection = index._get_connection()
    for table in TABLE_NAMES:
        statement, parameters = _INSERTS[table]
        connection.execute(statement, parameters(1))
    connection.execute(
        "INSERT INTO media(id, rel_path, logical_path, updated_at) VALUES (2, 'media/2.png', '2.png', '2026-01-01')"
    )
    connection.execute("DELETE FROM archive_dirty_tables")
    yield index
    index.close()


@pytest.mark.parametrize("table", TABLE_NAMES)
@pytest.mark.parametrize("operation", ["insert", "update", "delete"])
def test_archived_table_mutations_mark_dirty(index: ProjectIndex, table, operation):
    connection = index._get_connection()
    if operation == "insert":
        if table == "media":
            connection.execute("DELETE FROM media WHERE id = 2")
            connection.execute("DELETE FROM archive_dirty_tables")
        statement, parameters = _INSERTS[table]
        connection.execute(statement, parameters(2))
    elif operation == "update":
        column = _UPDATE_COLUMNS[table]
        connection.execute(f"UPDATE {table} SET {column} = {column}")
    else:
        if table == "classes":
            connection.execute("DELETE FROM media_class_counts")
            connection.execute("DELETE FROM archive_dirty_tables")
        if table == "users":
            connection.execute("DELETE FROM dataset_traceability_logs")
            connection.execute("DELETE FROM archive_dirty_tables")
        connection.execute(f"DELETE FROM {table}")

    assert table in index.dirty_archive_tables()
    assert index.archive_needs_refresh()


def test_dirty_markers_rollback_with_data(index: ProjectIndex):
    assert not index.archive_needs_refresh()
    with pytest.raises(RuntimeError, match="abort"):
        with index.transaction():
            index.upsert_class(class_id=3, name="rolled back", color=None)
            assert index.archive_needs_refresh()
            raise RuntimeError("abort")

    assert index.dirty_archive_tables() == frozenset()
    assert all(record.id != 3 for record in index.list_classes())

    with pytest.raises(sqlite3.IntegrityError):
        index._get_connection().execute("INSERT INTO tags(name) VALUES ('tag1')")
    assert not index.archive_needs_refresh()


@pytest.mark.parametrize("change", ["archive", "color", "unchanged"])
def test_class_replacement_avoids_unnecessary_media_updates(
    index: ProjectIndex, change: str
) -> None:
    connection = index._get_connection()
    index.replace_classes([{"id": 1, "name": "Cat"}, {"id": 2, "name": "Dog"}])
    index.replace_media_class_counts(2, {("bbox", 2): 1})
    connection.execute("CREATE TEMP TABLE media_updates (id INTEGER)")
    connection.execute(
        "CREATE TEMP TRIGGER record_media_update AFTER UPDATE ON media "
        "BEGIN INSERT INTO media_updates VALUES (NEW.id); END"
    )
    connection.execute("DELETE FROM archive_dirty_tables")
    classes = [record.to_dict() for record in index.list_classes()]
    if change == "archive":
        classes[0]["is_archived"] = True
    elif change == "color":
        classes[0]["color"] = "#123456"
    index.replace_classes(classes)

    assert connection.execute("SELECT id FROM media_updates").fetchall() == []
    assert index.dirty_archive_tables() == (
        frozenset() if change == "unchanged" else frozenset({"classes"})
    )


def test_class_rename_refreshes_only_media_with_that_class(index: ProjectIndex) -> None:
    connection = index._get_connection()
    index.replace_classes([{"id": 1, "name": "Cat"}, {"id": 2, "name": "Dog"}])
    index.replace_media_class_counts(2, {("bbox", 2): 1})
    connection.execute("CREATE TEMP TABLE media_updates (id INTEGER)")
    connection.execute(
        "CREATE TEMP TRIGGER record_media_update AFTER UPDATE ON media "
        "BEGIN INSERT INTO media_updates VALUES (NEW.id); END"
    )
    classes = [record.to_dict() for record in index.list_classes()]
    classes[0]["name"] = "Tiger"
    index.replace_classes(classes)
    assert [row[0] for row in connection.execute("SELECT id FROM media_updates")] == [1]
    assert (
        connection.execute(
            "SELECT rowid FROM media_fts WHERE media_fts MATCH 'Tiger'"
        ).fetchone()[0]
        == 1
    )


def test_set_class_archived_is_idempotent_and_requires_existing_class(
    index: ProjectIndex,
) -> None:
    index.set_class_archived(1, True)
    assert index.dirty_archive_tables() == frozenset({"classes"})
    connection = index._get_connection()
    assert (
        connection.execute(
            "SELECT json_type(jsondata, '$.is_archived') FROM classes WHERE id = 1"
        ).fetchone()[0]
        == "true"
    )
    connection.execute("DELETE FROM archive_dirty_tables")
    index.set_class_archived(1, True)
    assert not index.dirty_archive_tables()
    with pytest.raises(ValueError, match="Class 999 does not exist"):
        index.set_class_archived(999, True)
    assert not index.dirty_archive_tables()


def test_cascade_marks_child_tables_dirty(index):
    index._get_connection().execute("DELETE FROM media WHERE id = 1")
    assert {"media", "media_tags", "media_class_counts", "dataset_splits"} <= (
        index.dirty_archive_tables()
    )


def test_dirty_state_persists_without_redirtying_on_reopen(index, tmp_path):
    index.upsert_class(class_id=3, name="persisted", color=None)
    expected = index.dirty_archive_tables()
    index.close()
    reopened = ProjectIndex(tmp_path / "index.sqlite")
    try:
        reopened.initialize()
        assert reopened.dirty_archive_tables() == expected
    finally:
        reopened.close()


def test_clean_state_stays_clean_on_reopen(index, tmp_path):
    index.close()
    reopened = ProjectIndex(tmp_path / "index.sqlite")
    try:
        reopened.initialize()
        assert not reopened.archive_needs_refresh()
    finally:
        reopened.close()


@pytest.mark.parametrize("version", [0, 1])
def test_legacy_upgrade_preserves_data_and_marks_every_table(tmp_path, version):
    path = tmp_path / "index.sqlite"
    with sqlite3.connect(path) as connection:
        connection.executescript(index_v1.CREATE_SQL)
        connection.execute(f"PRAGMA user_version = {version}")
        connection.execute("INSERT INTO classes(id, name) VALUES (7, 'local')")
        assert read_index_version(connection, path) == 1
        assert connection.execute("PRAGMA user_version").fetchone()[0] == version

    index = ProjectIndex(path, allow_pending_rebuild=True)
    try:
        index.initialize()
        index.rebuild_legacy_annotations(tmp_path / "annotations")
        assert index.list_classes()[0].name == "local"
        assert index.dirty_archive_tables() == frozenset(TABLE_NAMES)
        assert index._get_connection().execute("PRAGMA user_version").fetchone()[0] == 3
    finally:
        index.close()


def test_upgrade_failure_rolls_back_tracking_and_version(tmp_path):
    path = tmp_path / "index.sqlite"
    with sqlite3.connect(path, isolation_level=None) as connection:
        connection.executescript(index_v1.CREATE_SQL)
        connection.execute("PRAGMA user_version = 1")
        connection.set_authorizer(
            lambda action, arg1, arg2, _db, _source: (
                sqlite3.SQLITE_DENY
                if action == sqlite3.SQLITE_PRAGMA
                and arg1 == "user_version"
                and arg2 is not None
                else sqlite3.SQLITE_OK
            )
        )
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            migrate_index(connection, path)
        connection.set_authorizer(None)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE '%archive_dirty%'"
            ).fetchall()
            == []
        )


def test_damaged_version_two_tracking_structure_is_rejected(index, tmp_path):
    from visverity.projects.index_version import IndexVersionError

    connection = index._get_connection()
    connection.execute("ALTER TABLE archive_dirty_tables RENAME TO invalid_tracking")
    index.close()
    path = tmp_path / "index.sqlite"
    before = path.read_bytes()
    reopened = ProjectIndex(path)
    with pytest.raises(IndexVersionError, match="tracking structure"):
        reopened.dirty_archive_tables()
    assert path.read_bytes() == before


def test_missing_tracking_trigger_marks_every_table_before_writes(index, tmp_path):
    index._get_connection().execute("DROP TRIGGER trg_archive_dirty_tags_insert")
    index.close()
    reopened = ProjectIndex(tmp_path / "index.sqlite")
    try:
        assert reopened.dirty_archive_tables() == frozenset(TABLE_NAMES)
        connection = reopened._get_connection()
        connection.execute("DELETE FROM archive_dirty_tables")
        connection.execute("INSERT INTO tags(name) VALUES ('repaired')")
        assert reopened.dirty_archive_tables() == {"tags"}
    finally:
        reopened.close()


def test_tracking_repair_never_stamps_a_schema_version(index):
    connection = index._get_connection()
    connection.execute("DROP TRIGGER trg_archive_dirty_tags_insert")
    connection.set_authorizer(
        lambda action, arg1, arg2, _db, _source: (
            sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_PRAGMA
            and arg1 == "user_version"
            and arg2 is not None
            else sqlite3.SQLITE_OK
        )
    )
    try:
        ensure_archive_tracking(connection, index._db_path)
        assert read_index_version(connection, index._db_path) == 3
        assert index.dirty_archive_tables() == frozenset(TABLE_NAMES)
    finally:
        connection.set_authorizer(None)


def test_derived_maintenance_does_not_dirty_archived_tables(index):
    index.recompute_summary_stats()
    index._get_connection().execute(
        "INSERT INTO media_fts(media_fts) VALUES ('delete-all')"
    )
    index._get_connection().execute(FTS_REBUILD_SQL)
    assert not index.archive_needs_refresh()


def test_archive_clears_markers_and_excludes_local_state(index, tmp_path):
    index.upsert_class(class_id=3, name="exported", color=None)
    metadata = tmp_path / "metadata"
    index.archive(metadata)
    assert {path.stem for path in metadata.glob("*.csv")} == set(TABLE_NAMES)
    assert not index.dirty_archive_tables()

    restored = ProjectIndex(tmp_path / "restored.sqlite")
    try:
        restored.rehydrate(metadata)
        assert not restored.archive_needs_refresh()
        connection = restored._get_connection()
        connection.execute("INSERT INTO tags(name) VALUES ('restored')")
        assert restored.dirty_archive_tables() == {"tags"}
    finally:
        restored.close()


@pytest.mark.parametrize("historical", [False, True])
@pytest.mark.parametrize("archive_kind", ["canonical", "alternate"])
def test_rehydration_baselines_only_matching_canonical_archive(
    index, tmp_path, historical, archive_kind
):
    metadata = tmp_path / (
        "alternate-metadata" if archive_kind == "alternate" else "metadata"
    )
    index.archive(metadata)
    before = {path.name: path.read_bytes() for path in metadata.iterdir()}

    index.rehydrate(metadata, historical=historical)

    assert index.archive_needs_refresh() == (archive_kind != "canonical")
    if archive_kind == "canonical":
        index.archive(metadata)
    assert {path.name: path.read_bytes() for path in metadata.iterdir()} == before


def test_new_index_and_failed_export_stay_dirty(tmp_path):
    index = ProjectIndex(tmp_path / "index.sqlite")
    try:
        index.initialize()
        assert index.dirty_archive_tables() == frozenset(TABLE_NAMES)
        destination = tmp_path / "not-a-directory"
        destination.write_text("block export", encoding="utf-8")
        with pytest.raises(FileExistsError):
            index.archive(destination)
        assert index.dirty_archive_tables() == frozenset(TABLE_NAMES)
    finally:
        index.close()
