from __future__ import annotations

from typing import Any

from visverity.services.undo.undo_commands import (
    DeleteImageAnnotationsCommand,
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


def test_replace_image_annotations_command_redo_undo_use_callback_signature_without_window() -> None:
    calls: list[tuple[list[dict[str, Any]], str | None]] = []

    command = ReplaceImageAnnotationsCommand(
        old_annotations=[{"id": 1}],
        new_annotations=[{"id": 1}, {"id": 2}],
        old_selected_key="id:1",
        new_selected_key="id:2",
        on_apply=lambda annotations, selected_key: calls.append((annotations, selected_key)) or True,
        description="Replace",
    )

    command.redo()
    command.undo()

    assert calls == [([{"id": 1}, {"id": 2}], "id:2"), ([{"id": 1}], "id:1")]


def test_delete_image_annotations_command_redo_undo_use_callback_signature_without_window() -> None:
    calls: list[tuple[list[tuple[int, dict[str, Any]]], str | None, bool]] = []

    command = DeleteImageAnnotationsCommand(
        removed_entries=[(3, {"id": 4}), (1, {"id": 2})],
        old_selected_key="id:4",
        new_selected_key=None,
        on_apply=lambda entries, selected_key, restore: calls.append((entries, selected_key, restore)) or True,
        description="Delete",
    )

    command.redo()
    command.undo()

    assert calls == [
        ([(1, {"id": 2}), (3, {"id": 4})], None, False),
        ([(1, {"id": 2}), (3, {"id": 4})], "id:4", True),
    ]
