from PySide6.QtGui import QUndoCommand

import pytest

from visverity.projects.project import Project
from visverity.services.undo.undo_commands import (
    DeleteProjectImageCommand,
    ReplaceImageAnnotationsCommand,
)
from visverity.services.undo.undo_manager import UndoManager


class _Command(QUndoCommand):
    def __init__(self, values: list[str]) -> None:
        super().__init__()
        self.values = values

    def redo(self) -> None:
        self.values.append("redo")

    def undo(self) -> None:
        self.values.append("undo")


def test_block_preserves_history_and_prevents_push_undo_and_redo() -> None:
    values: list[str] = []
    manager = UndoManager()
    manager.push_command(_Command(values))
    manager.set_blocked(True)
    manager.undo()
    manager.push_command(_Command(values))
    assert values == ["redo"]
    assert manager.index() == manager.count() == 1
    assert not manager.can_undo()
    manager.set_blocked(False)
    manager.undo()
    manager.set_blocked(True)
    manager.redo()
    assert values == ["redo", "undo"]
    assert manager.index() == 0
    assert not manager.can_redo()
    manager.set_blocked(False)
    manager.redo()
    assert values == ["redo", "undo", "redo"]


@pytest.mark.parametrize("operation", ["push", "undo", "redo"])
def test_nested_history_calls_cannot_interrupt_annotation_transition(
    operation: str,
) -> None:
    manager = UndoManager()
    nested_values: list[str] = []
    applied: list[list[str]] = []
    trigger = False

    def apply(annotations, selection):
        applied.append(selection)
        if trigger:
            manager.push_command(_Command(nested_values))
            manager.undo()
            manager.redo()
        return True

    def command() -> ReplaceImageAnnotationsCommand:
        return ReplaceImageAnnotationsCommand([], [], ["old"], ["new"], apply)

    manager.push_command(command())
    if operation == "redo":
        manager.undo()
    trigger = True
    if operation == "push":
        manager.push_command(command())
    elif operation == "undo":
        manager.undo()
    else:
        manager.redo()
    trigger = False
    assert nested_values == []
    assert (manager.index(), manager.count()) == (
        (2, 2) if operation == "push" else (0, 1) if operation == "undo" else (1, 1)
    )
    manager.redo() if operation == "undo" else manager.undo()
    assert applied[-1] == (["new"] if operation == "undo" else ["old"])


def test_failed_initial_delete_keeps_undo_and_redo_history(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    image = project.media_dir / "a.png"
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    manager = UndoManager()
    values: list[str] = []
    manager.push_command(_Command(values))
    manager.undo()
    command = DeleteProjectImageCommand(project=project, image_path=image)

    def failed_delete(path: object) -> None:
        raise ValueError("unreadable annotations")

    monkeypatch.setattr(project, "delete_image", failed_delete)
    with pytest.raises(ValueError, match="unreadable annotations"):
        manager.push_command(command)
    assert manager.index() == 0
    assert manager.count() == 1
    assert manager.can_redo()


def test_failed_delete_undo_redo_do_not_advance_history(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    image = project.media_dir / "a.png"
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    manager = UndoManager()
    command = DeleteProjectImageCommand(project=project, image_path=image)
    manager.push_command(command)
    assert manager.index() == 1

    original_load = project.load_annotations_for_image

    def failed_load(*args, **kwargs):
        raise ValueError(f"Unable to load {image}.jsonl")

    monkeypatch.setattr(project, "load_annotations_for_image", failed_load)
    with pytest.raises(ValueError, match="Unable to load"):
        manager.undo()
    assert manager.index() == 1
    monkeypatch.setattr(project, "load_annotations_for_image", original_load)
    manager.undo()
    assert manager.index() == 0

    def failed_delete(path: object) -> None:
        raise ValueError(f"Unable to delete {image}")

    monkeypatch.setattr(project, "delete_image", failed_delete)
    with pytest.raises(ValueError, match="Unable to delete"):
        manager.redo()
    assert manager.index() == 0
    assert manager.can_redo()
