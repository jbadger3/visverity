from __future__ import annotations

from pathlib import Path
import re
from typing import Any

import pytest

from visverity.annotation.types import BBoxAnnotation, RLEMask
from visverity.services.undo.undo_commands import (
    DeleteImageAnnotationsCommand,
    DeleteDatasetImageCommand,
    ReplaceImageAnnotationsCommand,
    SetClassArchivedCommand,
    UpdateAnnotationBBoxCommand,
    UpdateAnnotationMaskCommand,
    UpdateAnnotationPolygonCommand,
)
from visverity.services.undo.undo_manager import (
    AnnotationImageMismatchError,
    UndoManager,
)
from visverity.state.app_state import AppState


def test_bbox_command_merges_when_context_and_key_match() -> None:
    apply_calls: list[tuple[str, tuple[float, float, float, float]]] = []

    command_a = UpdateAnnotationBBoxCommand(
        "id:1",
        (0.0, 0.0, 10.0, 10.0),
        (1.0, 0.0, 10.0, 10.0),
        lambda key, bbox: apply_calls.append((key, bbox)) or True,
        merge_context=("dataset-a", "image-1", "id:1"),
        media_id=1,
        image_path=Path("image-1"),
    )
    command_b = UpdateAnnotationBBoxCommand(
        "id:1",
        (1.0, 0.0, 10.0, 10.0),
        (2.0, 0.0, 10.0, 10.0),
        lambda key, bbox: apply_calls.append((key, bbox)) or True,
        merge_context=("dataset-a", "image-1", "id:1"),
        media_id=1,
        image_path=Path("image-1"),
    )

    merged = command_a.mergeWith(command_b)

    assert merged is True
    assert command_a.new_bbox == (2.0, 0.0, 10.0, 10.0)


def test_bbox_command_does_not_merge_when_context_differs() -> None:
    command_a = UpdateAnnotationBBoxCommand(
        "id:1",
        (0.0, 0.0, 10.0, 10.0),
        (1.0, 0.0, 10.0, 10.0),
        lambda _key, _bbox: True,
        merge_context=("dataset-a", "image-1", "id:1"),
        media_id=1,
        image_path=Path("image-1"),
    )
    command_b = UpdateAnnotationBBoxCommand(
        "id:1",
        (1.0, 0.0, 10.0, 10.0),
        (2.0, 0.0, 10.0, 10.0),
        lambda _key, _bbox: True,
        merge_context=("dataset-a", "image-2", "id:1"),
        media_id=2,
        image_path=Path("image-2"),
    )

    assert command_a.mergeWith(command_b) is False


def test_polygon_command_does_not_merge_when_annotation_key_differs() -> None:
    command_a = UpdateAnnotationPolygonCommand(
        "id:1",
        [[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]],
        [[(0.0, 0.0), (2.0, 0.0), (2.0, 1.0)]],
        lambda _key, _polygons: True,
        merge_context=("dataset-a", "image-1", "id:1"),
        media_id=1,
        image_path=Path("image-1"),
    )
    command_b = UpdateAnnotationPolygonCommand(
        "id:2",
        [[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]],
        [[(0.0, 0.0), (3.0, 0.0), (3.0, 1.0)]],
        lambda _key, _polygons: True,
        merge_context=("dataset-a", "image-1", "id:1"),
        media_id=1,
        image_path=Path("image-1"),
    )

    assert command_a.mergeWith(command_b) is False


def test_replace_image_annotations_command_redo_undo_use_callback_signature_without_window() -> (
    None
):
    calls: list[tuple[list[dict[str, Any]], list[str], tuple[dict[str, Any], ...]]] = []

    command = ReplaceImageAnnotationsCommand(
        old_annotations=[{"id": 1}],
        new_annotations=[{"id": 1}, {"id": 2}],
        old_selected_keys=["id:1"],
        new_selected_keys=["id:2"],
        on_apply=lambda annotations, selected_keys, restored: (
            calls.append((annotations, selected_keys, restored)) or True
        ),
        description="Replace",
        media_id=1,
        image_path=Path("image-1"),
    )

    command.redo()
    command.undo()

    assert calls == [
        ([{"id": 1}, {"id": 2}], ["id:2"], ({"id": 1},)),
        ([{"id": 1}], ["id:1"], ({"id": 1},)),
    ]


def test_delete_image_annotations_command_redo_undo_use_callback_signature_without_window() -> (
    None
):
    calls: list[tuple[list[tuple[int, dict[str, Any]]], list[str], bool]] = []

    command = DeleteImageAnnotationsCommand(
        removed_entries=[(3, {"id": 4}), (1, {"id": 2})],
        old_selected_keys=["id:4"],
        new_selected_keys=[],
        on_apply=lambda entries, selected_keys, restore: (
            calls.append((entries, selected_keys, restore)) or True
        ),
        description="Delete",
        media_id=1,
        image_path=Path("image-1"),
    )

    command.redo()
    command.undo()

    assert calls == [
        ([(1, {"id": 2}), (3, {"id": 4})], [], False),
        ([(1, {"id": 2}), (3, {"id": 4})], ["id:4"], True),
    ]


@pytest.mark.parametrize("kind", ["bbox", "mask", "polygon", "replace", "delete"])
def test_annotation_undo_and_redo_require_original_image(kind: str) -> None:
    calls = []

    def apply(*args):
        calls.append(args)
        return True

    kwargs = {"media_id": 1, "image_path": Path("media/original.png")}
    if kind == "bbox":
        command = UpdateAnnotationBBoxCommand(
            "id:1", (0, 0, 1, 1), (1, 1, 1, 1), apply, **kwargs
        )
    elif kind == "mask":
        command = UpdateAnnotationMaskCommand(
            "id:1",
            RLEMask(size=(1, 1), counts="1"),
            RLEMask(size=(1, 1), counts="0"),
            apply,
            **kwargs,
        )
    elif kind == "polygon":
        command = UpdateAnnotationPolygonCommand(
            "id:1", [], [[(0, 0)]], apply, **kwargs
        )
    elif kind == "replace":
        command = ReplaceImageAnnotationsCommand([], [], [], [], apply, **kwargs)
    else:
        command = DeleteImageAnnotationsCommand(
            [(0, BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 1, 1)))],
            [],
            [],
            apply,
            **kwargs,
        )

    manager = UndoManager()
    manager.push_command(command)
    assert len(calls) == 1
    for selected_media_id in (2, None):
        with pytest.raises(
            AnnotationImageMismatchError, match=re.escape(str(kwargs["image_path"]))
        ):
            manager.undo(selected_media_id=selected_media_id)
        assert manager.index() == 1
        assert len(calls) == 1
    with pytest.raises(
        AnnotationImageMismatchError, match=re.escape(str(kwargs["image_path"]))
    ):
        manager.undo(selected_media_id=1, selected_image_path=Path("media/other.png"))
    assert manager.index() == 1
    assert len(calls) == 1
    manager.undo(selected_media_id=1, selected_image_path=Path("media/original.png"))
    assert manager.index() == 0
    assert len(calls) == 2
    with pytest.raises(
        AnnotationImageMismatchError, match=re.escape(str(kwargs["image_path"]))
    ):
        manager.redo(selected_media_id=2)
    assert manager.index() == 0
    assert len(calls) == 2
    manager.redo(selected_media_id=1, selected_image_path=Path("media/original.png"))
    assert manager.index() == 1
    assert len(calls) == 3


@pytest.mark.parametrize(
    ("media_id", "image_path"),
    [(None, Path("media/a.png")), (1, None)],
)
def test_unidentified_image_cannot_be_undone(
    media_id: int | None, image_path: Path | None
) -> None:
    calls = []
    command = ReplaceImageAnnotationsCommand(
        [],
        [],
        [],
        [],
        lambda *args: calls.append(args) or True,
        media_id=media_id,
        image_path=image_path,
    )
    manager = UndoManager()
    manager.push_command(command)
    with pytest.raises(AnnotationImageMismatchError, match="unavailable"):
        manager.undo(selected_media_id=None)
    assert manager.index() == 1
    assert len(calls) == 1


def test_class_and_annotation_commands_keep_chronological_history() -> None:
    state = AppState()
    state.dataset.classes = [{"id": 1, "name": "Person"}]
    archive_states = []
    command = ReplaceImageAnnotationsCommand(
        [], [], [], [], lambda *_args: True, media_id=1, image_path=Path("media/a.png")
    )
    manager = UndoManager()
    manager.push_command(command)
    manager.push_command(
        SetClassArchivedCommand(
            state,
            1,
            True,
            lambda class_id, value: archive_states.append((class_id, value)),
        )
    )
    manager.undo(selected_media_id=2)
    assert archive_states[-1] == (1, False)
    with pytest.raises(AnnotationImageMismatchError):
        manager.undo(selected_media_id=2)
    assert manager.index() == 1
    manager.undo(selected_media_id=1, selected_image_path=Path("media/a.png"))
    manager.redo(selected_media_id=1, selected_image_path=Path("media/a.png"))
    manager.redo(selected_media_id=2)
    assert archive_states[-1] == (1, True)


def test_image_delete_undo_is_blocked_after_access_changes(tmp_path) -> None:
    from visverity.dataset.dataset import (
        Dataset,
        DatasetAccessError,
        DatasetAccessMode,
    )

    dataset = Dataset.create(tmp_path / "project")
    image = dataset.media_dir / "image.png"
    image.write_bytes(b"image")
    index = dataset.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    annotation = dataset.annotation_path_for_image(image)
    annotation.write_text("saved annotation")
    command = DeleteDatasetImageCommand(dataset=dataset, image_path=image)
    command.redo()
    assert annotation.read_text() == "saved annotation"
    dataset.set_access_mode(DatasetAccessMode.HISTORICAL_READ_ONLY)

    with pytest.raises(DatasetAccessError, match="individual commit"):
        command.undo()

    assert annotation.read_text() == "saved annotation"
    index = dataset.get_index()
    try:
        media = index.get_media(media_id)
        assert media is None or media.is_deleted
    finally:
        index.close()
