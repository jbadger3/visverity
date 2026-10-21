from __future__ import annotations

from pathlib import Path

from visverity.projects.project_index import ProjectIndex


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
    index.set_annotation_state(media_a, status="done", has_annotations=True, object_count=2, run_id=run_id)
    index.set_annotation_state(media_b, status="in_progress", has_annotations=True, object_count=1, run_id=run_id)
    conn = index._get_connection()
    conn.execute("INSERT INTO media_class_counts(media_id, class_id, count) VALUES (?, ?, ?)", (media_a, 1, 2))
    conn.execute("INSERT INTO dataset_splits(media_id, split, created_at) VALUES (?, 'train', datetime('now'))", (media_a,))
    index.record_audit_event(user_id="local_user", oxen_commit_hash="commit-1", summary={"object_count": 2}, timestamp="2026-09-18T12:00:00+00:00")
    index.record_audit_event(user_id="local_user", oxen_commit_hash="commit-2", summary={"object_count": 1}, timestamp="2026-09-19T12:00:00+00:00")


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
        assert media_a is not None and media_a.annotation_status == "done" and media_a.object_count == 2
        assert media_b is not None and media_b.annotation_status == "in_progress" and media_b.object_count == 1

        classes = {record.id: record.name for record in target.list_classes()}
        assert classes == {1: "car", 2: "truck"}

        conn = target._get_connection()
        class_count_row = conn.execute(
            "SELECT count FROM media_class_counts WHERE media_id = ? AND class_id = 1", (media_a.id,)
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

        fts_row = conn.execute("SELECT rowid FROM media_fts WHERE media_fts MATCH 'media'").fetchall()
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
    assert list(export_dir.glob("*.csv")) == []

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
            assert target.find_media_by_rel_path(f"media/item-{index_offset}.png") is not None
    finally:
        target.close()
