from contextlib import closing
import csv
import sqlite3

import orjson
import pytest

from visverity.annotation.codecs import annotation_to_json
from visverity.annotation.types import BBoxAnnotation
from visverity.projects import (
    archive_tracking,
    project as project_module,
    project_index,
)
from visverity.projects.format_versions import ComponentVersions, PROJECT_FORMATS
from visverity.projects.index_archive import ArchiveRecoveryError, file_record
from visverity.projects.index_version import (
    INDEX_SCHEMAS,
    IndexSchema,
    IndexVersionError,
    read_index_version,
)
from visverity.projects.migrations import index as index_migrations
from visverity.projects.migrations import project as project_migrations
from visverity.projects.project import Project
from visverity.projects.project_index import ProjectIndex
from visverity.projects.versions import index_v1, index_v2, index_v3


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

    index = ProjectIndex(path)
    try:
        with pytest.raises(IndexVersionError, match="Unrecognized project index"):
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
    legacy_index, tmp_path
):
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
            {"project_format_version": 2, "index_schema_version": 2, "files": files}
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
    restored = ProjectIndex(tmp_path / "restored.sqlite")
    try:
        restored.rehydrate(
            metadata,
            annotations_dir=annotations,
            historical=True,
            project_format_version=2,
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
    from visverity.projects import schema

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
    index = ProjectIndex(tmp_path / "new.sqlite")
    try:
        index.initialize()
        index.upsert_class(class_id=1, name="new", color=None)
        assert read_index_version(index._get_connection(), index._db_path) == 3
        assert index.list_classes()[0].name == "new"
    finally:
        index.close()


def test_failed_fresh_creation_does_not_leave_an_unversioned_partial_index(tmp_path):
    path = tmp_path / "new.sqlite"
    index = ProjectIndex(path)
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
    source = ProjectIndex(tmp_path / "source.sqlite")
    metadata = tmp_path / "metadata"
    try:
        source.initialize()
        source.upsert_class(class_id=7, name="preserved", color=None)
        source.archive(metadata)
    finally:
        source.close()
    monkeypatch.setattr(index_migrations, "INDEX_SCHEMA_VERSION", 4)
    monkeypatch.setattr(project_index, "INDEX_SCHEMA_VERSION", 4)
    monkeypatch.setattr(archive_tracking, "INDEX_SCHEMA_VERSION", 4)
    restored = ProjectIndex(tmp_path / "restored.sqlite")
    try:
        restored.rehydrate(
            metadata,
            historical=historical,
            project_format_version=3 if historical else None,
        )
        assert restored.list_classes()[0].name == "PRESERVED"
        assert read_index_version(restored._get_connection(), restored._db_path) == 4
        assert future_index[0] == [4]
    finally:
        restored.close()


def _legacy_project(path, legacy_archive):
    project = Project.create(path)
    project.save_classes([{"id": 7, "name": "unarchived"}])
    project.archive_project_index()
    legacy_archive(project.metadata_dir, 1)
    project.index_path.unlink()
    with sqlite3.connect(project.index_path) as connection:
        connection.executescript(index_v1.CREATE_SQL)
        connection.execute("PRAGMA user_version = 1")
        connection.execute("INSERT INTO classes(id, name) VALUES (7, 'unarchived')")
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    return project


@pytest.mark.parametrize("restore_backup", [False, True])
def test_project_upgrade_checkpoints_steps_and_keeps_one_original_backup(
    tmp_path, monkeypatch, restore_backup, legacy_archive
):
    project = _legacy_project(tmp_path / "project", legacy_archive)
    monkeypatch.setattr(project_module, "PROJECT_FORMAT_VERSION", 3)
    first = project_migrations.PROJECT_MIGRATIONS[1]
    second = project_migrations.PROJECT_MIGRATIONS[2]
    attempts = []

    def first_step(path):
        attempts.append(2)
        first(path)

    def interrupted_step(path):
        attempts.append(3)
        raise OSError("step three interrupted")

    monkeypatch.setitem(project_migrations.PROJECT_MIGRATIONS, 1, first_step)
    monkeypatch.setitem(project_migrations.PROJECT_MIGRATIONS, 2, interrupted_step)
    with pytest.raises(OSError, match="step three interrupted"):
        Project.open(project.path, allow_upgrade=True)
    workspace = project.path / ".visverity-recovery" / "upgrade"
    original_backup = (workspace / "index.sqlite").read_bytes()
    journal = orjson.loads((workspace / "ready.json").read_bytes())
    assert journal["source_version"] == 1
    assert journal["completed_version"] == 2
    assert journal["project_format_version"] == 3
    assert orjson.loads((workspace / "marker").read_bytes()) == {"version": 1}
    assert project.validate_project_descriptor() == 3
    project_uuid = project.uuid

    def finish_step(path):
        attempts.append(3)
        assert (workspace / "index.sqlite").read_bytes() == original_backup
        second(path)
        with sqlite3.connect(path / "project_index.sqlite") as connection:
            connection.execute("UPDATE classes SET name = 'migrated'")

    monkeypatch.setitem(project_migrations.PROJECT_MIGRATIONS, 2, finish_step)
    if restore_backup:
        project.index_path.write_bytes(b"corrupt")

    upgraded = Project.open(
        project.path, allow_upgrade=True, allow_recovery=restore_backup
    )

    assert attempts == ([2, 3, 2, 3] if restore_backup else [2, 3, 3])
    assert upgraded.load_classes()[0]["name"] == "migrated"
    assert upgraded.uuid == project_uuid
    assert (
        orjson.loads((project.metadata_dir / "manifest.jsonl").read_bytes())[
            "project_format_version"
        ]
        == 3
    )
    assert not workspace.exists()


def test_project_retry_after_checkpoint_failure_does_not_repeat_index_migration(
    tmp_path, monkeypatch, legacy_archive
):
    project = _legacy_project(tmp_path / "project", legacy_archive)
    migration = index_migrations.INDEX_MIGRATIONS[1]
    calls = []

    def migrate(connection):
        calls.append(True)
        migration(connection)

    monkeypatch.setitem(index_migrations.INDEX_MIGRATIONS, 1, migrate)
    write = project_migrations.write_json

    def interrupt(path, state):
        if state["completed_version"] == 2:
            raise OSError("checkpoint interrupted")
        write(path, state)

    with monkeypatch.context() as patch:
        patch.setattr(project_migrations, "write_json", interrupt)
        with pytest.raises(OSError, match="checkpoint interrupted"):
            Project.open(project.path, allow_upgrade=True)
    ready = project.path / ".visverity-recovery" / "upgrade" / "ready.json"
    assert orjson.loads(ready.read_bytes())["completed_version"] == 1
    with closing(sqlite3.connect(project.index_path)) as connection:
        assert read_index_version(connection, project.index_path) == 2

    upgraded = Project.open(project.path, allow_upgrade=True)

    assert calls == [True]
    assert upgraded.load_classes()[0]["name"] == "unarchived"


def test_missing_project_step_does_not_change_descriptor_or_create_backup(
    tmp_path, monkeypatch, legacy_archive
):
    project = _legacy_project(tmp_path / "project", legacy_archive)
    before = project.index_path.read_bytes()
    monkeypatch.delitem(project_migrations.PROJECT_MIGRATIONS, 2)
    with pytest.raises(ArchiveRecoveryError, match="Missing project migration 2 -> 3"):
        Project.open(project.path, allow_upgrade=True)
    assert project.validate_project_descriptor() == 1
    assert project.index_path.read_bytes() == before
    assert not project.upgrade_pending


@pytest.mark.parametrize("legacy_journal", [False, True])
def test_pending_upgrade_can_extend_to_a_newer_app_target(
    tmp_path, monkeypatch, legacy_journal, legacy_archive
):
    project = _legacy_project(tmp_path / "project", legacy_archive)

    def interrupt(*args, **kwargs):
        raise OSError("publication interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(ProjectIndex, "archive", interrupt)
        with pytest.raises(OSError, match="publication interrupted"):
            Project.open(project.path, allow_upgrade=True)
    workspace = project.path / ".visverity-recovery" / "upgrade"
    ready = workspace / "ready.json"
    original_backup = (workspace / "index.sqlite").read_bytes()
    if legacy_journal:
        state = orjson.loads(ready.read_bytes())
        state.pop("source_version")
        state.pop("completed_version")
        ready.write_bytes(orjson.dumps(state) + b"\n")
    monkeypatch.setitem(PROJECT_FORMATS, 4, ComponentVersions(3, 1, (3,)))
    monkeypatch.setattr(project_module, "PROJECT_FORMAT_VERSION", 4)
    attempts = []

    def next_step(path):
        attempts.append(4)
        assert (workspace / "index.sqlite").read_bytes() == original_backup
        assert orjson.loads((workspace / "marker").read_bytes()) == {"version": 1}

    monkeypatch.setitem(project_migrations.PROJECT_MIGRATIONS, 3, next_step)

    upgraded = Project.open(project.path, allow_upgrade=True)

    assert upgraded.load_classes()[0]["name"] == "unarchived"
    assert attempts == [4]
    assert upgraded.validate_project_descriptor() == 4
    assert not workspace.exists()
