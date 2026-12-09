from __future__ import annotations

import builtins
from contextlib import closing
from pathlib import Path
import sqlite3
import threading

import pytest

from visverity.annotation.types import BBoxAnnotation
from visverity.projects.index_archive import ArchiveRecoveryError
from visverity.projects.project import Project
from visverity.projects.project_index import DISCARD_DELETED_MEDIA, ProjectIndex
from visverity.projects.versions import index_v1, index_v2


def _project_and_media(tmp_path: Path) -> tuple[Project, int, Path]:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "item", "color": None}])
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    return project, media_id, project.media_dir / "image.png"


def _box(annotation_id: int) -> BBoxAnnotation:
    return BBoxAnnotation(id=annotation_id, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))


def test_discard_recovery_discovery_leaves_missing_index_for_archive_recovery(
    tmp_path: Path,
) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    image.write_bytes(b"media")
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    project.archive_project_index()
    project.index_path.unlink()

    assert project.pending_media_discard_recoveries() == []
    assert not project.index_path.exists()

    reopened = Project.open(project.path, allow_recovery=True)
    with closing(reopened.get_index()) as index:
        assert index.list_classes()[0].name == "item"
        assert index.total_media() == 1
        assert index.get_media(media_id).object_count == 1


@pytest.mark.parametrize("version", [1, 2])
def test_discard_recovery_discovery_does_not_upgrade_historical_index(
    tmp_path: Path, version: int
) -> None:
    project = Project.create(tmp_path / "project")
    project.index_path.unlink()
    schema = index_v1 if version == 1 else index_v2
    with closing(sqlite3.connect(project.index_path)) as connection:
        connection.executescript(schema.CREATE_SQL)
        connection.execute(f"PRAGMA user_version = {version}")
    before = project.index_path.read_bytes()

    assert project.pending_media_discard_recoveries() == []
    assert project.index_path.read_bytes() == before


def test_published_save_with_index_failure_is_repaired_on_reopen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    original = ProjectIndex.replace_media_class_counts

    def fail_counts(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected count failure")

    monkeypatch.setattr(ProjectIndex, "replace_media_class_counts", fail_counts)
    result = project.save_media_annotations(media_id, [_box(1)])
    assert not result.ok and result.published
    with closing(ProjectIndex(project.index_path)._get_connection()) as connection:
        assert connection.execute(
            "SELECT media_id FROM pending_annotation_reconciliation"
        ).fetchall()
    assert project.annotation_path_for_image(image).is_file()

    monkeypatch.setattr(ProjectIndex, "replace_media_class_counts", original)
    reopened = Project.open(project.path)
    index = reopened.get_index()
    try:
        assert index.pending_annotation_media() == []
        assert index.get_media(media_id).object_count == 1
    finally:
        index.close()


def test_reconciliation_retries_directory_sync_before_clearing_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import visverity.projects.project as project_module

    project, media_id, image = _project_and_media(tmp_path)
    original_sync = project_module.sync_directory
    annotation_dir = project.annotation_path_for_image(image).parent
    syncs: list[Path] = []

    def fail_sync(path: Path) -> None:
        if path == annotation_dir:
            syncs.append(path)
            raise OSError("injected directory sync failure")
        original_sync(path)

    monkeypatch.setattr(project_module, "sync_directory", fail_sync)
    result = project.save_media_annotations(media_id, [_box(1)])
    assert not result.ok and result.published
    with pytest.raises(ValueError, match="directory sync failure"):
        project.get_index()
    with closing(ProjectIndex(project.index_path)) as index:
        assert index.pending_annotation_media() == [media_id]
        assert index.get_media(media_id).object_count == 0
    assert syncs == [annotation_dir, annotation_dir]

    monkeypatch.setattr(project_module, "sync_directory", original_sync)
    with closing(project.get_index()) as index:
        assert index.pending_annotation_media() == []
        assert index.get_media(media_id).object_count == 1


def test_reconciliation_allows_missing_optional_annotation_directory(
    tmp_path: Path,
) -> None:
    project, media_id, _ = _project_and_media(tmp_path)
    with closing(project.get_index()) as index:
        nested_id = index.upsert_media(rel_path="media/nested/image.png")
        index.mark_annotation_pending(nested_id)
        index.mark_annotation_pending(media_id)

    with closing(project.get_index()) as index:
        assert index.pending_annotation_media() == []


def test_pending_invalid_jsonl_blocks_reconciliation_and_archive(
    tmp_path: Path,
) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    index = project.get_index()
    index.mark_annotation_pending(media_id)
    project.annotation_path_for_image(image).write_text('{"bad":\n', encoding="utf-8")
    try:
        with pytest.raises(ArchiveRecoveryError, match="reconciliation is pending"):
            index.archive(project.metadata_dir)
    finally:
        index.close()

    with pytest.raises(ValueError, match="image.png.jsonl"):
        project.get_index()
    index = ProjectIndex(project.index_path)
    try:
        assert index.pending_annotation_media() == [media_id]
        assert index.get_media(media_id).object_count == 1
    finally:
        index.close()


def test_pending_marker_failure_does_not_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    path = project.annotation_path_for_image(image)
    original = path.read_bytes()

    def fail_mark(self: ProjectIndex, media_id: int) -> None:
        raise RuntimeError("injected marker failure")

    monkeypatch.setattr(ProjectIndex, "mark_annotation_pending", fail_mark)
    with pytest.raises(RuntimeError, match="marker failure"):
        project.save_media_annotations(media_id, [_box(2)])
    assert path.read_bytes() == original


def test_unknown_class_is_rejected_before_publication(tmp_path: Path) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    path = project.annotation_path_for_image(image)
    original = path.read_bytes()
    result = project.save_media_annotations(
        media_id,
        [BBoxAnnotation(id=2, class_id=99, bbox=(0.0, 0.0, 1.0, 1.0))],
    )
    assert not result.ok and not result.published
    assert "missing classes" in (result.error or "")
    assert path.read_bytes() == original
    index = project.get_index()
    try:
        assert index.pending_annotation_media() == []
        assert index.get_media(media_id).object_count == 1
    finally:
        index.close()


def test_pending_clear_failure_rolls_back_counts(tmp_path: Path) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    index = project.get_index()
    connection = index._get_connection()
    connection.execute(
        "CREATE TRIGGER fail_pending_clear BEFORE DELETE ON "
        "pending_annotation_reconciliation BEGIN SELECT RAISE(ABORT, 'clear failed'); END"
    )
    index.close()

    result = project.save_media_annotations(media_id, [_box(1), _box(2)])
    assert not result.ok and result.published
    index = ProjectIndex(project.index_path)
    try:
        assert index.pending_annotation_media() == [media_id]
        assert index.get_media(media_id).object_count == 1
        index._get_connection().execute("DROP TRIGGER fail_pending_clear")
    finally:
        index.close()
    assert project.load_annotations_for_image(image).ok
    index = project.get_index()
    try:
        assert index.pending_annotation_media() == []
        assert index.get_media(media_id).object_count == 2
    finally:
        index.close()


def test_deleted_media_pending_file_is_reconciled_without_undeleting(
    tmp_path: Path,
) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    index = project.get_index()
    try:
        index.delete_media_by_rel_path("media/image.png")
        index.mark_annotation_pending(media_id)
    finally:
        index.close()
    assert project.save_annotations(project.annotation_path_for_image(image), []).ok
    index = project.get_index()
    try:
        media = index.get_media(media_id, include_deleted=True)
        assert media is not None and media.is_deleted and media.object_count == 0
        assert index.pending_annotation_media() == []
    finally:
        index.close()


def test_interrupted_media_discard_can_be_restored_from_published_files(
    tmp_path: Path,
) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    image.write_bytes(b"media")
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    index = project.get_index()
    try:
        index.delete_media(media_id)
        index.mark_annotation_pending(media_id, restore_sha256=DISCARD_DELETED_MEDIA)
    finally:
        index.close()

    assert project.pending_media_discard_recoveries() == [(media_id, "media/image.png")]
    project.resolve_pending_media_discard(media_id, restore_media=True)

    index = project.get_index()
    try:
        media = index.get_media(media_id)
        assert media is not None and not media.is_deleted and media.object_count == 1
        assert index.pending_annotation_media() == []
    finally:
        index.close()


@pytest.mark.parametrize("failed_directory", ["annotations", "media"])
def test_failed_discard_recovery_directory_sync_preserves_pending_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failed_directory: str,
) -> None:
    import visverity.projects.project as project_module

    project, media_id, image = _project_and_media(tmp_path)
    image.write_bytes(b"media")
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    index = project.get_index()
    try:
        index.delete_media(media_id)
        index.mark_annotation_pending(media_id, restore_sha256=DISCARD_DELETED_MEDIA)
    finally:
        index.close()

    annotation_dir = project.annotation_path_for_image(image).parent
    media_dir = image.parent
    failed_path = annotation_dir if failed_directory == "annotations" else media_dir
    original_sync = project_module.sync_directory

    def fail_sync(path: Path) -> None:
        if path == failed_path:
            raise OSError("injected directory sync failure")
        original_sync(path)

    monkeypatch.setattr(project_module, "sync_directory", fail_sync)
    with pytest.raises(OSError, match="directory sync failure"):
        project.resolve_pending_media_discard(media_id, restore_media=True)

    index = ProjectIndex(project.index_path)
    try:
        media = index.get_media(media_id, include_deleted=True)
        assert media is not None and media.is_deleted and media.object_count == 1
        assert index.pending_annotation_media() == [media_id]
        assert project.pending_media_discard_recoveries() == [
            (media_id, "media/image.png")
        ]
    finally:
        index.close()


def test_interrupted_media_discard_can_remain_deleted_with_absent_jsonl(
    tmp_path: Path,
) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    image.write_bytes(b"media")
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    project.annotation_path_for_image(image).unlink()
    index = project.get_index()
    try:
        index.delete_media(media_id)
        index.mark_annotation_pending(media_id, restore_sha256=DISCARD_DELETED_MEDIA)
    finally:
        index.close()

    project.resolve_pending_media_discard(media_id, restore_media=False)

    index = project.get_index()
    try:
        media = index.get_media(media_id, include_deleted=True)
        assert media is not None and media.is_deleted and media.object_count == 0
        assert index.pending_annotation_media() == []
    finally:
        index.close()


def test_failed_interrupted_discard_recovery_preserves_pending_state(
    tmp_path: Path,
) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    image.write_bytes(b"media")
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    index = project.get_index()
    try:
        index.delete_media(media_id)
        index.mark_annotation_pending(media_id, restore_sha256=DISCARD_DELETED_MEDIA)
    finally:
        index.close()
    project.annotation_path_for_image(image).write_text(
        '{"malformed":\n', encoding="utf-8"
    )

    with pytest.raises(ValueError, match="image.png.jsonl"):
        project.resolve_pending_media_discard(media_id, restore_media=False)

    index = ProjectIndex(project.index_path)
    try:
        media = index.get_media(media_id, include_deleted=True)
        assert media is not None and media.is_deleted and media.object_count == 1
        assert index.pending_annotation_media() == [media_id]
    finally:
        index.close()


def test_bad_file_blocks_mutations_until_explicit_successful_reload(
    tmp_path: Path,
) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    path = project.annotation_path_for_image(image)
    original = path.read_bytes()
    path.write_bytes(original + b"not-json\n")

    assert not project.load_annotations_for_image(image).ok
    path.write_bytes(original)
    result = project.save_media_annotations(media_id, [_box(2)])
    assert not result.ok
    assert path.read_bytes() == original
    assert project.load_annotations_for_image(image).ok
    assert project.save_media_annotations(media_id, [_box(2)]).ok


def test_missing_required_file_fails_but_unannotated_file_may_be_absent(
    tmp_path: Path,
) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    assert project.load_annotations_for_image(image).ok
    assert project.save_media_annotations(media_id, [_box(1)]).ok
    project.annotation_path_for_image(image).unlink()
    result = project.load_annotations_for_image(image)
    assert not result.ok and "Missing required" in (result.error or "")
    index = project.get_index()
    try:
        assert index.get_media(media_id).object_count == 1
    finally:
        index.close()


def test_partial_read_failure_does_not_change_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, media_id, image = _project_and_media(tmp_path)
    assert project.save_media_annotations(media_id, [_box(1), _box(2)]).ok
    index = project.get_index()
    try:
        index.replace_media_class_counts(media_id, {}, object_count=0)
    finally:
        index.close()
    path = project.annotation_path_for_image(image)
    contents = path.read_bytes()
    original_open = builtins.open

    class PartialRead:
        def __enter__(self) -> PartialRead:
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def __iter__(self):
            yield contents.splitlines()[0].decode("utf-8")
            raise FileNotFoundError("injected partial read")

    def fail_read(file: object, *args: object, **kwargs: object):
        if file == path:
            return PartialRead()
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", fail_read)
    load = project.load_annotations_for_image(image)
    assert not load.ok
    assert str(path) in (load.error or "")
    assert not project.save_media_annotations(media_id, []).ok
    assert path.read_bytes() == contents
    index = project.get_index()
    try:
        assert index.get_media(media_id).object_count == 0
    finally:
        index.close()


def test_annotation_mutations_serialize_across_project_instances(
    tmp_path: Path,
) -> None:
    project, media_id, _ = _project_and_media(tmp_path)
    other = Project(project.path)
    first_entered = threading.Event()
    release_first = threading.Event()
    second_entered = threading.Event()

    def first() -> None:
        with project.annotation_mutation(media_id):
            first_entered.set()
            release_first.wait(timeout=5)

    def second() -> None:
        with other.annotation_mutation(media_id):
            second_entered.set()

    a = threading.Thread(target=first)
    b = threading.Thread(target=second)
    a.start()
    assert first_entered.wait(timeout=5)
    b.start()
    try:
        assert not second_entered.wait(timeout=0.1)
    finally:
        release_first.set()
        a.join(timeout=5)
        b.join(timeout=5)
    assert second_entered.is_set()
