from __future__ import annotations

import csv
from pathlib import Path
import sqlite3

import orjson
import pytest

from visverity.projects.project_index import ProjectIndex
from visverity.projects.format_versions import (
    INDEX_SCHEMA_VERSION,
    PROJECT_FORMAT_VERSION,
)
from visverity.projects.schema import TABLE_NAMES
from visverity.projects import index_archive as archives
from visverity.projects.versions import index_v1


def _index(db_path: Path) -> ProjectIndex:
    index = ProjectIndex(db_path)
    index.initialize()
    return index


def _legacy_archive(path: Path) -> None:
    path.mkdir()
    with sqlite3.connect(":memory:") as connection:
        connection.executescript(index_v1.CREATE_SQL)
        for table in index_v1.TABLE_NAMES:
            rows = connection.execute(f'SELECT * FROM "{table}"')
            with (path / f"{table}.csv").open(
                "w", newline="", encoding="utf-8"
            ) as handle:
                writer = csv.writer(handle, delimiter="|")
                writer.writerow([column[0] for column in rows.description])
                writer.writerows(rows)


def _interrupt_publication(monkeypatch, after: int) -> None:
    replace = Path.replace
    replaced = 0

    def interrupt(path, target):
        nonlocal replaced
        result = replace(path, target)
        if path.name == "publish.tmp":
            replaced += 1
            if replaced == after:
                raise OSError("simulated publication interruption")
        return result

    monkeypatch.setattr(Path, "replace", interrupt)


def _populate(index: ProjectIndex) -> None:
    index.upsert_class(class_id=1, name="car", color="#ff0000")
    index.upsert_class(class_id=2, name="truck", color="#00ff00")
    media_a = index.upsert_media(rel_path="media/a.png", width=640, height=480)
    media_b = index.upsert_media(rel_path="media/b.png", width=320, height=240)
    run_id = index.create_annotation_run(name="run-1")
    index.set_annotation_state(media_a, status="done", run_id=run_id)
    index.set_annotation_state(media_b, status="in_progress", run_id=run_id)
    index.replace_media_class_counts(media_a, {("bbox", 1): 2})
    index.replace_media_class_counts(media_b, {("bbox", 2): 1})
    conn = index._get_connection()
    conn.execute(
        "INSERT INTO dataset_splits(media_id, split, created_at) VALUES (?, 'train', datetime('now'))",
        (media_a,),
    )
    index.record_audit_event(
        user_id="local_user",
        oxen_commit_hash="commit-1",
        summary={"object_count": 2},
        timestamp="2026-09-18T12:00:00+00:00",
    )
    index.record_audit_event(
        user_id="local_user",
        oxen_commit_hash="commit-2",
        summary={"object_count": 1},
        timestamp="2026-09-19T12:00:00+00:00",
    )


def test_archive_creates_export_dir_and_writes_non_empty_tables(tmp_path: Path) -> None:
    index = _index(tmp_path / "project_index.sqlite")
    try:
        _populate(index)
        export_dir = tmp_path / "metadata"
        assert not export_dir.exists()

        index.archive(export_dir=export_dir)

        assert export_dir.exists()
        assert (export_dir / "media.csv").exists()
        assert (export_dir / "classes.csv").exists()
        assert (export_dir / "dataset_traceability_logs.csv").exists()
        # tables with no rows (e.g. annotation_runs was populated, users was auto-inserted by audit event) are skipped only when truly empty
        assert not (export_dir / "dataset_summary_stats.csv").exists()
    finally:
        index.close()


def test_archive_then_rehydrate_round_trips_all_tables(tmp_path: Path) -> None:
    source = _index(tmp_path / "source.sqlite")
    try:
        _populate(source)
        export_dir = tmp_path / "metadata"
        source.archive(export_dir=export_dir)
    finally:
        source.close()

    target = ProjectIndex(tmp_path / "rehydrated.sqlite")
    target.rehydrate(export_dir)
    try:
        media_a = target.find_media_by_rel_path("media/a.png")
        media_b = target.find_media_by_rel_path("media/b.png")
        assert (
            media_a is not None
            and media_a.annotation_status == "done"
            and media_a.annotation_count == 2
        )
        assert (
            media_b is not None
            and media_b.annotation_status == "in_progress"
            and media_b.annotation_count == 1
        )

        classes = {record.id: record.name for record in target.list_classes()}
        assert classes == {1: "car", 2: "truck"}

        conn = target._get_connection()
        class_count_row = conn.execute(
            "SELECT count FROM media_class_counts WHERE media_id = ? AND class_id = 1",
            (media_a.id,),
        ).fetchone()
        assert class_count_row is not None and class_count_row[0] == 2

        split_row = conn.execute(
            "SELECT split FROM dataset_splits WHERE media_id = ?", (media_a.id,)
        ).fetchone()
        assert split_row is not None and split_row[0] == "train"

        audit_rows = conn.execute(
            "SELECT oxen_commit_hash, previous_entry_hash, entry_hash FROM dataset_traceability_logs ORDER BY id"
        ).fetchall()
        assert [row[0] for row in audit_rows] == ["commit-1", "commit-2"]
        assert audit_rows[0][1] is None
        assert audit_rows[1][1] == audit_rows[0][2]

        fts_row = conn.execute(
            "SELECT rowid FROM media_fts WHERE media_fts MATCH 'media'"
        ).fetchall()
        assert any(row[0] == media_a.id for row in fts_row)

        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        target.close()


def test_archived_class_survives_csv_round_trip(tmp_path: Path) -> None:
    source = _index(tmp_path / "source.sqlite")
    export_dir = tmp_path / "metadata"
    try:
        source.replace_classes(
            [{"id": 7, "name": "person", "color": "#123456", "custom": {"pose": 2}}]
        )
        media_id = source.upsert_media(rel_path="media/a.png")
        source.replace_media_class_counts(
            media_id, {("bbox", 7): 2, ("keypoints", 7): 1}
        )
        source.set_class_archived(7, True)
        source.archive(export_dir=export_dir)
    finally:
        source.close()

    target = ProjectIndex(tmp_path / "rehydrated.sqlite")
    target.rehydrate(export_dir)
    try:
        expected_class = {
            "id": 7,
            "name": "person",
            "color": "#123456",
            "sort_order": 0,
            "is_archived": True,
            "custom": {"pose": 2},
        }
        assert [record.to_dict() for record in target.list_classes()] == [
            expected_class
        ]
        assert target.get_media(media_id).annotation_count == 3
        counts = (
            target._get_connection()
            .execute(
                "SELECT annotation_type, class_id, count FROM media_class_counts "
                "WHERE media_id = ? ORDER BY annotation_type",
                (media_id,),
            )
            .fetchall()
        )
        assert [tuple(row) for row in counts] == [("bbox", 7, 2), ("keypoints", 7, 1)]

        target.set_class_archived(7, False)
        expected_class["is_archived"] = False
        assert [record.to_dict() for record in target.list_classes()] == [
            expected_class
        ]
        assert target.get_media(media_id).annotation_count == 3
        assert (
            target._get_connection().execute("PRAGMA foreign_key_check").fetchall()
            == []
        )
    finally:
        target.close()


def test_import_identity_survives_archive_and_restore(tmp_path: Path) -> None:
    source = _index(tmp_path / "source.sqlite")
    try:
        media_id = source.upsert_media(rel_path="media/identity/image.png")
        source._get_connection().execute(
            "UPDATE media SET import_id = ?, logical_path = ?, is_linked = 1 WHERE id = ?",
            ("c6d62b36-f813-412f-9591-cc8fb68d26c9", "images/image.png", media_id),
        )
        export_dir = tmp_path / "metadata"
        source.archive(export_dir=export_dir)
    finally:
        source.close()

    target = ProjectIndex(tmp_path / "rehydrated.sqlite")
    target.rehydrate(export_dir)
    try:
        media = target.get_media(media_id)
        assert media is not None
        assert media.import_id == "c6d62b36-f813-412f-9591-cc8fb68d26c9"
        assert media.logical_path == "images/image.png"
        assert media.is_linked
        target.delete_media(media_id)
        target.purge_media_by_rel_path("media/identity/image.png")
        target.restore_media(media)
        restored = target.get_media(media_id)
        assert restored is not None
        assert restored.import_id == media.import_id
        assert restored.logical_path == media.logical_path
        assert restored.is_linked
    finally:
        target.close()


def test_rehydrate_discards_preexisting_database_file(tmp_path: Path) -> None:
    source = _index(tmp_path / "source.sqlite")
    export_dir = tmp_path / "metadata"
    try:
        _populate(source)
        source.archive(export_dir=export_dir)
    finally:
        source.close()

    stale_db_path = tmp_path / "stale.sqlite"
    stale = _index(stale_db_path)
    try:
        stale.upsert_media(rel_path="media/stale-only.png")
    finally:
        stale.close()

    target = ProjectIndex(stale_db_path)
    target.rehydrate(export_dir)
    try:
        assert target.find_media_by_rel_path("media/stale-only.png") is None
        assert target.find_media_by_rel_path("media/a.png") is not None
    finally:
        target.close()


def test_archive_and_rehydrate_empty_index_round_trips_cleanly(tmp_path: Path) -> None:
    source = _index(tmp_path / "empty.sqlite")
    export_dir = tmp_path / "metadata"
    try:
        source.archive(export_dir=export_dir)
    finally:
        source.close()

    assert export_dir.exists()
    assert {path.stem for path in export_dir.glob("*.csv")} == set(TABLE_NAMES)
    for table_name in TABLE_NAMES:
        assert len((export_dir / f"{table_name}.csv").read_text().splitlines()) == 1

    target = ProjectIndex(tmp_path / "rehydrated-empty.sqlite")
    target.rehydrate(export_dir)
    try:
        assert target.total_media() == 0
        assert target.list_classes() == []
    finally:
        target.close()


def test_archive_and_rehydrate_respect_small_chunk_size(tmp_path: Path) -> None:
    source = _index(tmp_path / "chunked.sqlite")
    export_dir = tmp_path / "metadata"
    try:
        paths = [f"media/画像-café-{index_offset}.png" for index_offset in range(5)]
        for path in paths:
            source.upsert_media(rel_path=path)
        source.archive(export_dir=export_dir, chunk_size=2)
        csv = (export_dir / "media.csv").read_text(encoding="utf-8")
        assert all(path in csv for path in paths)
    finally:
        source.close()

    target = ProjectIndex(tmp_path / "rehydrated-chunked.sqlite")
    target.rehydrate(export_dir)
    try:
        assert target.total_media() == 5
        for path in paths:
            assert target.find_media_by_rel_path(path) is not None
    finally:
        target.close()


def test_sync_file_uses_a_writable_handle(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "data"
    path.write_bytes(b"data")
    synced = []

    def fsync(fd: int) -> None:
        import os

        assert os.write(fd, b"") == 0
        synced.append(True)

    monkeypatch.setattr(archives.os, "fsync", fsync)
    archives.sync_file(path)
    assert synced == [True]
    assert path.read_bytes() == b"data"


def test_archive_overwrites_stale_rows_when_table_becomes_empty(tmp_path: Path) -> None:
    source = _index(tmp_path / "source.sqlite")
    export_dir = tmp_path / "metadata"
    try:
        source.upsert_media(rel_path="media/a.png")
        source.archive(export_dir)
        source._get_connection().execute("DELETE FROM media")
        source.archive(export_dir)
    finally:
        source.close()

    assert len((export_dir / "media.csv").read_text().splitlines()) == 1
    target = ProjectIndex(tmp_path / "target.sqlite")
    try:
        target.rehydrate(export_dir)
        assert target.total_media() == 0
    finally:
        target.close()


def test_rehydrate_defers_indexes_and_triggers_then_restores_them(
    tmp_path: Path,
) -> None:
    source = _index(tmp_path / "source.sqlite")
    export_dir = tmp_path / "metadata"
    try:
        _populate(source)
        connection = source._get_connection()
        connection.execute("INSERT INTO tags(name) VALUES ('vehicle')")
        connection.execute("INSERT INTO media_tags(media_id, tag_id) VALUES (1, 1)")
        connection.execute("UPDATE media SET updated_at = '2026-01-01' WHERE id = 1")
        expected_schema = [
            tuple(row)
            for row in connection.execute(
                "SELECT type, name, sql FROM sqlite_master WHERE type IN ('trigger', 'index') ORDER BY type, name"
            )
        ]
        source.archive(export_dir)
    finally:
        source.close()

    class InspectingIndex(ProjectIndex):
        def rehydrate_table(self, table_name, import_dir, cursor, chunk_size=100_000):
            assert (
                cursor.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger'"
                ).fetchone()[0]
                == 0
            )
            assert (
                cursor.execute(
                    "SELECT 1 FROM sqlite_master WHERE name = 'idx_media_status'"
                ).fetchone()
                is None
            )
            assert (
                cursor.execute(
                    "SELECT 1 FROM sqlite_master WHERE name = 'idx_active_run'"
                ).fetchone()
                is not None
            )
            assert cursor.execute("PRAGMA cache_size").fetchone()[0] == -65536
            super().rehydrate_table(table_name, import_dir, cursor, chunk_size=1)

    target = InspectingIndex(tmp_path / "target.sqlite")
    target.rehydrate(export_dir)
    try:
        connection = target._get_connection()
        assert [
            tuple(row)
            for row in connection.execute(
                "SELECT type, name, sql FROM sqlite_master WHERE type IN ('trigger', 'index') ORDER BY type, name"
            )
        ] == expected_schema
        assert tuple(
            connection.execute(
                "SELECT total_media, total_active_media, total_annotations FROM dataset_summary_stats"
            ).fetchone()
        ) == (2, 2, 3)
        assert (
            connection.execute("SELECT updated_at FROM media WHERE id = 1").fetchone()[
                0
            ]
            == "2026-01-01"
        )
        assert (
            connection.execute(
                "SELECT EXISTS(SELECT 1 FROM media_class_counts WHERE media_id = 1)"
            ).fetchone()[0]
            == 1
        )
        assert [
            row[0]
            for row in connection.execute(
                "SELECT rowid FROM media_fts WHERE media_fts MATCH 'vehicle'"
            )
        ] == [1]
        connection.execute("INSERT INTO tags(name) VALUES ('newtag')")
        connection.execute("INSERT INTO media_tags(media_id, tag_id) VALUES (2, 2)")
        assert [
            row[0]
            for row in connection.execute(
                "SELECT rowid FROM media_fts WHERE media_fts MATCH 'newtag'"
            )
        ] == [2]
        index_counts = {("bbox", 1): 5}
        target.replace_media_class_counts(1, index_counts)
        connection.execute("UPDATE media SET is_deleted = 1 WHERE id = 1")
        assert tuple(
            connection.execute(
                "SELECT total_media, total_active_media, total_annotations FROM dataset_summary_stats"
            ).fetchone()
        ) == (2, 1, 1)
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM media_fts WHERE rowid = 1"
            ).fetchone()[0]
            == 0
        )
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        target.close()


def test_rehydrate_removes_incomplete_database_after_invalid_import(
    tmp_path: Path,
) -> None:
    metadata = tmp_path / "metadata"
    _legacy_archive(metadata)
    (metadata / "media.csv").write_text(
        "id|rel_path|media_type\n1|media/a.png|invalid\n"
    )
    path = tmp_path / "target.sqlite"
    target = ProjectIndex(path)

    with pytest.raises(sqlite3.IntegrityError):
        target.rehydrate(metadata)

    assert not path.exists()
    assert target._conn is None


def test_rehydrate_rejects_foreign_key_violations(tmp_path: Path) -> None:
    metadata = tmp_path / "metadata"
    _legacy_archive(metadata)
    (metadata / "media_tags.csv").write_text("media_id|tag_id\n1|1\n")
    path = tmp_path / "target.sqlite"
    target = ProjectIndex(path)

    with pytest.raises(sqlite3.IntegrityError, match="Foreign key violations"):
        target.rehydrate(metadata)

    assert not path.exists()


def test_rehydrate_streams_legacy_columns_and_header_only_tables(
    tmp_path: Path,
) -> None:
    metadata = tmp_path / "metadata"
    _legacy_archive(metadata)
    (metadata / "media.csv").write_text(
        "id|rel_path|object_count|has_annotations|checksum|width\n"
        "1|media/a.png|2|0|obsolete|NULL\n"
        "2|media/b.png|0|1|obsolete|None\n"
    )
    (metadata / "classes.csv").write_text("id|name|color|sort_order|jsondata\n")
    annotations = tmp_path / "annotations"
    annotations.mkdir()
    (annotations / "a.png.jsonl").write_bytes(
        b'{"id":1,"annotation_type":"caption","caption":"first"}\n'
        b'{"id":2,"annotation_type":"caption","caption":"second"}\n'
    )
    target = ProjectIndex(tmp_path / "target.sqlite")
    target.rehydrate(metadata, annotations_dir=annotations)
    try:
        rows = (
            target._get_connection()
            .execute(
                "SELECT m.id, COALESCE(SUM(c.count), 0), "
                "EXISTS(SELECT 1 FROM media_class_counts WHERE media_id = m.id), m.width "
                "FROM media m LEFT JOIN media_class_counts c ON c.media_id = m.id "
                "GROUP BY m.id ORDER BY m.id"
            )
            .fetchall()
        )
        assert [tuple(row) for row in rows] == [(1, 2, 1, None), (2, 0, 0, None)]
        assert target.list_classes() == []
    finally:
        target.close()


def test_failed_rehydrate_preserves_existing_index(tmp_path: Path) -> None:
    path = tmp_path / "project.sqlite"
    index = _index(path)
    index.upsert_media(rel_path="media/original.png")
    index.close()
    metadata = tmp_path / "metadata"
    _legacy_archive(metadata)
    (metadata / "media.csv").write_text(
        "id|rel_path|media_type\n1|media/a.png|invalid\n"
    )

    with pytest.raises(sqlite3.IntegrityError):
        index.rehydrate(metadata)

    try:
        assert index.find_media_by_rel_path("media/original.png") is not None
        assert list(tmp_path.glob(".project.sqlite-*")) == []
    finally:
        index.close()


def test_rehydrate_reports_phases_and_imported_rows(tmp_path: Path) -> None:
    source = _index(tmp_path / "source.sqlite")
    metadata = tmp_path / "metadata"
    source.upsert_media(rel_path="media/a.png")
    source.archive(metadata)
    source.close()
    messages = []
    target = ProjectIndex(tmp_path / "target.sqlite")
    target.rehydrate(
        metadata,
        progress=lambda value, total, message: messages.append((total, message)),
    )

    assert (1, "Rehydrating media table: 1/1 rows") in messages
    assert (0, "Building search index...") in messages
    assert (0, "Restoring triggers and rebuilding summary...") in messages
    assert (0, "Checking foreign keys...") in messages
    assert (0, "Checking SQLite integrity...") in messages
    assert (0, "Checking search index integrity...") in messages
    assert messages[-1] == (0, "Publishing rebuilt project index...")


def test_incremental_export_reuses_clean_files_and_exports_deletions(
    tmp_path, monkeypatch
):
    index = _index(tmp_path / "project_index.sqlite")
    metadata = tmp_path / "metadata"
    try:
        index.upsert_class(class_id=1, name="NULL", color=None)
        index.upsert_media(rel_path="media/empty-timestamp.png")
        index.archive(metadata)
        assert not index.archive_needs_refresh()
        original_files = {
            path.name: path.stat().st_ino for path in metadata.glob("*.csv")
        }
        exported = []
        export = index.export_table

        def capture(table, *args, **kwargs):
            exported.append(table)
            export(table, *args, **kwargs)

        monkeypatch.setattr(index, "export_table", capture)
        index._get_connection().execute("INSERT INTO tags(name) VALUES ('new')")
        index.archive(metadata)
        assert exported == ["tags"]
        assert not index.archive_needs_refresh()
        assert all(
            (metadata / name).stat().st_ino == inode
            for name, inode in original_files.items()
            if name != "tags.csv"
        )
        index._get_connection().execute("DELETE FROM tags")
        index.archive(metadata)
        assert (metadata / "tags.csv").read_text().splitlines() == ["id|name|color"]
        manifest = archives.validate_archive(metadata, allow_legacy=False)
        assert manifest["project_format_version"] == PROJECT_FORMAT_VERSION
        assert manifest["index_schema_version"] == INDEX_SCHEMA_VERSION
        assert set(manifest["files"]) == {f"{table}.csv" for table in TABLE_NAMES}
    finally:
        index.close()
    restored = ProjectIndex(tmp_path / "restored.sqlite")
    try:
        restored.rehydrate(metadata)
        assert restored.list_classes()[0].name == "NULL"
        assert restored.find_media_by_rel_path("media/empty-timestamp.png") is not None
    finally:
        restored.close()


def test_routine_exports_hash_only_newly_exported_csvs(tmp_path, monkeypatch):
    index = _index(tmp_path / "project_index.sqlite")
    metadata = tmp_path / "metadata"
    try:
        index.archive(metadata)
        hashed_csvs = []
        file_digest = archives.hashlib.file_digest

        def capture(handle, *args, **kwargs):
            path = Path(handle.name)
            if path.suffix == ".csv":
                hashed_csvs.append(path.name)
            return file_digest(handle, *args, **kwargs)

        monkeypatch.setattr(archives.hashlib, "file_digest", capture)
        index.archive(metadata)
        assert hashed_csvs == []

        index._get_connection().execute("INSERT INTO tags(name) VALUES ('new')")
        index.archive(metadata)
        assert hashed_csvs == ["tags.csv"]
        assert not index.archive_needs_refresh()
    finally:
        index.close()
    archives.validate_archive(metadata, allow_legacy=False)


@pytest.mark.parametrize("damage", ["missing", "size", "header", "digest"])
def test_lightweight_archive_validation_rejects_structural_damage(tmp_path, damage):
    index = _index(tmp_path / "project_index.sqlite")
    metadata = tmp_path / "metadata"
    try:
        index.archive(metadata)
    finally:
        index.close()
    path = metadata / "tags.csv"
    if damage == "missing":
        path.unlink()
    elif damage == "size":
        with path.open("ab") as handle:
            handle.write(b"\n")
    elif damage == "header":
        path.write_bytes(path.read_bytes().replace(b"name", b"oops"))
    else:
        manifest_path = metadata / "manifest.jsonl"
        manifest = orjson.loads(manifest_path.read_bytes())
        manifest["files"]["tags.csv"]["sha256"] = "z" * 64
        manifest_path.write_bytes(orjson.dumps(manifest) + b"\n")

    with pytest.raises(archives.ArchiveRecoveryError):
        archives.validate_archive(metadata, verify_checksums=False)


def test_lightweight_checks_defer_same_size_corruption_to_recovery(tmp_path):
    index = _index(tmp_path / "project_index.sqlite")
    metadata = tmp_path / "metadata"
    try:
        index.upsert_class(class_id=1, name="car", color=None)
        index.archive(metadata)
        path = metadata / "classes.csv"
        path.write_bytes(path.read_bytes().replace(b"car", b"bus"))

        archives.validate_archive(metadata, verify_checksums=False)
        index.archive(metadata)
        index._get_connection().execute("INSERT INTO tags(name) VALUES ('new')")
        index.archive(metadata)
        with pytest.raises(archives.ArchiveRecoveryError, match="mismatched"):
            index.rehydrate(metadata)
        assert index.list_classes()[0].name == "car"

        index.upsert_class(class_id=1, name="car", color=None)
        index.archive(metadata)
        archives.validate_archive(metadata)
        assert b"car" in path.read_bytes()
    finally:
        index.close()


@pytest.mark.parametrize("after", range(1, len(archives.ARCHIVE_FILES) + 1))
def test_interrupted_publication_restores_previous_archive(
    tmp_path, monkeypatch, after
):
    index = _index(tmp_path / "project_index.sqlite")
    metadata = tmp_path / "metadata"
    try:
        _populate(index)
        index.archive(metadata)
        previous = {
            name: (metadata / name).read_bytes() for name in archives.ARCHIVE_FILES
        }
        for table in TABLE_NAMES:
            index._get_connection().execute(
                "INSERT INTO archive_dirty_tables VALUES (?)", (table,)
            )
        # Ensure every replacement differs, including otherwise empty tables.
        original_export = index.export_table

        def export(*args, **kwargs):
            original_export(*args, **kwargs)
            path = args[1] / (args[0] + ".csv")
            with path.open("ab") as handle:
                handle.write(b"\n")

        with monkeypatch.context() as patch:
            patch.setattr(index, "export_table", export)
            _interrupt_publication(patch, after)
            with pytest.raises(OSError, match="publication interruption"):
                index.archive(metadata)
        assert index.archive_needs_refresh()
        assert (archives.recovery_dir(metadata) / "journal.json").exists()

        archives.recover_archive(metadata)

        assert {
            name: (metadata / name).read_bytes() for name in archives.ARCHIVE_FILES
        } == previous
        assert not archives.recovery_dir(metadata).exists()
        index.archive(metadata)
        assert not index.archive_needs_refresh()
    finally:
        index.close()


@pytest.mark.parametrize("damage_copy", [None, "missing", "corrupt", "same_size"])
def test_interrupted_rollback_retries_without_consuming_copies(
    tmp_path, monkeypatch, damage_copy
):
    index = _index(tmp_path / "project_index.sqlite")
    metadata = tmp_path / "metadata"
    try:
        index.archive(metadata)
        previous = {
            name: (metadata / name).read_bytes() for name in archives.ARCHIVE_FILES
        }
        index.upsert_class(class_id=1, name="new", color=None)
        with monkeypatch.context() as patch:
            _interrupt_publication(patch, 1)
            with pytest.raises(OSError):
                index.archive(metadata)
        workspace = archives.recovery_dir(metadata)
        if damage_copy:
            copy = workspace / "previous" / "classes.csv"
            if damage_copy == "missing":
                copy.unlink()
            elif damage_copy == "same_size":
                contents = copy.read_bytes()
                copy.write_bytes(b"X" + contents[1:])
            else:
                copy.write_bytes(b"damaged")
            with pytest.raises(archives.ArchiveRecoveryError, match="mismatched"):
                archives.recover_archive(metadata)
            assert (workspace / "journal.json").exists()
            return
        replace = Path.replace

        def interrupt(path, target):
            result = replace(path, target)
            if path.name == "restore.tmp":
                raise OSError("rollback interrupted")
            return result

        with monkeypatch.context() as patch:
            patch.setattr(Path, "replace", interrupt)
            with pytest.raises(OSError, match="rollback interrupted"):
                archives.recover_archive(metadata)
        assert all((workspace / "previous" / name).exists() for name in previous)
        archives.recover_archive(metadata)
        assert {name: (metadata / name).read_bytes() for name in previous} == previous
        assert not workspace.exists()
    finally:
        index.close()


@pytest.mark.parametrize("partial", [False, True])
def test_interrupted_first_export_preserves_original_files_and_live_index(
    tmp_path, monkeypatch, partial
):
    index = _index(tmp_path / "project_index.sqlite")
    metadata = tmp_path / "metadata"
    metadata.mkdir()
    if partial:
        (metadata / "classes.csv").write_bytes(b"id|name\n1|old\n")
    try:
        index.upsert_class(class_id=3, name="live", color=None)
        with monkeypatch.context() as patch:
            _interrupt_publication(patch, 2)
            with pytest.raises(OSError):
                index.archive(metadata)
        with pytest.raises(archives.ArchiveRecoveryError, match="no usable previous"):
            archives.recover_archive(metadata)
        assert sorted(path.name for path in metadata.iterdir()) == (
            ["classes.csv"] if partial else []
        )
        if partial:
            assert (metadata / "classes.csv").read_bytes() == b"id|name\n1|old\n"
        assert index.list_classes()[0].name == "live"
        assert index.archive_needs_refresh()
        index.archive(metadata)
        archives.validate_archive(metadata, allow_legacy=False)
    finally:
        index.close()


def test_publication_finishes_before_dirty_markers_are_cleared(tmp_path):
    index = _index(tmp_path / "project_index.sqlite")
    metadata = tmp_path / "metadata"
    try:
        connection = index._get_connection()
        connection.execute(
            "CREATE TRIGGER fail_clear BEFORE DELETE ON archive_dirty_tables "
            "BEGIN SELECT RAISE(ABORT, 'clearing interrupted'); END"
        )
        with pytest.raises(sqlite3.IntegrityError, match="clearing interrupted"):
            index.archive(metadata)
        archives.validate_archive(metadata, allow_legacy=False)
        assert index.archive_needs_refresh()
        assert not archives.recovery_dir(metadata).exists()
        connection.execute("DROP TRIGGER fail_clear")
        index.archive(metadata)
        assert not index.archive_needs_refresh()
    finally:
        index.close()


def test_archive_blocks_other_writers_until_complete(tmp_path, monkeypatch):
    index = _index(tmp_path / "project_index.sqlite")
    try:
        export = index.export_table
        blocked = []

        def competing_writer(*args, **kwargs):
            with sqlite3.connect(index._db_path, timeout=0) as other:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    other.execute("INSERT INTO tags(name) VALUES ('concurrent')")
                blocked.append(True)
            export(*args, **kwargs)

        monkeypatch.setattr(index, "export_table", competing_writer)
        index.archive(tmp_path / "metadata")
        assert len(blocked) == len(TABLE_NAMES)
        with sqlite3.connect(index._db_path, timeout=0) as other:
            other.execute("INSERT INTO tags(name) VALUES ('concurrent')")
        assert index.dirty_archive_tables() == {"tags"}
    finally:
        index.close()


def test_custom_exports_do_not_clear_or_reuse_canonical_dirty_state(tmp_path):
    index = _index(tmp_path / "project_index.sqlite")
    try:
        index.archive(tmp_path / "metadata")
        index.upsert_class(class_id=1, name="first", color=None)
        index.archive(tmp_path / "custom")
        assert index.dirty_archive_tables() == {"classes"}
        index.archive(tmp_path / "metadata")
        index.upsert_class(class_id=1, name="second", color=None)
        index.archive(tmp_path / "metadata")
        index.archive(tmp_path / "custom")
        assert "second" in (tmp_path / "custom" / "classes.csv").read_text()
        with index.transaction():
            with pytest.raises(RuntimeError, match="inside an index transaction"):
                index.archive(tmp_path / "metadata")
    finally:
        index.close()


@pytest.mark.parametrize("version", [True, -1, 999])
def test_unsupported_archive_does_not_replace_index_or_archive(tmp_path, version):
    index = _index(tmp_path / "project_index.sqlite")
    metadata = tmp_path / "metadata"
    try:
        index.upsert_class(class_id=1, name="live", color=None)
        index.archive(metadata)
        path = metadata / "manifest.jsonl"
        manifest = orjson.loads(path.read_bytes())
        manifest["index_schema_version"] = version
        path.write_bytes(orjson.dumps(manifest) + b"\n")
        previous = {
            name: (metadata / name).read_bytes() for name in archives.ARCHIVE_FILES
        }
        with pytest.raises(archives.UnsupportedArchiveVersionError):
            index.rehydrate(metadata)
        with pytest.raises(archives.UnsupportedArchiveVersionError):
            index.archive(metadata)
        assert index.list_classes()[0].name == "live"
        assert {
            name: (metadata / name).read_bytes() for name in archives.ARCHIVE_FILES
        } == previous
    finally:
        index.close()


def test_failed_preparation_does_not_start_publication(tmp_path, monkeypatch):
    index = _index(tmp_path / "project_index.sqlite")
    metadata = tmp_path / "metadata"
    try:
        index.archive(metadata)
        previous = {
            name: (metadata / name).read_bytes() for name in archives.ARCHIVE_FILES
        }
        index.upsert_class(class_id=1, name="live", color=None)
        write = archives.write_json

        def interrupt(path, payload, **kwargs):
            if path.name == "journal.json":
                raise OSError("journal preparation failed")
            return write(path, payload, **kwargs)

        monkeypatch.setattr(archives, "write_json", interrupt)
        with pytest.raises(OSError, match="journal preparation"):
            index.archive(metadata)
        assert {name: (metadata / name).read_bytes() for name in previous} == previous
        assert not archives.recovery_dir(metadata).exists()
        assert index.archive_needs_refresh()
    finally:
        index.close()


@pytest.mark.parametrize("damage", ["missing_empty_csv", "unknown_legacy_columns"])
def test_unrecognized_legacy_archive_does_not_replace_index(tmp_path, damage):
    metadata = tmp_path / "metadata"
    _legacy_archive(metadata)
    if damage == "missing_empty_csv":
        (metadata / "tags.csv").unlink()
    else:
        (metadata / "classes.csv").write_text(
            "id|name|color|sort_order|jsondata|annotation_domain\n"
        )
    index = _index(tmp_path / "project_index.sqlite")
    try:
        index.upsert_class(class_id=1, name="live", color=None)
        with pytest.raises(archives.ArchiveRecoveryError):
            index.rehydrate(metadata)
        assert index.list_classes()[0].name == "live"
    finally:
        index.close()


def test_rehydrate_can_be_interrupted_while_counting_rows(tmp_path: Path) -> None:
    source = _index(tmp_path / "source.sqlite")
    metadata = tmp_path / "metadata"
    source.upsert_media(rel_path="media/a.png")
    source.archive(metadata)
    source.close()
    path = tmp_path / "target.sqlite"
    path.write_bytes(b"corrupt")
    target = ProjectIndex(path)

    def cancel(value: int, total: int, message: str) -> None:
        if message.startswith("Counting media:"):
            raise InterruptedError("Canceled")

    with pytest.raises(InterruptedError, match="Canceled"):
        target.rehydrate(metadata, progress=cancel)

    assert path.read_bytes() == b"corrupt"
    assert not list(tmp_path.glob(".target.sqlite-*"))


@pytest.mark.large_data
def test_rehydrate_reports_import_batches_before_table_finishes(tmp_path: Path) -> None:
    source = _index(tmp_path / "source.sqlite")
    metadata = tmp_path / "metadata"
    try:
        with source.transaction():
            source._get_connection().executemany(
                "INSERT INTO media(rel_path, logical_path, media_type, updated_at) VALUES (?, ?, 'image', '2026-10-29T12:00:00+00:00')",
                (
                    (f"media/item-{number}.png", f"item-{number}.png")
                    for number in range(5_001)
                ),
            )
        source.archive(metadata)
    finally:
        source.close()

    messages = []
    target = ProjectIndex(tmp_path / "target.sqlite")
    try:
        target.rehydrate(
            metadata, progress=lambda value, total, message: messages.append(message)
        )
        assert target.total_media() == 5_001
        assert [
            message
            for message in messages
            if message.startswith("Rehydrating media table:")
        ] == [
            "Rehydrating media table: 5,000/5,001 rows",
            "Rehydrating media table: 5,001/5,001 rows",
        ]
        assert any(message.startswith("Deferring triggers") for message in messages)
        assert any(
            message.startswith("Building secondary index idx_media_status")
            for message in messages
        )
    finally:
        target.close()


def test_rehydrate_refuses_publication_while_old_wal_reader_is_open(
    tmp_path: Path,
) -> None:
    source = _index(tmp_path / "source.sqlite")
    source.upsert_media(rel_path="media/a.png")
    metadata = tmp_path / "metadata"
    source.archive(metadata)
    source.close()
    path = tmp_path / "target.sqlite"
    target = ProjectIndex(path)
    target.rehydrate(metadata)
    reader = ProjectIndex(path)
    assert reader.total_media() == 1
    try:
        with pytest.raises(sqlite3.OperationalError, match="readers"):
            target.rehydrate(metadata)
        assert reader.total_media() == 1
    finally:
        reader.close()
    target.rehydrate(metadata)
    assert target.total_media() == 1
    target.close()


def test_missing_metadata_does_not_replace_existing_index(tmp_path: Path) -> None:
    target = _index(tmp_path / "target.sqlite")
    target.upsert_media(rel_path="media/a.png")
    try:
        with pytest.raises(FileNotFoundError, match="metadata directory"):
            target.rehydrate(tmp_path / "missing")
        assert target.total_media() == 1
    finally:
        target.close()
