from contextlib import closing
import sqlite3

import orjson
import pytest

from visverity.projects import (
    archive_tracking,
    project as project_module,
    project_index,
)
from visverity.projects.format_versions import ComponentVersions, PROJECT_FORMATS
from visverity.projects.index_archive import ArchiveRecoveryError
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
from visverity.projects.versions import index_v1, index_v2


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
        index_v2.validate(connection, path)
        if (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name = 'migration_record'"
            ).fetchone()
            is None
        ):
            raise ValueError("Missing version-3 migration result")

    def migrate(connection):
        attempts.append(3)
        connection.execute("CREATE TABLE migration_record (value TEXT NOT NULL)")
        connection.execute("INSERT INTO migration_record VALUES ('completed')")
        connection.execute("UPDATE classes SET name = upper(name)")

    monkeypatch.setitem(
        INDEX_SCHEMAS,
        3,
        IndexSchema(
            index_v2.CREATE_SQL
            + "CREATE TABLE migration_record (value TEXT NOT NULL);",
            index_v2.TABLE_NAMES,
            index_v2.archive_columns,
            validate,
        ),
    )
    monkeypatch.setitem(index_migrations.INDEX_MIGRATIONS, 2, migrate)
    return attempts, migrate


def test_index_steps_commit_in_order_and_are_not_repeated(legacy_index, future_index):
    connection, path = legacy_index
    attempts, _migrate = future_index

    index_migrations.migrate_index(connection, path, target=3)
    index_migrations.migrate_index(connection, path, target=3)

    assert read_index_version(connection, path) == 3
    assert connection.execute("SELECT name FROM classes").fetchone()[0] == "PRESERVED"
    assert set(
        row[0]
        for row in connection.execute("SELECT table_name FROM archive_dirty_tables")
    ) == set(index_v2.TABLE_NAMES)
    assert attempts == [3]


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
        patch.setitem(index_migrations.INDEX_MIGRATIONS, 2, interrupt)
        with pytest.raises((RuntimeError, IndexVersionError)):
            index_migrations.migrate_index(connection, path, target=3)
    assert read_index_version(connection, path) == 2
    assert connection.execute("SELECT name FROM classes").fetchone()[0] == "preserved"
    assert (
        connection.execute(
            "SELECT name FROM sqlite_master WHERE name = 'migration_record'"
        ).fetchone()
        is None
    )

    index_migrations.migrate_index(connection, path, target=3)

    assert read_index_version(connection, path) == 3
    assert (
        connection.execute("SELECT value FROM migration_record").fetchone()[0]
        == "completed"
    )
    assert len(attempts) == (2 if failure == "apply" else 1)


def test_missing_index_step_is_rejected_before_any_migration(
    legacy_index, future_index, monkeypatch
):
    connection, path = legacy_index
    monkeypatch.delitem(index_migrations.INDEX_MIGRATIONS, 2)
    with pytest.raises(IndexVersionError, match="Missing index migration 2 -> 3"):
        index_migrations.migrate_index(connection, path, target=3)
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
        index_migrations.migrate_index(connection, path, target=3)
    connection.rollback()
    index_migrations.migrate_index(connection, path, target=3)
    with pytest.raises(IndexVersionError, match="downgrade"):
        index_migrations.migrate_index(connection, path, target=2)
    assert read_index_version(connection, path) == 3


def test_historical_migration_ignores_new_current_versions_and_tables(
    legacy_index, future_index, monkeypatch
):
    from visverity.projects import schema

    connection, path = legacy_index
    monkeypatch.setattr(index_migrations, "INDEX_SCHEMA_VERSION", 3)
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
        assert read_index_version(index._get_connection(), index._db_path) == 2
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
        assert read_index_version(index._get_connection(), path) == 2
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
    (metadata / "manifest.jsonl").unlink()
    monkeypatch.setattr(index_migrations, "INDEX_SCHEMA_VERSION", 3)
    monkeypatch.setattr(project_index, "INDEX_SCHEMA_VERSION", 3)
    monkeypatch.setattr(archive_tracking, "INDEX_SCHEMA_VERSION", 3)
    restored = ProjectIndex(tmp_path / "restored.sqlite")
    try:
        if historical:
            annotations = tmp_path / "annotations"
            annotations.mkdir()
            (annotations / "orphan.jsonl").write_bytes(b"not-json\n")
            restored.rehydrate(
                metadata,
                historical=True,
                project_format_version=1,
                annotations_dir=annotations,
            )
        else:
            restored.rehydrate(metadata)
        assert restored.list_classes()[0].name == "PRESERVED"
        assert read_index_version(restored._get_connection(), restored._db_path) == 3
        assert future_index[0] == [3]
    finally:
        restored.close()


def _legacy_project(path):
    project = Project.create(path)
    project.save_classes([{"id": 7, "name": "unarchived"}])
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    (project.metadata_dir / "manifest.jsonl").unlink()
    return project


@pytest.mark.parametrize("restore_backup", [False, True])
def test_project_upgrade_checkpoints_steps_and_keeps_one_original_backup(
    tmp_path, monkeypatch, restore_backup
):
    project = _legacy_project(tmp_path / "project")
    monkeypatch.setitem(PROJECT_FORMATS, 3, ComponentVersions(2, 1, (1, 2)))
    monkeypatch.setattr(project_module, "PROJECT_FORMAT_VERSION", 3)
    first = project_migrations.PROJECT_MIGRATIONS[1]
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

    def finish_step(path):
        attempts.append(3)
        assert (workspace / "index.sqlite").read_bytes() == original_backup
        with sqlite3.connect(path / "project_index.sqlite") as connection:
            connection.execute("UPDATE classes SET name = 'migrated'")

    monkeypatch.setitem(project_migrations.PROJECT_MIGRATIONS, 2, finish_step)
    if restore_backup:
        project.index_path.write_bytes(b"corrupt")

    upgraded = Project.open(
        project.path, allow_upgrade=True, allow_recovery=restore_backup
    )

    assert attempts == ([2, 3, 2, 3] if restore_backup else [2, 3, 3])
    assert upgraded.classes[0]["name"] == "migrated"
    assert (
        orjson.loads((project.metadata_dir / "manifest.jsonl").read_bytes())[
            "project_format_version"
        ]
        == 3
    )
    assert not workspace.exists()


def test_project_retry_after_checkpoint_failure_does_not_repeat_index_migration(
    tmp_path, monkeypatch
):
    project = _legacy_project(tmp_path / "project")
    with sqlite3.connect(project.index_path) as connection:
        connection.execute("PRAGMA user_version = 1")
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
    assert upgraded.classes[0]["name"] == "unarchived"


def test_missing_project_step_does_not_change_descriptor_or_create_backup(
    tmp_path, monkeypatch
):
    project = _legacy_project(tmp_path / "project")
    before = project.index_path.read_bytes()
    monkeypatch.setitem(PROJECT_FORMATS, 3, ComponentVersions(2, 1, (1, 2)))
    monkeypatch.setattr(project_module, "PROJECT_FORMAT_VERSION", 3)
    with pytest.raises(ArchiveRecoveryError, match="Missing project migration 2 -> 3"):
        Project.open(project.path, allow_upgrade=True)
    assert project.validate_project_descriptor() == 1
    assert project.index_path.read_bytes() == before
    assert not project.upgrade_pending


@pytest.mark.parametrize("legacy_journal", [False, True])
def test_pending_upgrade_can_extend_to_a_newer_app_target(
    tmp_path, monkeypatch, legacy_journal
):
    project = _legacy_project(tmp_path / "project")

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
    monkeypatch.setitem(PROJECT_FORMATS, 3, ComponentVersions(2, 1, (1, 2)))
    monkeypatch.setattr(project_module, "PROJECT_FORMAT_VERSION", 3)
    attempts = []

    def next_step(path):
        attempts.append(3)
        assert (workspace / "index.sqlite").read_bytes() == original_backup
        assert orjson.loads((workspace / "marker").read_bytes()) == {"version": 1}

    monkeypatch.setitem(project_migrations.PROJECT_MIGRATIONS, 2, next_step)

    upgraded = Project.open(project.path, allow_upgrade=True)

    assert upgraded.classes[0]["name"] == "unarchived"
    assert attempts == [3]
    assert upgraded.validate_project_descriptor() == 3
    assert not workspace.exists()
