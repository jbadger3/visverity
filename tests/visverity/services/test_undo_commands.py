from __future__ import annotations

from typing import Any

import pytest

from visverity.services.undo.undo_commands import (
    DeleteImageAnnotationsCommand,
    DeleteProjectImageCommand,
    ReplaceImageAnnotationsCommand,
    UpdateAnnotationBBoxCommand,
    UpdateAnnotationPolygonCommand,
)


def test_bbox_command_merges_when_context_and_key_match() -> None:
    apply_calls: list[tuple[str, tuple[float, float, float, float]]] = []

    command_a = UpdateAnnotationBBoxCommand(
        "id:1",
        (0.0, 0.0, 10.0, 10.0),
        (1.0, 0.0, 10.0, 10.0),
        lambda key, bbox: apply_calls.append((key, bbox)) or True,
        merge_context=("project-a", "image-1", "id:1"),
    )
    command_b = UpdateAnnotationBBoxCommand(
        "id:1",
        (1.0, 0.0, 10.0, 10.0),
        (2.0, 0.0, 10.0, 10.0),
        lambda key, bbox: apply_calls.append((key, bbox)) or True,
        merge_context=("project-a", "image-1", "id:1"),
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
        merge_context=("project-a", "image-1", "id:1"),
    )
    command_b = UpdateAnnotationBBoxCommand(
        "id:1",
        (1.0, 0.0, 10.0, 10.0),
        (2.0, 0.0, 10.0, 10.0),
        lambda _key, _bbox: True,
        merge_context=("project-a", "image-2", "id:1"),
    )

    assert command_a.mergeWith(command_b) is False


def test_polygon_command_does_not_merge_when_annotation_key_differs() -> None:
    command_a = UpdateAnnotationPolygonCommand(
        "id:1",
        [[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]],
        [[(0.0, 0.0), (2.0, 0.0), (2.0, 1.0)]],
        lambda _key, _polygons: True,
        merge_context=("project-a", "image-1", "id:1"),
    )
    command_b = UpdateAnnotationPolygonCommand(
        "id:2",
        [[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]],
        [[(0.0, 0.0), (3.0, 0.0), (3.0, 1.0)]],
        lambda _key, _polygons: True,
        merge_context=("project-a", "image-1", "id:1"),
    )

    assert command_a.mergeWith(command_b) is False


def test_replace_image_annotations_command_redo_undo_use_callback_signature_without_window() -> (
    None
):
    calls: list[tuple[list[dict[str, Any]], list[str]]] = []

    command = ReplaceImageAnnotationsCommand(
        old_annotations=[{"id": 1}],
        new_annotations=[{"id": 1}, {"id": 2}],
        old_selected_keys=["id:1"],
        new_selected_keys=["id:2"],
        on_apply=lambda annotations, selected_keys: (
            calls.append((annotations, selected_keys)) or True
        ),
        description="Replace",
    )

    command.redo()
    command.undo()

    assert calls == [([{"id": 1}, {"id": 2}], ["id:2"]), ([{"id": 1}], ["id:1"])]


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
    )

    command.redo()
    command.undo()

    assert calls == [
        ([(1, {"id": 2}), (3, {"id": 4})], [], False),
        ([(1, {"id": 2}), (3, {"id": 4})], ["id:4"], True),
    ]


def test_image_delete_undo_is_blocked_after_access_changes(tmp_path) -> None:
    from visverity.projects.project import (
        Project,
        ProjectAccessError,
        ProjectAccessMode,
    )

    project = Project.create(tmp_path / "project")
    image = project.media_dir / "image.png"
    image.write_bytes(b"image")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    annotation = project.annotation_path_for_image(image)
    annotation.write_text("saved annotation")
    command = DeleteProjectImageCommand(project=project, image_path=image)
    command.redo()
    assert not annotation.exists()
    project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)

    with pytest.raises(ProjectAccessError, match="individual commit"):
        command.undo()

    assert not annotation.exists()
    index = project.get_index()
    try:
        media = index.get_media(media_id)
        assert media is None or media.is_deleted
    finally:
        index.close()
