from __future__ import annotations

import builtins
from contextlib import closing
from pathlib import Path
import threading

import pytest

from visverity.annotation.types import BBoxAnnotation
from visverity.projects import project as project_module
from visverity.projects.project import Project
from visverity.projects.project_index import ProjectIndex
from visverity.services.undo.undo_commands import DeleteProjectImageCommand
from visverity.services.undo.undo_manager import UndoManager


def _new_project(tmp_path: Path) -> Project:
    project = Project.create(tmp_path / "demo.slproj")
    project.save_classes([{"id": 1, "name": "item", "color": None}])
    return project


def _annotations(count: int) -> list[BBoxAnnotation]:
    return [
        BBoxAnnotation(id=i, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))
        for i in range(count)
    ]


def test_delete_project_image_command_redo_undo_for_root_level_asset(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    image_path = (project.media_dir / "frame_a.png").resolve()
    image_path.write_bytes(b"img")
    rel_path = image_path.relative_to(project.path).as_posix()

    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path=rel_path)
        index.set_annotation_state(
            media_id,
            status="review",
            has_annotations=False,
            object_count=0,
        )
    finally:
        index.close()

    annotation_path = project.annotations_dir / f"{image_path.name}.jsonl"
    assert project.save_media_annotations(media_id, _annotations(3)).ok

    command = DeleteProjectImageCommand(project=project, image_path=image_path)
    command.redo()

    index = project.get_index()
    try:
        assert index.find_media_by_rel_path(rel_path) is None
    finally:
        index.close()
    assert not annotation_path.exists()

    command.undo()

    index = project.get_index()
    try:
        restored = index.find_media_by_rel_path(rel_path)
        assert restored is not None
        state = index.get_annotation_state(restored.id)
        assert state is not None
        assert state.status == "review"
        assert state.object_count == 3
    finally:
        index.close()
    assert annotation_path.exists()
    assert project.load_annotations_for_image(image_path).annotations == _annotations(3)
    command.redo()
    assert not annotation_path.exists()
    command.undo()
    assert project.load_annotations_for_image(image_path).annotations == _annotations(3)


def test_delete_project_image_command_redo_undo_for_copied_asset(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    copied_rel = Path("media") / "sub" / "frame_b.jpg"
    copied_abs = (project.path / copied_rel).resolve()
    copied_abs.parent.mkdir(parents=True, exist_ok=True)
    copied_abs.write_bytes(b"img")

    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path=copied_rel.as_posix())
        index.set_annotation_state(
            media_id,
            status="done",
            has_annotations=False,
            object_count=0,
        )
    finally:
        index.close()

    annotation_path = project.annotation_path_for_image(copied_abs)
    annotation_path.parent.mkdir(parents=True, exist_ok=True)
    annotation_path.write_text("", encoding="utf-8")

    command = DeleteProjectImageCommand(project=project, image_path=copied_abs)
    command.redo()

    index = project.get_index()
    try:
        assert index.find_media_by_rel_path(copied_rel.as_posix()) is None
    finally:
        index.close()
    assert not annotation_path.exists()

    command.undo()

    index = project.get_index()
    try:
        restored = index.find_media_by_rel_path(copied_rel.as_posix())
        assert restored is not None
        state = index.get_annotation_state(restored.id)
        assert state is not None
        assert state.status == "done"
        assert state.object_count == 0
        assert index.pending_annotation_media() == []
    finally:
        index.close()
    assert annotation_path.exists()


def _annotated_media(tmp_path: Path) -> tuple[Project, int, Path]:
    project = _new_project(tmp_path)
    image = project.media_dir / "image.png"
    image.write_bytes(b"img")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    assert project.save_media_annotations(media_id, _annotations(2)).ok
    return project, media_id, image


def test_delete_unlink_failure_preserves_media_and_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    annotation_path = project.annotation_path_for_image(image)
    payload = annotation_path.read_bytes()
    manager = UndoManager()
    command = DeleteProjectImageCommand(project=project, image_path=image)
    original_unlink = Path.unlink

    def fail_unlink(path: Path, *args, **kwargs) -> None:
        if path == annotation_path:
            raise PermissionError("cannot unlink annotations")
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_unlink)
    with pytest.raises(PermissionError, match="cannot unlink"):
        manager.push_command(command)
    assert manager.index() == manager.count() == 0
    assert annotation_path.read_bytes() == payload
    with closing(project.get_index()) as index:
        assert index.get_media(media_id) is not None
        assert index.pending_annotation_media() == []
    monkeypatch.setattr(Path, "unlink", original_unlink)
    assert project.save_media_annotations(media_id, _annotations(1)).ok
    manager.push_command(command)
    assert manager.index() == 1
    manager.undo()
    assert annotation_path.read_bytes() == payload


def test_initial_delete_snapshot_and_deletion_share_mutation_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    command = DeleteProjectImageCommand(project=project, image_path=image)
    assert project.save_media_annotations(media_id, _annotations(1)).ok
    original_delete = project.delete_image
    mutation_acquired = threading.Event()
    contender_started = threading.Event()

    def contend_for_mutation() -> None:
        contender_started.set()
        with project.annotation_mutation():
            mutation_acquired.set()

    def verify_mutation_lock(path: Path) -> None:
        contender = threading.Thread(target=contend_for_mutation)
        contender.start()
        assert contender_started.wait(timeout=5)
        assert not mutation_acquired.wait(timeout=0.1)
        original_delete(path)
        assert not mutation_acquired.is_set()

    monkeypatch.setattr(project, "delete_image", verify_mutation_lock)
    command.redo()
    assert mutation_acquired.wait(timeout=5)
    command.undo()
    assert project.load_annotations_for_image(image).annotations == _annotations(1)


def test_interrupted_deletion_after_unlink_recovers_tombstone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    annotation_path = project.annotation_path_for_image(image)
    original_sync = project_module.sync_directory

    def fail_sync(path: Path) -> None:
        if path == annotation_path.parent:
            raise OSError("directory sync failed")
        original_sync(path)

    monkeypatch.setattr("visverity.projects.project.sync_directory", fail_sync)
    with pytest.raises(OSError, match="directory sync failed"):
        project.delete_image(image)
    assert not annotation_path.exists()
    with pytest.raises(ValueError, match="directory sync failed"):
        project.get_index()
    monkeypatch.setattr("visverity.projects.project.sync_directory", original_sync)
    with closing(project.get_index()) as index:
        assert index.get_media(media_id) is None
        assert index.get_media(media_id, include_deleted=True) is not None
        assert index.pending_annotation_media() == []


@pytest.mark.parametrize("damage", ["invalid", "missing", "directory", "unreadable"])
def test_snapshot_failure_preserves_media_and_annotations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    path = project.annotation_path_for_image(image)
    original_open = builtins.open
    if damage == "invalid":
        path.write_text('{"bad":\n', encoding="utf-8")
    elif damage == "missing":
        path.unlink()
    elif damage == "directory":
        path.unlink()
        path.mkdir()
    else:

        def fail_read(file: object, *args: object, **kwargs: object) -> object:
            if file == path:
                raise PermissionError("injected read failure")
            return original_open(file, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", fail_read)

    with pytest.raises(ValueError, match="image.png.jsonl"):
        DeleteProjectImageCommand(project=project, image_path=image)
    index = project.get_index()
    try:
        assert index.get_media(media_id) is not None
        assert index.get_media(media_id).object_count == 2
    finally:
        index.close()
    if damage == "invalid":
        assert path.read_text(encoding="utf-8") == '{"bad":\n'
    elif damage == "missing":
        assert not path.exists()
    elif damage == "directory":
        assert path.is_dir()


def test_redo_rechecks_annotations_after_snapshot(tmp_path: Path) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    phases: list[str] = []
    command = DeleteProjectImageCommand(
        project=project, image_path=image, on_after_apply=phases.append
    )
    path = project.annotation_path_for_image(image)
    path.write_text("invalid\n", encoding="utf-8")
    with pytest.raises(ValueError, match="image.png.jsonl"):
        command.redo()
    assert phases == []
    assert path.read_text(encoding="utf-8") == "invalid\n"
    index = project.get_index()
    try:
        assert index.get_media(media_id) is not None
    finally:
        index.close()


def test_snapshot_respects_latched_load_error_until_explicit_reload(
    tmp_path: Path,
) -> None:
    project, _, image = _annotated_media(tmp_path)
    path = project.annotation_path_for_image(image)
    original = path.read_bytes()
    path.write_text("invalid\n", encoding="utf-8")
    assert not project.load_annotations_for_image(image).ok
    path.write_bytes(original)
    with pytest.raises(ValueError, match="image.png.jsonl"):
        DeleteProjectImageCommand(project=project, image_path=image)
    assert path.read_bytes() == original
    assert project.load_annotations_for_image(image).ok
    command = DeleteProjectImageCommand(project=project, image_path=image)
    command.redo()
    command.undo()
    assert project.load_annotations_for_image(image).annotations == _annotations(2)


def test_undo_preserves_absent_optional_jsonl(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    image = project.media_dir / "image.png"
    image.write_bytes(b"img")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    command = DeleteProjectImageCommand(project=project, image_path=image)
    command.redo()
    command.undo()
    assert not project.annotation_path_for_image(image).exists()
    index = project.get_index()
    try:
        assert index.get_media(media_id) is not None
        assert index.get_media(media_id).object_count == 0
        assert index.pending_annotation_media() == []
    finally:
        index.close()


def test_undo_does_not_overwrite_unreadable_annotations(tmp_path: Path) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    phases: list[str] = []
    command = DeleteProjectImageCommand(
        project=project, image_path=image, on_after_apply=phases.append
    )
    command.redo()
    path = project.annotation_path_for_image(image)
    path.write_text("invalid\n", encoding="utf-8")
    with pytest.raises(ValueError, match="image.png.jsonl"):
        command.undo()
    assert phases == ["redo"]
    assert path.read_text(encoding="utf-8") == "invalid\n"
    index = project.get_index()
    try:
        assert index.get_media(media_id) is None
    finally:
        index.close()


def test_undo_preserves_exact_source_jsonl_bytes(tmp_path: Path) -> None:
    project, _, image = _annotated_media(tmp_path)
    path = project.annotation_path_for_image(image)
    payload = b"\r\n " + path.read_bytes().replace(b"\n", b" \r\n") + b"\r\n"
    path.write_bytes(payload)
    command = DeleteProjectImageCommand(project=project, image_path=image)
    command.redo()
    command.undo()
    assert path.read_bytes() == payload
    command.redo()
    command.undo()
    assert path.read_bytes() == payload


def test_snapshot_raw_read_failure_is_not_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    path = project.annotation_path_for_image(image)
    original_read = Path.read_bytes

    def fail_read(self: Path) -> bytes:
        if self == path:
            raise OSError("injected snapshot read failure")
        return original_read(self)

    monkeypatch.setattr(Path, "read_bytes", fail_read)
    with pytest.raises(OSError, match="snapshot read failure"):
        DeleteProjectImageCommand(project=project, image_path=image)
    assert path.exists()
    index = project.get_index()
    try:
        assert index.get_media(media_id) is not None
    finally:
        index.close()


def test_undo_exact_payload_publication_failure_leaves_recoverable_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    path = project.annotation_path_for_image(image)
    payload = b"\r\n" + path.read_bytes()
    path.write_bytes(payload)
    phases: list[str] = []
    command = DeleteProjectImageCommand(
        project=project, image_path=image, on_after_apply=phases.append
    )
    command.redo()
    original_replace = Path.replace

    def fail_exact_replace(self: Path, target: Path) -> Path:
        if target == path and self.read_bytes() == payload:
            assert self.name.startswith(f"{path.name}.tmp-")
            raise OSError("injected exact payload failure")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_exact_replace)
    with pytest.raises(OSError, match="exact payload failure"):
        command.undo()
    assert phases == ["redo"]
    index = ProjectIndex(project.index_path)
    try:
        assert index.pending_annotation_media() == [media_id]
    finally:
        index.close()
    monkeypatch.setattr(Path, "replace", original_replace)
    command.undo()
    assert phases == ["redo", "undo"]
    assert path.read_bytes() == payload
    index = project.get_index()
    try:
        assert index.pending_annotation_media() == []
    finally:
        index.close()


@pytest.mark.parametrize("existing_file", [False, True])
def test_undo_atomic_publication_failure_is_reported_and_retryable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing_file: bool
) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    phases: list[str] = []
    command = DeleteProjectImageCommand(
        project=project, image_path=image, on_after_apply=phases.append
    )
    command.redo()
    path = project.annotation_path_for_image(image)
    if existing_file:
        assert project.save_annotations(path, _annotations(1)).ok
    original_payload = path.read_bytes() if existing_file else None
    original_replace = Path.replace

    def fail_replace(self: Path, target: Path) -> Path:
        if target == path:
            with closing(ProjectIndex(project.index_path)._get_connection()) as conn:
                assert [
                    row[0]
                    for row in conn.execute(
                        "SELECT media_id FROM pending_annotation_reconciliation"
                    )
                ] == [media_id]
                assert (
                    conn.execute(
                        "SELECT is_deleted FROM media WHERE id = ?", (media_id,)
                    ).fetchone()[0]
                    == 1
                )
            raise OSError("injected publish failure")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="publish failure"):
        command.undo()
    assert phases == ["redo"]
    if original_payload is None:
        assert not path.exists()
        assert list(path.parent.iterdir()) == []
    else:
        assert path.read_bytes() == original_payload
        assert list(path.parent.iterdir()) == [path]
    monkeypatch.setattr(Path, "replace", original_replace)
    reopened = Project.open(project.path)
    index = reopened.get_index()
    try:
        assert index.get_media(media_id) is None
        assert index.pending_annotation_media() == []
        deleted = index.get_media(media_id, include_deleted=True)
        assert deleted is not None
        assert deleted.object_count == (1 if existing_file else 0)
        assert (
            index._get_connection()
            .execute(
                "SELECT COALESCE(SUM(count), 0) FROM media_class_counts WHERE media_id = ?",
                (media_id,),
            )
            .fetchone()[0]
            == deleted.object_count
        )
    finally:
        index.close()
    if original_payload is not None:
        assert path.read_bytes() == original_payload
    command.undo()
    assert phases == ["redo", "undo"]
    assert project.load_annotations_for_image(image).annotations == _annotations(2)
    index = project.get_index()
    try:
        assert index.get_media(media_id).object_count == 2
        assert index.pending_annotation_media() == []
    finally:
        index.close()


def test_undo_published_counts_failure_is_recovered_on_reopen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    phases: list[str] = []
    command = DeleteProjectImageCommand(
        project=project, image_path=image, on_after_apply=phases.append
    )
    command.redo()
    original = ProjectIndex.reconcile_annotation_counts

    def fail_published(
        self: ProjectIndex, media_id: int, annotations: list[BBoxAnnotation]
    ) -> None:
        if annotations:
            raise RuntimeError("injected counts failure")
        original(self, media_id, annotations)

    monkeypatch.setattr(ProjectIndex, "reconcile_annotation_counts", fail_published)
    with pytest.raises(RuntimeError, match="counts failure"):
        command.undo()
    assert phases == ["redo"]
    index = ProjectIndex(project.index_path)
    try:
        assert index.pending_annotation_media() == [media_id]
        assert index.get_media(media_id) is None
    finally:
        index.close()
    monkeypatch.setattr(ProjectIndex, "reconcile_annotation_counts", original)
    reopened = Project.open(project.path)
    assert reopened.load_annotations_for_image(image).annotations == _annotations(2)
    index = reopened.get_index()
    try:
        assert index.get_media(media_id) is not None
        connection = index._get_connection()
        assert (
            connection.execute(
                "SELECT object_count FROM media WHERE id = ?", (media_id,)
            ).fetchone()[0]
            == 2
        )
        assert index.pending_annotation_media() == []
    finally:
        index.close()
    command.undo()
    index = project.get_index()
    try:
        assert index.get_media(media_id).object_count == 2
    finally:
        index.close()


def test_undo_missing_snapshot_class_fails_before_publication(tmp_path: Path) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    command = DeleteProjectImageCommand(project=project, image_path=image)
    command.redo()
    project.save_classes([])
    path = project.annotation_path_for_image(image)
    with pytest.raises(ValueError, match="missing classes"):
        command.undo()
    assert not path.exists()
    index = project.get_index()
    try:
        assert index.get_media(media_id) is None
        assert index.pending_annotation_media() == []
    finally:
        index.close()
    project.save_classes([{"id": 1, "name": "item", "color": None}])
    command.undo()
    assert project.load_annotations_for_image(image).annotations == _annotations(2)


def test_undo_fsync_failure_recovers_published_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    command = DeleteProjectImageCommand(project=project, image_path=image)
    command.redo()
    path = project.annotation_path_for_image(image)
    import visverity.services.undo.undo_commands as undo_commands

    original_sync = undo_commands.sync_directory

    def fail_sync(directory: Path) -> None:
        if directory == path.parent:
            raise OSError("injected directory fsync failure")
        original_sync(directory)

    monkeypatch.setattr(undo_commands, "sync_directory", fail_sync)
    with pytest.raises(OSError, match="directory fsync"):
        command.undo()
    assert path.exists()
    monkeypatch.setattr(undo_commands, "sync_directory", original_sync)
    reopened = Project.open(project.path)
    index = reopened.get_index()
    try:
        assert index.get_media(media_id) is not None
        assert index.get_media(media_id).object_count == 2
        assert index.pending_annotation_media() == []
    finally:
        index.close()
    assert reopened.load_annotations_for_image(image).annotations == _annotations(2)


@pytest.mark.parametrize("damage", ["invalid", "unreadable"])
def test_pending_restore_preserves_unreadable_nonmatching_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    project, media_id, image = _annotated_media(tmp_path)
    command = DeleteProjectImageCommand(project=project, image_path=image)
    command.redo()
    path = project.annotation_path_for_image(image)
    original_replace = Path.replace

    def fail_replace(self: Path, target: Path) -> Path:
        if target == path:
            raise OSError("injected publish failure")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="publish failure"):
        command.undo()
    monkeypatch.setattr(Path, "replace", original_replace)
    path.write_bytes(b"not valid json\n")
    if damage == "unreadable":
        original_read = Path.read_bytes

        def fail_read(self: Path) -> bytes:
            if self == path:
                raise PermissionError("injected unreadable file")
            return original_read(self)

        monkeypatch.setattr(Path, "read_bytes", fail_read)
    with pytest.raises(ValueError, match="pending|Pending"):
        project.get_index()
    index = ProjectIndex(project.index_path)
    try:
        assert index.pending_annotation_media() == [media_id]
        assert index.get_media(media_id) is None
    finally:
        index.close()
