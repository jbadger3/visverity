from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from PySide6.QtGui import QUndoStack

from visverity.dataset import media_roots
from visverity.dataset.media_roots import MediaRoots
from visverity.dataset.dataset import Dataset
from visverity.services.undo.undo_commands import (
    DeleteDatasetImageCommand,
    RestoreDatasetImageCommand,
)


def _new_dataset(tmp_path: Path) -> Dataset:
    return Dataset.create(tmp_path / "demo.slproj")


def test_delete_dataset_image_command_redo_undo_for_root_level_asset(
    tmp_path: Path,
) -> None:
    dataset = _new_dataset(tmp_path)
    image_path = (dataset.media_dir / "frame_a.png").resolve()
    image_path.write_bytes(b"img")
    rel_path = image_path.relative_to(dataset.path).as_posix()

    index = dataset.get_index()
    try:
        media_id = index.upsert_media(rel_path=rel_path)
        index.set_annotation_state(media_id, status="review")
        index.replace_media_class_counts(media_id, {("caption", -1): 3})
    finally:
        index.close()

    annotation_path = dataset.annotations_dir / f"{image_path.name}.jsonl"
    annotation_path.write_text(
        "".join(
            f'{{"id": {number}, "annotation_type": "caption", "caption": "frame"}}\n'
            for number in range(1, 4)
        ),
        encoding="utf-8",
    )

    command = DeleteDatasetImageCommand(dataset=dataset, image_path=image_path)
    command.redo()

    index = dataset.get_index()
    try:
        assert index.find_media_by_rel_path(rel_path) is None
    finally:
        index.close()
    assert annotation_path.exists()

    command.undo()

    index = dataset.get_index()
    try:
        restored = index.find_media_by_rel_path(rel_path)
        assert restored is not None
        state = index.get_annotation_state(restored.id)
        assert state is not None
        assert state.status == "review"
        assert restored.annotation_count == 3
    finally:
        index.close()
    assert annotation_path.exists()


def test_delete_dataset_image_command_redo_undo_for_copied_asset(
    tmp_path: Path,
) -> None:
    dataset = _new_dataset(tmp_path)
    copied_rel = Path("media") / "sub" / "frame_b.jpg"
    copied_abs = (dataset.path / copied_rel).resolve()
    copied_abs.parent.mkdir(parents=True, exist_ok=True)
    copied_abs.write_bytes(b"img")

    index = dataset.get_index()
    try:
        media_id = index.upsert_media(rel_path=copied_rel.as_posix())
        index.set_annotation_state(media_id, status="done")
        index.replace_media_class_counts(media_id, {("caption", -1): 1})
    finally:
        index.close()

    annotation_path = dataset.annotation_path_for_image(copied_abs)
    annotation_path.parent.mkdir(parents=True, exist_ok=True)
    annotation_path.write_text(
        '{"id": 1, "annotation_type": "caption", "caption": "frame"}\n',
        encoding="utf-8",
    )

    command = DeleteDatasetImageCommand(dataset=dataset, image_path=copied_abs)
    command.redo()

    index = dataset.get_index()
    try:
        assert index.find_media_by_rel_path(copied_rel.as_posix()) is None
    finally:
        index.close()
    assert annotation_path.exists()

    command.undo()

    index = dataset.get_index()
    try:
        restored = index.find_media_by_rel_path(copied_rel.as_posix())
        assert restored is not None
        state = index.get_annotation_state(restored.id)
        assert state is not None
        assert state.status == "done"
    finally:
        index.close()
    assert annotation_path.exists()


def test_delete_and_undo_linked_media_preserves_external_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    dataset = _new_dataset(tmp_path)
    import_id = uuid4()
    root = tmp_path / "source"
    image_path = root / "train/images/dog.jpg"
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b"external image")
    MediaRoots(dataset.uuid).set(import_id, root)
    index = dataset.get_index()
    try:
        media_id = index.upsert_media(rel_path="train/images/dog.jpg")
        index._get_connection().execute(
            "UPDATE media SET import_id = ?, is_linked = 1 WHERE id = ?",
            (str(import_id), media_id),
        )
        index.replace_media_class_counts(media_id, {("caption", -1): 1})
        media = index.get_media(media_id)
        assert media is not None
    finally:
        index.close()
    annotation_path = dataset.annotation_path_for_media(media)
    annotation_path.parent.mkdir(parents=True)
    annotation_path.write_text(
        '{"id": 1, "annotation_type": "caption", "caption": "dog"}\n'
    )

    command = DeleteDatasetImageCommand(dataset=dataset, image_path=image_path)
    command.redo()
    assert image_path.read_bytes() == b"external image"
    assert annotation_path.exists()
    command.undo()
    assert image_path.read_bytes() == b"external image"
    assert annotation_path.exists()
    index = dataset.get_index()
    try:
        restored = index.get_media(media_id)
        assert restored is not None
        assert restored.import_id == str(import_id)
        assert restored.is_linked
        assert restored.annotation_count == 1
    finally:
        index.close()


def test_restore_deleted_media_with_missing_jsonl_resets_counts(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)
    image = dataset.media_dir / "missing.png"
    image.write_bytes(b"image")
    index = dataset.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/missing.png")
        index.replace_media_class_counts(media_id, {("caption", -1): 2})
        index.set_annotation_state(media_id, status="review")
    finally:
        index.close()
    dataset.delete_image(image)

    assert dataset.restore_deleted_media(media_id) is True
    assert dataset.annotation_path_for_image(image).read_bytes() == b""
    index = dataset.get_index()
    try:
        restored = index.get_media(media_id)
        assert restored is not None
        assert restored.annotation_count == 0
        assert restored.annotation_status == "review"
    finally:
        index.close()


def test_restore_deleted_media_undo_redo_preserves_annotations(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)
    image = dataset.media_dir / "restore.png"
    image.write_bytes(b"image")
    index = dataset.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/restore.png")
        index.replace_media_class_counts(media_id, {("caption", -1): 1})
        index.set_annotation_state(media_id, status="review")
    finally:
        index.close()
    annotation = dataset.annotation_path_for_image(image)
    annotation.write_bytes(b'{"caption":"preserved"}\n')
    dataset.delete_image(image)
    stack = QUndoStack()
    updates = []
    stack.push(
        RestoreDatasetImageCommand(
            dataset=dataset,
            media_id=media_id,
            on_after_apply=lambda recreated: updates.append(recreated),
        )
    )
    stack.undo()
    stack.redo()
    assert updates == [False, False, False]
    assert annotation.read_bytes() == b'{"caption":"preserved"}\n'
    index = dataset.get_index()
    try:
        record = index.get_media(media_id)
        assert record is not None
        assert record.annotation_count == 1
        assert record.annotation_status == "review"
    finally:
        index.close()


def test_delete_and_undo_unmapped_linked_media_by_id(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)
    index = dataset.get_index()
    try:
        media = index.insert_imported_media(
            import_id=uuid4(), logical_path="images/dog.jpg", is_linked=True
        )
    finally:
        index.close()
    annotation = dataset.annotation_path_for_media(media)
    annotation.parent.mkdir(parents=True)
    annotation.write_text('{"id": 1, "annotation_type": "caption", "caption": "dog"}\n')
    command = DeleteDatasetImageCommand(
        dataset=dataset, image_path=None, media_id=media.id
    )
    command.redo()
    assert annotation.exists()
    command.undo()
    assert annotation.exists()
    index = dataset.get_index()
    try:
        assert index.get_media(media.id) is not None
    finally:
        index.close()
