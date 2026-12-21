from __future__ import annotations

import csv
from contextlib import closing
from pathlib import Path
import sqlite3

import orjson
import pytest

from visverity.annotation.codecs import annotation_to_json
from visverity.annotation.types import (
    BBoxAnnotation,
    CaptionAnnotation,
    MaskAnnotation,
    RLEMask,
)
from visverity.dataset import dataset as dataset_module
from visverity.dataset import dataset_controller as dataset_controller
from visverity.dataset.index_archive import file_record
from visverity.dataset.index_archive_worker import DatasetOpenWorker
from visverity.dataset.format_versions import ComponentVersions, DATASET_FORMATS
from visverity.dataset.migrations import index as index_migrations
from visverity.dataset.migrations import dataset as dataset_migrations
from visverity.dataset.dataset import (
    Dataset,
    DatasetAccessMode,
    DatasetRecoveryRequired,
)
from visverity.dataset.dataset_index import DatasetIndex
from visverity.dataset.versions import index_v2


@pytest.fixture
def older_schema_dataset(monkeypatch, advance_dataset_format):
    """Simulate a future format-5 schema and its migration to format 6."""
    advance_dataset_format()
    monkeypatch.setitem(DATASET_FORMATS, 5, ComponentVersions(2, 1, (2,)))
    monkeypatch.setitem(DATASET_FORMATS, 6, ComponentVersions(3, 1, (3,)))
    monkeypatch.setattr(dataset_module, "DATASET_FORMAT_VERSION", 6)
    monkeypatch.setattr(dataset_controller, "DATASET_FORMAT_VERSION", 6)

    def migrate(path: Path) -> None:
        index_path = path / "dataset_index.sqlite"
        with closing(sqlite3.connect(index_path, isolation_level=None)) as connection:
            index_migrations.migrate_index(connection, index_path, target=3)

    monkeypatch.setitem(dataset_migrations.DATASET_MIGRATIONS, 5, migrate)


def _legacy_index(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(index_v2.CREATE_SQL)
        connection.execute("PRAGMA user_version = 2")
        connection.execute("INSERT INTO classes(id, name) VALUES (7, 'person')")
        connection.execute(
            "INSERT INTO media(id, rel_path, annotation_status, object_count, updated_at) "
            "VALUES (1, 'media/a.png', 'done', 3, '2026-01-01')"
        )
        connection.execute(
            "INSERT INTO media_class_counts(media_id, class_id, count) VALUES (1, 7, 2)"
        )


def _annotation_file(path: Path) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    annotations = [
        BBoxAnnotation(id=1, class_id=7, bbox=(0, 0, 1, 1)),
        MaskAnnotation(id=2, class_id=7, segmentation=RLEMask(size=(1, 1), counts="1")),
        CaptionAnnotation(id=3, caption="person"),
    ]
    data = b"".join(
        orjson.dumps(annotation_to_json(item)) + b"\n" for item in annotations
    )
    path.write_bytes(data)
    return data


def _archive_legacy_index(index_path: Path, metadata: Path) -> None:
    files = {}
    with closing(sqlite3.connect(index_path)) as connection:
        for table in index_v2.TABLE_NAMES:
            path = metadata / f"{table}.csv"
            rows = connection.execute(f'SELECT * FROM "{table}"')
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle, delimiter="|")
                writer.writerow([column[0] for column in rows.description])
                writer.writerows(rows.fetchall())
            files[path.name] = file_record(path)
    (metadata / "manifest.jsonl").write_bytes(
        orjson.dumps(
            {"dataset_format_version": 5, "index_schema_version": 2, "files": files}
        )
        + b"\n"
    )


def test_legacy_rebuild_preserves_classes_status_and_annotation_files(
    tmp_path: Path,
) -> None:
    path = tmp_path / "index.sqlite"
    _legacy_index(path)
    annotation = tmp_path / "annotations" / "a.png.jsonl"
    before = _annotation_file(annotation)
    index = DatasetIndex(path, allow_pending_rebuild=True)
    try:
        index.initialize()
        assert index.has_pending_annotation_rebuild()
        index.rebuild_legacy_annotations(annotation.parent)
        rows = index._get_connection().execute(
            "SELECT annotation_type, class_id, count FROM media_class_counts ORDER BY annotation_type"
        )
        assert [tuple(row) for row in rows] == [
            ("bbox", 7, 1),
            ("caption", -1, 1),
            ("mask", 7, 1),
        ]
        assert index.list_classes()[0].name == "person"
        assert index.get_media(1).annotation_status == "done"
        assert index.get_media(1).annotation_count == 3
        assert index.summary_stats().total_annotations == 3
        assert not index.has_pending_annotation_rebuild()
    finally:
        index.close()
    assert annotation.read_bytes() == before


@pytest.mark.parametrize("interrupted", [False, True])
def test_read_only_rebuild_resumes_existing_local_index_without_losing_metadata(
    tmp_path: Path, interrupted: bool, older_schema_dataset
) -> None:
    dataset = Dataset(tmp_path)
    dataset.media_dir.mkdir()
    dataset.metadata_dir.mkdir()
    dataset.dataset_descriptor_path.write_bytes(b'{"version":5}')
    _legacy_index(dataset.index_path)
    with sqlite3.connect(dataset.index_path) as connection:
        connection.execute(
            "UPDATE classes SET name = 'unarchived local class' WHERE id = 7"
        )
    annotation = dataset.annotations_dir / "a.png.jsonl"
    original_annotation = _annotation_file(annotation)
    if interrupted:
        index = DatasetIndex(dataset.index_path, allow_pending_rebuild=True)
        index.initialize()
        index.close()
    before_index = dataset.index_path.read_bytes()
    before_descriptor = dataset.dataset_descriptor_path.read_bytes()
    dataset.set_access_mode(DatasetAccessMode.UPGRADE_REQUIRED)

    with pytest.raises(DatasetRecoveryRequired, match="annotation rebuild"):
        dataset.get_index()

    assert dataset.index_path.read_bytes() == before_index
    progress, results = [], []
    worker = DatasetOpenWorker(str(tmp_path), defer_upgrade=True)
    worker.progress.connect(lambda *args: progress.append(args))
    worker.finished.connect(results.append)
    worker.run()
    opened = results[0]["dataset"]
    index = opened.get_index()
    try:
        assert index.list_classes()[0].name == "unarchived local class"
        assert index.get_media(1).annotation_count == 3
        assert index.get_media(1).annotation_status == "done"
        assert not index.has_pending_annotation_rebuild()
    finally:
        index.close()
    assert progress
    assert annotation.read_bytes() == original_annotation
    assert dataset.dataset_descriptor_path.read_bytes() == before_descriptor
    assert list(dataset.metadata_dir.iterdir()) == []


def test_editable_index_access_rejects_interrupted_rebuild_without_modifying_index(
    tmp_path: Path,
) -> None:
    dataset = Dataset(tmp_path)
    dataset.dataset_descriptor_path.write_bytes(b'{"version":4}')
    _legacy_index(dataset.index_path)
    index = DatasetIndex(dataset.index_path, allow_pending_rebuild=True)
    index.initialize()
    index.close()
    before_index = dataset.index_path.read_bytes()

    with pytest.raises(DatasetRecoveryRequired, match="annotation rebuild"):
        dataset.get_index()

    assert dataset.index_path.read_bytes() == before_index


def test_missing_legacy_annotation_file_rebuilds_as_empty(tmp_path: Path) -> None:
    path = tmp_path / "index.sqlite"
    _legacy_index(path)
    index = DatasetIndex(path, allow_pending_rebuild=True)
    try:
        index.initialize()
        index.rebuild_legacy_annotations(tmp_path / "annotations")
        assert not index.has_pending_annotation_rebuild()
        assert index.get_media(1).annotation_count == 0
        assert index.get_media(1).annotation_status == "done"
        assert index.list_classes()[0].name == "person"
    finally:
        index.close()


def test_legacy_rebuild_resumes_after_interruption(
    tmp_path: Path,
) -> None:
    path = tmp_path / "index.sqlite"
    _legacy_index(path)
    annotation = tmp_path / "annotations" / "a.png.jsonl"
    before = _annotation_file(annotation)
    initial = DatasetIndex(path, allow_pending_rebuild=True)
    initial.initialize()
    initial.close()

    index = DatasetIndex(path, allow_pending_rebuild=True)
    try:
        index.initialize()
        connection = index._get_connection()

        def interrupt(_done: int, _total: int, _message: str) -> None:
            raise RuntimeError("interrupted rebuild")

        with pytest.raises(RuntimeError, match="interrupted rebuild"):
            index.rebuild_legacy_annotations(annotation.parent, progress=interrupt)
        assert index.has_pending_annotation_rebuild()
        assert (
            connection.execute("SELECT COUNT(*) FROM media_class_counts").fetchone()[0]
            == 0
        )
    finally:
        index.close()

    resumed = DatasetIndex(path, allow_pending_rebuild=True)
    try:
        resumed.initialize()
        resumed.rebuild_legacy_annotations(annotation.parent)
        assert not resumed.has_pending_annotation_rebuild()
        assert resumed.get_media(1).annotation_count == 3
    finally:
        resumed.close()
    assert annotation.read_bytes() == before


def test_historical_legacy_archive_rebuilds_counts_without_changing_sources(
    tmp_path: Path, older_schema_dataset
) -> None:
    legacy = tmp_path / "legacy.sqlite"
    _legacy_index(legacy)
    annotations = tmp_path / "annotations"
    _annotation_file(annotations / "a.png.jsonl")
    metadata = tmp_path / "metadata"
    metadata.mkdir()
    _archive_legacy_index(legacy, metadata)
    before = {
        path: path.read_bytes()
        for path in [*metadata.iterdir(), *annotations.iterdir()]
    }
    restored = DatasetIndex(tmp_path / "restored.sqlite")
    try:
        restored.rehydrate(
            metadata,
            annotations_dir=annotations,
            historical=True,
            dataset_format_version=5,
        )
        assert restored.get_media(1).annotation_count == 3
        assert restored.summary_stats().total_annotations == 3
        assert restored.list_classes()[0].name == "person"
    finally:
        restored.close()
    assert {path: path.read_bytes() for path in before} == before


def test_counts_survive_archive_and_track_soft_and_hard_deletes(tmp_path: Path) -> None:
    index = DatasetIndex(tmp_path / "source.sqlite")
    index.initialize()
    try:
        index.upsert_class(class_id=7, name="person", color=None)
        media_id = index.upsert_media(rel_path="media/a.png")
        index.replace_media_class_counts(
            media_id, {("bbox", 7): 2, ("mask", 7): 1, ("caption", -1): 1}
        )
        assert index.summary_stats().total_annotations == 4
        index.delete_media(media_id)
        assert index.summary_stats().total_annotations == 0
        index.undelete_media(media_id)
        assert index.summary_stats().total_annotations == 4
        index.archive(tmp_path / "metadata")
    finally:
        index.close()
    restored = DatasetIndex(tmp_path / "restored.sqlite")
    try:
        restored.rehydrate(
            tmp_path / "metadata", historical=True, dataset_format_version=4
        )
        assert restored.get_media(media_id).annotation_count == 4
        assert restored.summary_stats().total_annotations == 4
        restored.purge_media_by_rel_path("media/a.png")
        assert restored.summary_stats().total_annotations == 0
    finally:
        restored.close()


def test_dataset_upgrade_rebuilds_legacy_counts_from_jsonl(
    tmp_path: Path, older_schema_dataset
) -> None:
    dataset = Dataset(tmp_path)
    dataset.media_dir.mkdir()
    dataset.metadata_dir.mkdir()
    dataset.dataset_descriptor_path.write_bytes(b'{"version":5}')
    _legacy_index(dataset.index_path)
    annotation = dataset.annotations_dir / "a.png.jsonl"
    before = _annotation_file(annotation)
    progress = []

    opened = Dataset.open(
        tmp_path, allow_upgrade=True, progress=lambda *args: progress.append(args)
    )

    index = opened.get_index()
    try:
        assert index.get_media(1).annotation_count == 3
        assert index.summary_stats().total_annotations == 3
    finally:
        index.close()
    assert annotation.read_bytes() == before
    assert any("Reconciled" in message for _, _, message in progress)


def test_dataset_upgrade_treats_missing_annotation_file_as_empty(
    tmp_path: Path, older_schema_dataset
) -> None:
    dataset = Dataset(tmp_path)
    dataset.media_dir.mkdir()
    dataset.metadata_dir.mkdir()
    dataset.annotations_dir.mkdir()
    dataset.dataset_descriptor_path.write_bytes(b'{"version":5}')
    _legacy_index(dataset.index_path)
    with sqlite3.connect(dataset.index_path) as connection:
        connection.execute(
            "INSERT INTO media(id, rel_path, annotation_status, object_count, updated_at) "
            "VALUES (2, 'media/b.png', 'review', 3, '2026-01-02')"
        )
        connection.execute(
            "INSERT INTO media_class_counts(media_id, class_id, count) VALUES (2, 7, 2)"
        )
    existing = dataset.annotations_dir / "b.png.jsonl"
    before = _annotation_file(existing)

    opened = Dataset.open(tmp_path, allow_upgrade=True)

    index = opened.get_index()
    try:
        assert index.get_media(1).annotation_count == 0
        assert index.get_media(1).annotation_status == "done"
        assert index.get_media(2).annotation_count == 3
        assert index.get_media(2).annotation_status == "review"
        assert index.summary_stats().total_annotations == 3
    finally:
        index.close()
    assert not (dataset.annotations_dir / "a.png.jsonl").exists()
    assert existing.read_bytes() == before


@pytest.mark.parametrize("interrupt_at", ["reconcile", "archive", "publish"])
def test_interrupted_legacy_upgrade_resumes_without_losing_metadata_or_counts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupt_at: str,
    older_schema_dataset,
) -> None:
    dataset = Dataset(tmp_path)
    dataset.media_dir.mkdir()
    dataset.metadata_dir.mkdir()
    dataset.dataset_descriptor_path.write_bytes(b'{"version":5}')
    _legacy_index(dataset.index_path)
    with sqlite3.connect(dataset.index_path) as connection:
        connection.execute(
            "INSERT INTO media(id, rel_path, annotation_status, object_count, updated_at) "
            "VALUES (2, 'media/b.png', 'review', 3, '2026-01-02')"
        )
        connection.execute(
            "INSERT INTO media_class_counts(media_id, class_id, count) VALUES (2, 7, 2)"
        )
    first = dataset.annotations_dir / "a.png.jsonl"
    second = dataset.annotations_dir / "b.png.jsonl"
    original_annotations = {
        first: _annotation_file(first),
        second: _annotation_file(second),
    }
    _archive_legacy_index(dataset.index_path, dataset.metadata_dir)

    def interrupt_progress(_done: int, _total: int, message: str) -> None:
        if interrupt_at == "reconcile" and message.startswith("Reconciled "):
            raise RuntimeError("interrupted rebuild")

    def interrupt_archive(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("interrupted archive")

    replace = Path.replace
    publications = 0

    def interrupt_publish(path: Path, target: Path) -> Path:
        nonlocal publications
        result = replace(path, target)
        if path.name == "publish.tmp":
            publications += 1
            if publications == 2:
                raise RuntimeError("interrupted publication")
        return result

    with monkeypatch.context() as patch:
        if interrupt_at == "archive":
            patch.setattr(DatasetIndex, "archive", interrupt_archive)
        elif interrupt_at == "publish":
            patch.setattr(Path, "replace", interrupt_publish)
        with pytest.raises(RuntimeError, match="interrupted"):
            Dataset.open(tmp_path, allow_upgrade=True, progress=interrupt_progress)

    assert dataset.upgrade_pending
    with sqlite3.connect(dataset.index_path) as connection:
        legacy_pending = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'legacy_media_counts'"
        ).fetchone()
        rows = connection.execute(
            "SELECT media_id, annotation_type, class_id, count "
            "FROM media_class_counts ORDER BY media_id, annotation_type"
        ).fetchall()
    if interrupt_at == "reconcile":
        assert legacy_pending is not None
        assert rows == []
    else:
        assert legacy_pending is None
        assert len(rows) == 6
    assert {
        path: path.read_bytes() for path in original_annotations
    } == original_annotations

    resumed = Dataset.open(tmp_path, allow_upgrade=True)
    index = resumed.get_index()
    try:
        assert [
            (index.get_media(i).annotation_count, index.get_media(i).status)
            for i in (1, 2)
        ] == [
            (3, "done"),
            (3, "review"),
        ]
        assert index.summary_stats().total_annotations == 6
        assert index.list_classes()[0].name == "person"
    finally:
        index.close()
    assert not resumed.upgrade_pending
    assert {
        path: path.read_bytes() for path in original_annotations
    } == original_annotations


def test_legacy_upgrade_recovers_deleted_class_and_preserves_annotations(
    tmp_path: Path, older_schema_dataset
) -> None:
    dataset = Dataset(tmp_path)
    dataset.media_dir.mkdir()
    dataset.metadata_dir.mkdir()
    dataset.dataset_descriptor_path.write_bytes(b'{"version":5}')
    _legacy_index(dataset.index_path)
    with sqlite3.connect(dataset.index_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("DELETE FROM classes WHERE id = 7")
    annotation = dataset.annotations_dir / "a.png.jsonl"
    original = _annotation_file(annotation)

    opened = Dataset.open(tmp_path, allow_upgrade=True)
    assert not opened.upgrade_pending
    assert annotation.read_bytes() == original
    assert opened.recovered_missing_classes == [(7, "Missing class (ID 7)")]
    index = opened.get_index()
    try:
        assert index.list_classes()[0].id == 7
        assert index.get_media(1).annotation_count == 3
        assert index.summary_stats().total_annotations == 3
        assert (
            index._get_connection().execute("PRAGMA foreign_key_check").fetchall() == []
        )
    finally:
        index.close()


def test_legacy_historical_rebuild_recovers_class_locally_without_name_collision(
    tmp_path: Path, older_schema_dataset
) -> None:
    legacy = tmp_path / "legacy.sqlite"
    _legacy_index(legacy)
    with sqlite3.connect(legacy) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("DELETE FROM classes WHERE id = 7")
        connection.execute(
            "INSERT INTO classes(id, name) VALUES (8, 'Missing class (ID 7)')"
        )
    annotations = tmp_path / "annotations"
    annotation = annotations / "a.png.jsonl"
    _annotation_file(annotation)
    metadata = tmp_path / "metadata"
    metadata.mkdir()
    _archive_legacy_index(legacy, metadata)
    sources = {path: path.read_bytes() for path in [*metadata.iterdir(), annotation]}
    restored = DatasetIndex(tmp_path / "restored.sqlite")
    try:
        restored.rehydrate(
            metadata,
            annotations_dir=annotations,
            historical=True,
            dataset_format_version=5,
        )
        classes = {record.id: record for record in restored.list_classes()}
        assert classes[7].name == "Missing class (ID 7) [2]"
        assert classes[8].name == "Missing class (ID 7)"
        assert restored.get_media(1).annotation_count == 3
    finally:
        restored.close()
    assert {path: path.read_bytes() for path in sources} == sources


def test_historical_dataset_notifies_about_local_placeholder_without_changing_sources(
    tmp_path: Path, older_schema_dataset
) -> None:
    dataset = Dataset(tmp_path)
    dataset.media_dir.mkdir()
    dataset.metadata_dir.mkdir()
    dataset.dataset_descriptor_path.write_bytes(b'{"version":5}')
    _legacy_index(dataset.index_path)
    with closing(sqlite3.connect(dataset.index_path)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("DELETE FROM classes WHERE id = 7")
    annotation = dataset.annotations_dir / "a.png.jsonl"
    _annotation_file(annotation)
    _archive_legacy_index(dataset.index_path, dataset.metadata_dir)
    sources = {
        path: path.read_bytes()
        for path in [
            *dataset.metadata_dir.iterdir(),
            dataset.dataset_descriptor_path,
            annotation,
        ]
    }

    opened = Dataset.open(tmp_path, historical=True)

    assert opened.recovered_missing_classes == [(7, "Missing class (ID 7)")]
    assert "did not change tracked dataset files" in opened.recovered_class_notice
    assert {path: path.read_bytes() for path in sources} == sources


def test_recovered_class_notice_survives_interrupted_upgrade_and_clears_after_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, older_schema_dataset
) -> None:
    dataset = Dataset(tmp_path)
    dataset.media_dir.mkdir()
    dataset.metadata_dir.mkdir()
    dataset.dataset_descriptor_path.write_bytes(b'{"version":5}')
    _legacy_index(dataset.index_path)
    with sqlite3.connect(dataset.index_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("DELETE FROM classes WHERE id = 7")
    _annotation_file(dataset.annotations_dir / "a.png.jsonl")

    with monkeypatch.context() as patch:

        def interrupt(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("interrupted archive")

        patch.setattr(DatasetIndex, "archive", interrupt)
        with pytest.raises(RuntimeError, match="interrupted archive"):
            Dataset.open(tmp_path, allow_upgrade=True)

    resumed = Dataset.open(tmp_path, allow_upgrade=True)
    assert resumed.recovered_missing_classes == [(7, "Missing class (ID 7)")]
    assert "saved in the dataset metadata" in resumed.recovered_class_notice
    classes = [dict(record, name="person") for record in resumed.load_classes()]
    resumed.save_classes(classes)
    assert resumed.recovered_class_notice is None
    reopened = Dataset.open(tmp_path)
    assert reopened.recovered_class_notice is None


def test_missing_class_placeholders_roll_back_on_interrupted_rebuild(
    tmp_path: Path,
) -> None:
    path = tmp_path / "index.sqlite"
    _legacy_index(path)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("DELETE FROM classes WHERE id = 7")
    annotations = tmp_path / "annotations"
    annotations.mkdir()
    (annotations / "a.png.jsonl").write_bytes(
        b"".join(
            orjson.dumps(
                annotation_to_json(BBoxAnnotation(id=i, class_id=i, bbox=(0, 0, 1, 1)))
            )
            + b"\n"
            for i in (7, 9)
        )
    )
    index = DatasetIndex(path, allow_pending_rebuild=True)
    try:
        index.initialize()

        def interrupt(_current: int, _total: int, _message: str) -> None:
            raise RuntimeError("interrupted")

        with pytest.raises(RuntimeError, match="interrupted"):
            index.rebuild_legacy_annotations(annotations, progress=interrupt)
        assert index.list_classes() == []
        assert index.has_pending_annotation_rebuild()
        index.rebuild_legacy_annotations(annotations)
        assert [(record.id, record.name) for record in index.list_classes()] == [
            (7, "Missing class (ID 7)"),
            (9, "Missing class (ID 9)"),
        ]
    finally:
        index.close()
