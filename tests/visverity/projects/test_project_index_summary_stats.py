from __future__ import annotations

from pathlib import Path

from visverity.projects.project_index import ProjectIndex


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


def test_triggers_track_insert_status_change_and_soft_delete(tmp_path: Path) -> None:
    index = _index(tmp_path / "index.sqlite")
    try:
        media_a = index.upsert_media(rel_path="media/a.png")
        media_b = index.upsert_media(rel_path="media/b.png")
        index.set_annotation_state(
            media_a, status="done", has_annotations=True, object_count=3
        )
        index.set_annotation_state(
            media_b, status="in_progress", has_annotations=True, object_count=1
        )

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
        index.set_annotation_state(
            media_id, status="review", has_annotations=True, object_count=2
        )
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
        index.set_annotation_state(
            media_id, status="done", has_annotations=True, object_count=2
        )
        conn = index._get_connection()
        for trigger in ("insert", "delete", "update"):
            conn.execute(f"DROP TRIGGER trg_summary_after_media_{trigger}")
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
        source.set_annotation_state(
            media_id, status="done", has_annotations=True, object_count=2
        )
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
