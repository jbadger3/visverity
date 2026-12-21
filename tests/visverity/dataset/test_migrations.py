from contextlib import closing
import csv
import sqlite3

import orjson
import pytest

from visverity.annotation.codecs import annotation_to_json
from visverity.annotation.types import BBoxAnnotation
from visverity.dataset import dataset as dataset_module
from visverity.dataset import dataset_index as dataset_index
from visverity.dataset import archive_tracking
from visverity.dataset.format_versions import ComponentVersions, DATASET_FORMATS
from visverity.dataset.index_archive import ArchiveRecoveryError, file_record
from visverity.dataset.index_version import (
    INDEX_SCHEMAS,
    IndexSchema,
    IndexVersionError,
    read_index_version,
)
from visverity.dataset.migrations import index as index_migrations
from visverity.dataset.migrations import dataset as dataset_migrations
from visverity.dataset.dataset import Dataset
from visverity.dataset.dataset_index import DatasetIndex
from visverity.dataset.versions import index_v1, index_v2, index_v3


@pytest.mark.parametrize(("source", "target"), [(1, 2), (2, 3), (3, 4)])
def test_dataset_migration_registry_rejects_legacy_project_formats(
    source: int, target: int
) -> None:
    with pytest.raises(ArchiveRecoveryError, match="Unsupported dataset migration"):
        dataset_migrations.check_dataset_migration_path(source, target)


@pytest.fixture
def legacy_index(tmp_path):
    path = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        connection.executescript(index_v1.CREATE_SQL)
        connection.execute("PRAGMA user_version = 1")
        connection.execute("INSERT INTO classes(id, name) VALUES (7, 'preserved')")
        yield connection, path


@pytest.fixture
def future_index(monkeypatch):
    attempts = []

    def validate(connection, path):
        index_v3.validate(connection, path)
        if (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name = 'migration_record'"
            ).fetchone()
            is None
        ):
            raise ValueError("Missing version-4 migration result")

    def migrate(connection):
        attempts.append(4)
        connection.execute("CREATE TABLE migration_record (value TEXT NOT NULL)")
        connection.execute("INSERT INTO migration_record VALUES ('completed')")
        connection.execute("UPDATE classes SET name = upper(name)")

    monkeypatch.setitem(
        INDEX_SCHEMAS,
        4,
        IndexSchema(
            index_v3.CREATE_SQL
            + "CREATE TABLE migration_record (value TEXT NOT NULL);",
            index_v3.TABLE_NAMES,
            index_v3.archive_columns,
            validate,
        ),
    )
    monkeypatch.setitem(index_migrations.INDEX_MIGRATIONS, 3, migrate)
    return attempts, migrate


def test_index_steps_commit_in_order_and_are_not_repeated(legacy_index, future_index):
    connection, path = legacy_index
    attempts, _migrate = future_index

    index_migrations.migrate_index(connection, path, target=4)
    index_migrations.migrate_index(connection, path, target=4)

    assert read_index_version(connection, path) == 4
    assert connection.execute("SELECT name FROM classes").fetchone()[0] == "PRESERVED"
    assert set(
        row[0]
        for row in connection.execute("SELECT table_name FROM archive_dirty_tables")
    ) == set(index_v2.TABLE_NAMES)
    assert attempts == [4]


def test_current_index_migration_preserves_class_references_and_counts(legacy_index):
    connection, path = legacy_index
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute(
        "INSERT INTO media(id, rel_path, object_count, updated_at) VALUES (1, 'media/a.png', 2, '2026-01-01')"
    )
    connection.execute(
        "INSERT INTO media_class_counts(media_id, class_id, count) VALUES (1, 7, 2)"
    )
    connection.execute(
        "CREATE TRIGGER test_classes_reference AFTER UPDATE ON media "
        "BEGIN SELECT name FROM classes LIMIT 1; END"
    )

    index_migrations.migrate_index(connection, path)

    assert read_index_version(connection, path) == 3
    assert tuple(
        connection.execute(
            "SELECT import_id, logical_path, is_linked FROM media"
        ).fetchone()
    ) == (None, "a.png", 0)
    assert tuple(
        connection.execute("SELECT id, name, is_archived FROM classes").fetchone()
    ) == (7, "preserved", 0)
    assert tuple(
        connection.execute("SELECT * FROM legacy_media_counts").fetchone()
    ) == (1, 2)
    assert tuple(
        connection.execute("SELECT * FROM legacy_class_counts").fetchone()
    ) == (1, 7, 2)
    assert connection.execute("SELECT * FROM media_class_counts").fetchall() == []
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert connection.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'test_classes_reference'"
    ).fetchone()


def test_previous_schema_3_is_rejected_before_initialization_changes_it(tmp_path):
    path = tmp_path / "previous-v3.sqlite"
    previous_sql = index_v3.CREATE_SQL.replace(
        "    import_id TEXT, logical_path TEXT NOT NULL,\n"
        "    is_linked INTEGER NOT NULL DEFAULT 0 CHECK(is_linked IN (0, 1)),\n",
        "",
    ).replace(
        "CREATE INDEX idx_media_logical_path ON media(logical_path);",
        "",
    )
    with sqlite3.connect(path) as connection:
        connection.executescript(previous_sql)
        connection.execute("PRAGMA user_version = 3")
        connection.execute("INSERT INTO media(id, rel_path) VALUES (1, 'media/a.png')")
        schema_before = connection.execute(
            "SELECT type, name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()

    index = DatasetIndex(path)
    try:
        with pytest.raises(IndexVersionError, match="Unrecognized dataset index"):
            index.initialize()
    finally:
        index.close()

    with sqlite3.connect(path) as connection:
        assert (
            connection.execute(
                "SELECT type, name, sql FROM sqlite_master ORDER BY type, name"
            ).fetchall()
            == schema_before
        )
        assert connection.execute("SELECT id, rel_path FROM media").fetchall() == [
            (1, "media/a.png")
        ]


def test_historical_schema_two_archive_rehydrates_without_source_changes(
    legacy_index, tmp_path, monkeypatch
):
    monkeypatch.setitem(DATASET_FORMATS, 5, ComponentVersions(3, 1, (2, 3)))
    connection, path = legacy_index
    index_migrations.migrate_index(connection, path, target=2)
    connection.execute(
        "INSERT INTO media(id, rel_path, object_count, updated_at) VALUES (1, 'media/a.png', 2, '2026-01-01')"
    )
    connection.execute(
        "INSERT INTO media_class_counts(media_id, class_id, count) VALUES (1, 7, 2)"
    )
    metadata = tmp_path / "metadata"
    metadata.mkdir()
    files = {}
    for table in index_v2.TABLE_NAMES:
        destination = metadata / f"{table}.csv"
        rows = connection.execute(f'SELECT * FROM "{table}"')
        with destination.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, delimiter="|")
            writer.writerow([column[0] for column in rows.description])
            writer.writerows(rows.fetchall())
        files[destination.name] = file_record(destination)
    (metadata / "manifest.jsonl").write_bytes(
        orjson.dumps(
            {"dataset_format_version": 5, "index_schema_version": 2, "files": files}
        )
        + b"\n"
    )
    before = {item.name: item.read_bytes() for item in metadata.iterdir()}
    annotations = tmp_path / "annotations"
    annotations.mkdir()
    annotation = annotations / "a.png.jsonl"
    annotation.write_bytes(
        b"".join(
            orjson.dumps(
                annotation_to_json(BBoxAnnotation(id=i, class_id=7, bbox=(0, 0, 1, 1)))
            )
            + b"\n"
            for i in (1, 2)
        )
    )
    annotation_before = annotation.read_bytes()
    restored = DatasetIndex(tmp_path / "restored.sqlite")
    try:
        restored.rehydrate(
            metadata,
            annotations_dir=annotations,
            historical=True,
            dataset_format_version=5,
        )
        assert restored.get_media(1).annotation_count == 2
        assert restored.list_classes()[0].name == "preserved"
    finally:
        restored.close()
    assert {item.name: item.read_bytes() for item in metadata.iterdir()} == before
    assert annotation.read_bytes() == annotation_before


@pytest.mark.parametrize("failure", ["apply", "validate"])
def test_failed_index_step_rolls_back_and_restarts_at_last_committed_version(
    legacy_index, future_index, monkeypatch, failure
):
    connection, path = legacy_index
    attempts, migrate = future_index

    def interrupt(connection):
        if failure == "apply":
            migrate(connection)
            raise RuntimeError("interrupted step")
        connection.execute("UPDATE classes SET name = 'must roll back'")

    with monkeypatch.context() as patch:
        patch.setitem(index_migrations.INDEX_MIGRATIONS, 3, interrupt)
        with pytest.raises((RuntimeError, IndexVersionError)):
            index_migrations.migrate_index(connection, path, target=4)
    assert read_index_version(connection, path) == 3
    assert connection.execute("SELECT name FROM classes").fetchone()[0] == "preserved"
    assert (
        connection.execute(
            "SELECT name FROM sqlite_master WHERE name = 'migration_record'"
        ).fetchone()
        is None
    )

    index_migrations.migrate_index(connection, path, target=4)

    assert read_index_version(connection, path) == 4
    assert (
        connection.execute("SELECT value FROM migration_record").fetchone()[0]
        == "completed"
    )
    assert len(attempts) == (2 if failure == "apply" else 1)


def test_missing_index_step_is_rejected_before_any_migration(
    legacy_index, future_index, monkeypatch
):
    connection, path = legacy_index
    monkeypatch.delitem(index_migrations.INDEX_MIGRATIONS, 3)
    with pytest.raises(IndexVersionError, match="Missing index migration 3 -> 4"):
        index_migrations.migrate_index(connection, path, target=4)
    assert read_index_version(connection, path) == 1
    assert (
        connection.execute(
            "SELECT name FROM sqlite_master WHERE name = 'archive_dirty_tables'"
        ).fetchone()
        is None
    )


def test_index_migrations_reject_downgrades_and_nested_transactions(
    legacy_index, future_index
):
    connection, path = legacy_index
    connection.execute("BEGIN")
    with pytest.raises(IndexVersionError, match="autocommit"):
        index_migrations.migrate_index(connection, path, target=4)
    connection.rollback()
    index_migrations.migrate_index(connection, path, target=4)
    with pytest.raises(IndexVersionError, match="downgrade"):
        index_migrations.migrate_index(connection, path, target=2)
    assert read_index_version(connection, path) == 4


def test_historical_migration_ignores_new_current_versions_and_tables(
    legacy_index, future_index, monkeypatch
):
    from visverity.dataset import schema

    connection, path = legacy_index
    monkeypatch.setattr(index_migrations, "INDEX_SCHEMA_VERSION", 4)
    monkeypatch.setattr(schema, "TABLE_NAMES", ("future_table",))

    index_migrations.migrate_index(connection, path, target=2)

    assert read_index_version(connection, path) == 2
    assert set(
        row[0]
        for row in connection.execute("SELECT table_name FROM archive_dirty_tables")
    ) == set(index_v2.TABLE_NAMES)
    assert future_index[0] == []


def test_fresh_indexes_do_not_run_historical_migrations(tmp_path, monkeypatch):
    def unexpected(_connection):
        pytest.fail("A fresh current index must not run a historical migration")

    monkeypatch.setitem(index_migrations.INDEX_MIGRATIONS, 1, unexpected)
    index = DatasetIndex(tmp_path / "new.sqlite")
    try:
        index.initialize()
        index.upsert_class(class_id=1, name="new", color=None)
        assert read_index_version(index._get_connection(), index._db_path) == 3
        assert index.list_classes()[0].name == "new"
    finally:
        index.close()


def test_failed_fresh_creation_does_not_leave_an_unversioned_partial_index(tmp_path):
    path = tmp_path / "new.sqlite"
    index = DatasetIndex(path)
    connection = index._get_connection()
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
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            index.initialize()
        assert not path.exists()
        index.initialize()
        assert read_index_version(index._get_connection(), path) == 3
    finally:
        index.close()


@pytest.mark.parametrize("historical", [False, True])
def test_rehydrate_imports_historical_schema_then_migrates(
    tmp_path, future_index, monkeypatch, historical
):
    source = DatasetIndex(tmp_path / "source.sqlite")
    metadata = tmp_path / "metadata"
    try:
        source.initialize()
        source.upsert_class(class_id=7, name="preserved", color=None)
        source.archive(metadata)
    finally:
        source.close()
    monkeypatch.setattr(index_migrations, "INDEX_SCHEMA_VERSION", 4)
    monkeypatch.setattr(dataset_index, "INDEX_SCHEMA_VERSION", 4)
    monkeypatch.setattr(archive_tracking, "INDEX_SCHEMA_VERSION", 4)
    restored = DatasetIndex(tmp_path / "restored.sqlite")
    try:
        restored.rehydrate(
            metadata,
            historical=historical,
            dataset_format_version=4 if historical else None,
        )
        assert restored.list_classes()[0].name == "PRESERVED"
        assert read_index_version(restored._get_connection(), restored._db_path) == 4
        assert future_index[0] == [4]
    finally:
        restored.close()


def _dataset_for_upgrade(path):
    dataset = Dataset.create(path)
    dataset.save_classes([{"id": 7, "name": "unarchived"}])
    dataset.archive_dataset_index()
    return dataset


@pytest.mark.parametrize("restore_backup", [False, True])
def test_dataset_upgrade_checkpoints_steps_and_keeps_one_original_backup(
    tmp_path, monkeypatch, restore_backup, advance_dataset_format
):
    dataset = _dataset_for_upgrade(tmp_path / "project")
    advance_dataset_format()
    monkeypatch.setitem(DATASET_FORMATS, 6, ComponentVersions(3, 1, (3,)))
    monkeypatch.setattr(dataset_module, "DATASET_FORMAT_VERSION", 6)
    attempts = []

    def first_step(path):
        attempts.append(5)

    def interrupted_step(path):
        attempts.append(6)
        raise OSError("step six interrupted")

    monkeypatch.setitem(dataset_migrations.DATASET_MIGRATIONS, 4, first_step)
    monkeypatch.setitem(dataset_migrations.DATASET_MIGRATIONS, 5, interrupted_step)
    with pytest.raises(OSError, match="step six interrupted"):
        Dataset.open(dataset.path, allow_upgrade=True)
    workspace = dataset.path / ".visverity-recovery" / "upgrade"
    original_backup = (workspace / "index.sqlite").read_bytes()
    journal = orjson.loads((workspace / "ready.json").read_bytes())
    assert journal["source_version"] == 4
    assert journal["completed_version"] == 5
    assert journal["dataset_format_version"] == 6
    assert orjson.loads((workspace / "marker").read_bytes())["version"] == 4
    assert dataset.validate_dataset_descriptor() == 6
    dataset_uuid = dataset.uuid

    def finish_step(path):
        attempts.append(6)
        assert (workspace / "index.sqlite").read_bytes() == original_backup
        with sqlite3.connect(path / "dataset_index.sqlite") as connection:
            connection.execute("UPDATE classes SET name = 'migrated'")

    monkeypatch.setitem(dataset_migrations.DATASET_MIGRATIONS, 5, finish_step)
    if restore_backup:
        dataset.index_path.write_bytes(b"corrupt")

    upgraded = Dataset.open(
        dataset.path, allow_upgrade=True, allow_recovery=restore_backup
    )

    assert attempts == ([5, 6, 5, 6] if restore_backup else [5, 6, 6])
    assert upgraded.load_classes()[0]["name"] == "migrated"
    assert upgraded.uuid == dataset_uuid
    assert (
        orjson.loads((dataset.metadata_dir / "manifest.jsonl").read_bytes())[
            "dataset_format_version"
        ]
        == 6
    )
    assert not workspace.exists()


def test_dataset_retry_after_checkpoint_failure_does_not_repeat_index_migration(
    tmp_path, monkeypatch, future_index, advance_dataset_format
):
    dataset = _dataset_for_upgrade(tmp_path / "project")
    advance_dataset_format()
    monkeypatch.setitem(DATASET_FORMATS, 5, ComponentVersions(4, 1, (4,)))
    monkeypatch.setattr(index_migrations, "INDEX_SCHEMA_VERSION", 4)
    monkeypatch.setattr(dataset_index, "INDEX_SCHEMA_VERSION", 4)
    monkeypatch.setattr(archive_tracking, "INDEX_SCHEMA_VERSION", 4)

    def migrate(path):
        index_path = path / "dataset_index.sqlite"
        with closing(sqlite3.connect(index_path, isolation_level=None)) as connection:
            index_migrations.migrate_index(connection, index_path, target=4)

    monkeypatch.setitem(dataset_migrations.DATASET_MIGRATIONS, 4, migrate)
    write = dataset_migrations.write_json

    def interrupt(path, state):
        if state["completed_version"] == 5:
            raise OSError("checkpoint interrupted")
        write(path, state)

    with monkeypatch.context() as patch:
        patch.setattr(dataset_migrations, "write_json", interrupt)
        with pytest.raises(OSError, match="checkpoint interrupted"):
            Dataset.open(dataset.path, allow_upgrade=True)
    ready = dataset.path / ".visverity-recovery" / "upgrade" / "ready.json"
    assert orjson.loads(ready.read_bytes())["completed_version"] == 4
    with closing(sqlite3.connect(dataset.index_path)) as connection:
        assert read_index_version(connection, dataset.index_path) == 4

    upgraded = Dataset.open(dataset.path, allow_upgrade=True)

    assert future_index[0] == [4]
    assert upgraded.load_classes()[0]["name"] == "UNARCHIVED"


def test_missing_dataset_step_does_not_change_descriptor_or_create_backup(
    tmp_path, monkeypatch, advance_dataset_format
):
    dataset = _dataset_for_upgrade(tmp_path / "project")
    advance_dataset_format()
    before = dataset.index_path.read_bytes()
    monkeypatch.delitem(dataset_migrations.DATASET_MIGRATIONS, 4)
    with pytest.raises(ArchiveRecoveryError, match="Missing dataset migration 4 -> 5"):
        Dataset.open(dataset.path, allow_upgrade=True)
    assert dataset.validate_dataset_descriptor() == 4
    assert dataset.index_path.read_bytes() == before
    assert not dataset.upgrade_pending


def test_pending_upgrade_can_extend_to_a_newer_app_target(
    tmp_path, monkeypatch, advance_dataset_format
):
    dataset = _dataset_for_upgrade(tmp_path / "project")
    advance_dataset_format()

    def interrupt(*args, **kwargs):
        raise OSError("publication interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(DatasetIndex, "archive", interrupt)
        with pytest.raises(OSError, match="publication interrupted"):
            Dataset.open(dataset.path, allow_upgrade=True)
    workspace = dataset.path / ".visverity-recovery" / "upgrade"
    original_backup = (workspace / "index.sqlite").read_bytes()
    monkeypatch.setitem(DATASET_FORMATS, 6, ComponentVersions(3, 1, (3,)))
    monkeypatch.setattr(dataset_module, "DATASET_FORMAT_VERSION", 6)
    attempts = []

    def next_step(path):
        attempts.append(6)
        assert (workspace / "index.sqlite").read_bytes() == original_backup
        assert orjson.loads((workspace / "marker").read_bytes())["version"] == 4

    monkeypatch.setitem(dataset_migrations.DATASET_MIGRATIONS, 5, next_step)

    upgraded = Dataset.open(dataset.path, allow_upgrade=True)

    assert upgraded.load_classes()[0]["name"] == "unarchived"
    assert attempts == [6]
    assert upgraded.validate_dataset_descriptor() == 6
    assert not workspace.exists()
