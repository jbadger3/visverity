from pathlib import Path

import pytest

from visverity.projects.project import Project, ProjectAccessMode
from visverity.services.undo.tag_commands import (
    SetMediaTagsCommand,
    TagChangeNotifier,
    TagCommandError,
)
from visverity.services.undo.undo_manager import UndoManager


def test_assignment_command_persists_across_reopening_and_reports_failed_undo(
    tmp_path: Path, qapp
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/file.png")
        tag_id = index.create_tag("Night")
    finally:
        index.close()
    notifier = TagChangeNotifier()
    changes = []
    definitions = []
    notifier.assignmentsChanged.connect(
        lambda _project, media_id, assigned: changes.append((media_id, assigned))
    )
    notifier.definitionsChanged.connect(
        lambda _project, renamed: definitions.append(renamed)
    )
    manager = UndoManager()
    manager.push_command(
        SetMediaTagsCommand(
            project, notifier, media_id, frozenset(), frozenset({tag_id})
        )
    )
    index = project.get_index()
    try:
        assert index.media_tag_ids(media_id) == frozenset({tag_id})
    finally:
        index.close()
    manager.undo()
    manager.redo()
    project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    with pytest.raises(TagCommandError):
        manager.undo()
    assert manager.count() == 0
    assert changes == [
        (media_id, frozenset({tag_id})),
        (media_id, frozenset()),
        (media_id, frozenset({tag_id})),
    ]
    assert definitions == []
    index = project.get_index()
    try:
        assert index.media_tag_ids(media_id) == frozenset({tag_id})
    finally:
        index.close()
