from __future__ import annotations

from pathlib import Path
import sqlite3
from uuid import uuid4

import pytest

from visverity.dataset.domain import DatasetQuery
from visverity.projects.project_index import ImportedClassCountBatch, ProjectIndex
from visverity.projects.schema import SUMMARY_TRIGGER_NAMES


def _index(db_path: Path) -> ProjectIndex:
    index = ProjectIndex(db_path)
    index.initialize()
    return index


def _recomputed(index: ProjectIndex):
    stats = index.summary_stats()
    index.recompute_summary_stats()
    expected = index.summary_stats()
    stats.last_updated_at = expected.last_updated_at
    return stats, expected


def test_empty_index_has_zeroed_summary_row(tmp_path: Path) -> None:
    index = _index(tmp_path / "index.sqlite")
    try:
        stats = index.summary_stats()
        assert stats.total_media == 0
        assert stats.total_annotations == 0
    finally:
        index.close()


@pytest.mark.parametrize("fallback", [False, True])
def test_import_count_batch_preserves_summary_search_and_dirty_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    fallback: bool,
) -> None:
    index = _index(tmp_path / "index.sqlite")
    try:
        index.replace_classes([{"id": 1, "name": "person"}, {"id": 2, "name": "zebra"}])
        existing = index.upsert_media(rel_path="media/existing.png")
        index.replace_media_class_counts(existing, {("bbox", 1): 2})
        conn = index._get_connection()
        conn.execute("DELETE FROM archive_dirty_tables")
        monkeypatch.setattr(ImportedClassCountBatch, "_CHUNK_SIZE", 2)
        if fallback:
            monkeypatch.setattr(
                sqlite3, "SQLITE_DBCONFIG_ENABLE_TRIGGER", None, raising=False
            )
        import_id = uuid4()
        with index.transaction():
            with index.import_class_counts(import_id) as counts:
                imported = index.insert_imported_media(
                    import_id=import_id, logical_path="new.png", is_linked=False
                )
                empty = index.insert_imported_media(
                    import_id=import_id, logical_path="empty.png", is_linked=False
                )
                counts.add(
                    imported.id, {("bbox", 2): 3, ("caption", -1): 1, ("bbox", 1): 1}
                )
                counts.add(empty.id, {})
                index.set_annotation_state(imported.id, status="done")
        stats = index.summary_stats()
        assert (stats.total_media, stats.total_annotations, stats.done_count) == (
            3,
            7,
            1,
        )
        assert {
            row.id for row in index.query_media(DatasetQuery(search_text="person"))
        } == {existing, imported.id}
        assert [
            row.id for row in index.query_media(DatasetQuery(search_text="zebra"))
        ] == [imported.id]
        assert index.get_media(empty.id).annotation_count == 0
        assert "media_class_counts" in index.dirty_archive_tables()
        got, expected = _recomputed(index)
        assert got == expected
        if fallback:
            assert "using normal import count triggers" in caplog.text
    finally:
        index.close()


@pytest.mark.parametrize("failure", ["insert", "refresh"])
def test_import_count_batch_failure_restores_triggers_and_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    trigger_flag = getattr(sqlite3, "SQLITE_DBCONFIG_ENABLE_TRIGGER", None)
    if trigger_flag is None:
        pytest.skip("SQLite trigger control is unavailable")
    index = _index(tmp_path / "index.sqlite")
    try:
        conn = index._get_connection()
        if not hasattr(conn, "getconfig") or not hasattr(conn, "setconfig"):
            pytest.skip("SQLite trigger control is unavailable")
        try:
            if not conn.getconfig(trigger_flag):
                pytest.skip("SQLite triggers are disabled")
        except sqlite3.NotSupportedError:
            pytest.skip("SQLite trigger control is unsupported")
        index.replace_classes([{"id": 1, "name": "person"}])
        existing = index.upsert_media(rel_path="media/existing.png")
        index.replace_media_class_counts(existing, {("bbox", 1): 2})
        conn.execute("DELETE FROM archive_dirty_tables")
        if failure == "refresh":
            monkeypatch.setattr(
                "visverity.projects.project_index.FTS_INSERT_SELECT_SQL",
                "INSERT INTO nonexistent_table VALUES (1)",
            )
        import_id = uuid4()
        with pytest.raises(sqlite3.Error):
            with index.transaction():
                with index.import_class_counts(import_id) as counts:
                    imported = index.insert_imported_media(
                        import_id=import_id, logical_path="new.png", is_linked=False
                    )
                    counts.add(
                        imported.id, {("bbox", 999 if failure == "insert" else 1): 3}
                    )
        assert conn.getconfig(trigger_flag)
        assert index.total_media() == 1
        assert index.summary_stats().total_annotations == 2
        assert index.dirty_archive_tables() == frozenset()
        assert [
            row.id for row in index.query_media(DatasetQuery(search_text="person"))
        ] == [existing]
        assert (
            conn.execute(
                "SELECT 1 FROM sqlite_temp_master WHERE name = 'imported_class_counts'"
            ).fetchone()
            is None
        )
        index.replace_media_class_counts(existing, {("caption", -1): 4})
        assert index.summary_stats().total_annotations == 4
        assert index.query_media(DatasetQuery(search_text="person")) == []
        assert "media_class_counts" in index.dirty_archive_tables()
    finally:
        index.close()


def test_import_count_batch_rejects_existing_media(tmp_path: Path) -> None:
    index = _index(tmp_path / "index.sqlite")
    try:
        existing = index.upsert_media(rel_path="media/existing.png")
        import_id = uuid4()
        with pytest.raises(ValueError, match="new media"):
            with index.transaction():
                with index.import_class_counts(import_id) as counts:
                    counts.add(existing, {("caption", -1): 1})
        assert index.summary_stats().total_annotations == 0
        with index.transaction():
            record = index.insert_imported_media(
                import_id=import_id, logical_path="new.png", is_linked=False
            )
        with pytest.raises(ValueError, match="new import ID"):
            with index.transaction(), index.import_class_counts(import_id):
                pass
        assert index.get_media(record.id).annotation_count == 0
    finally:
        index.close()


def test_triggers_track_insert_status_change_and_soft_delete(tmp_path: Path) -> None:
    index = _index(tmp_path / "index.sqlite")
    try:
        media_a = index.upsert_media(rel_path="media/a.png")
        media_b = index.upsert_media(rel_path="media/b.png")
        index.replace_media_class_counts(media_a, {("caption", -1): 3})
        index.replace_media_class_counts(media_b, {("caption", -1): 1})
        index.set_annotation_state(media_a, status="done")
        index.set_annotation_state(media_b, status="in_progress")

        stats = index.summary_stats()
        assert (
            stats.total_media,
            stats.total_active_media,
            stats.total_annotations,
        ) == (2, 2, 4)
        assert (stats.unstarted_count, stats.in_progress_count, stats.done_count) == (
            0,
            1,
            1,
        )

        index.delete_media(media_a)
        stats = index.summary_stats()
        assert (
            stats.total_media,
            stats.total_active_media,
            stats.total_annotations,
        ) == (2, 1, 1)
        assert stats.done_count == 0

        index.restore_media(index.get_media(media_b))  # type: ignore[arg-type]
        got, expected = _recomputed(index)
        assert got == expected
        assert index.total_media() == 2
    finally:
        index.close()


def test_triggers_track_hard_delete(tmp_path: Path) -> None:
    index = _index(tmp_path / "index.sqlite")
    try:
        media_id = index.upsert_media(rel_path="media/a.png")
        index.replace_media_class_counts(media_id, {("caption", -1): 2})
        index.set_annotation_state(media_id, status="review")
        index._get_connection().execute("DELETE FROM media WHERE id = ?", (media_id,))

        stats = index.summary_stats()
        assert (stats.total_media, stats.total_annotations, stats.review_count) == (
            0,
            0,
            0,
        )
    finally:
        index.close()


def test_initialize_backfills_existing_index_without_triggers(tmp_path: Path) -> None:
    db_path = tmp_path / "index.sqlite"
    index = _index(db_path)
    try:
        media_id = index.upsert_media(rel_path="media/a.png")
        index.replace_media_class_counts(media_id, {("caption", -1): 2})
        index.set_annotation_state(media_id, status="done")
        conn = index._get_connection()
        for trigger in SUMMARY_TRIGGER_NAMES:
            conn.execute(f"DROP TRIGGER {trigger}")
        conn.execute(
            "UPDATE dataset_summary_stats SET total_media = 0, total_annotations = 0, done_count = 0"
        )
    finally:
        index.close()

    reopened = _index(db_path)
    try:
        stats = reopened.summary_stats()
        assert (stats.total_media, stats.total_annotations, stats.done_count) == (
            1,
            2,
            1,
        )
    finally:
        reopened.close()


def test_rehydrate_rebuilds_summary_from_media(tmp_path: Path) -> None:
    source = _index(tmp_path / "source.sqlite")
    try:
        media_id = source.upsert_media(rel_path="media/a.png")
        source.replace_media_class_counts(media_id, {("caption", -1): 2})
        source.set_annotation_state(media_id, status="done")
        export_dir = tmp_path / "metadata"
        source.archive(export_dir=export_dir)
    finally:
        source.close()

    assert not (export_dir / "dataset_summary_stats.csv").exists()

    target = ProjectIndex(tmp_path / "target.sqlite")
    target.rehydrate(export_dir)
    reopened = _index(tmp_path / "target.sqlite")
    try:
        stats = reopened.summary_stats()
        assert (stats.total_media, stats.total_annotations, stats.done_count) == (
            1,
            2,
            1,
        )
    finally:
        reopened.close()
