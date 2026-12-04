from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from visverity.projects.project_index import ProjectIndex
from visverity.projects.schema import TABLE_NAMES


def _index(db_path: Path) -> ProjectIndex:
    index = ProjectIndex(db_path)
    index.initialize()
    return index


def _populate(index: ProjectIndex) -> None:
    index.upsert_class(class_id=1, name="car", color="#ff0000")
    index.upsert_class(class_id=2, name="truck", color="#00ff00")
    media_a = index.upsert_media(rel_path="media/a.png", width=640, height=480)
    media_b = index.upsert_media(rel_path="media/b.png", width=320, height=240)
    run_id = index.create_annotation_run(name="run-1")
    index.set_annotation_state(
        media_a, status="done", has_annotations=True, object_count=2, run_id=run_id
    )
    index.set_annotation_state(
        media_b,
        status="in_progress",
        has_annotations=True,
        object_count=1,
        run_id=run_id,
    )
    conn = index._get_connection()
    conn.execute(
        "INSERT INTO media_class_counts(media_id, class_id, count) VALUES (?, ?, ?)",
        (media_a, 1, 2),
    )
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
            and media_a.object_count == 2
        )
        assert (
            media_b is not None
            and media_b.annotation_status == "in_progress"
            and media_b.object_count == 1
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
        for index_offset in range(5):
            source.upsert_media(rel_path=f"media/item-{index_offset}.png")
        source.archive(export_dir=export_dir, chunk_size=2)
    finally:
        source.close()

    target = ProjectIndex(tmp_path / "rehydrated-chunked.sqlite")
    target.rehydrate(export_dir)
    try:
        assert target.total_media() == 5
        for index_offset in range(5):
            assert (
                target.find_media_by_rel_path(f"media/item-{index_offset}.png")
                is not None
            )
    finally:
        target.close()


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
                "SELECT has_annotations FROM media WHERE id = 1"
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
        connection.execute(
            "UPDATE media SET object_count = 5, is_deleted = 1 WHERE id = 1"
        )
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
    metadata.mkdir()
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
    metadata.mkdir()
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
    metadata.mkdir()
    (metadata / "media.csv").write_text(
        "id|rel_path|object_count|has_annotations|checksum|width\n"
        "1|media/a.png|2|0|obsolete|NULL\n"
        "2|media/b.png|0|1|obsolete|None\n"
    )
    (metadata / "classes.csv").write_text("id|name|color|sort_order|jsondata\n")
    target = ProjectIndex(tmp_path / "target.sqlite")
    target.rehydrate(metadata)
    try:
        rows = (
            target._get_connection()
            .execute(
                "SELECT id, object_count, has_annotations, width FROM media ORDER BY id"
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
    metadata.mkdir()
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
                "INSERT INTO media(rel_path, media_type, updated_at) VALUES (?, 'image', '2026-10-29T12:00:00+00:00')",
                ((f"media/item-{number}.png",) for number in range(5_001)),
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
        assert any(
            message.startswith("Disabling ") and "triggers" in message
            for message in messages
        )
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
