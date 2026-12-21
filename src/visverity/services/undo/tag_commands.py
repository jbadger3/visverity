"""Undoable project tag edits."""

from __future__ import annotations

import logging
import sqlite3
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QUndoCommand

from visverity.projects.index_models import TagRecord

if TYPE_CHECKING:
    from visverity.projects.project import Project
    from visverity.projects.project_index import ProjectIndex

_logger = logging.getLogger(__name__)


class TagChangeNotifier(QObject):
    """Publish persisted tag changes and renamed/deleted filter values."""

    assignmentsChanged = Signal(object, int, object)  # Project, media ID, saved IDs
    definitionsChanged = Signal(object, object)  # Project, dict[str, str | None]


class TagCommandError(RuntimeError):
    """A tag edit could not be persisted."""


class TagCommand(QUndoCommand):
    """Persist tag changes without raising through Qt virtual callbacks."""

    def __init__(
        self, description: str, project: Project, notifier: TagChangeNotifier
    ) -> None:
        super().__init__(description)
        self.project = project
        self.notifier = notifier
        self.error: Exception | None = None

    def _apply(self, undo: bool) -> None:
        self.error = None
        try:
            self.project.require_editable()
            index = self.project.get_index()
            try:
                with index.transaction():
                    renamed = self._write(index, undo)
            finally:
                index.close()
        except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
            self.error = exc
            _logger.exception("Could not save tag change")
        else:
            self._notify_changed(undo, renamed)

    def _notify_changed(self, undo: bool, renamed: dict[str, str | None]) -> None:
        self.notifier.definitionsChanged.emit(self.project, renamed)

    def _write(self, index: ProjectIndex, undo: bool) -> dict[str, str | None]:
        raise NotImplementedError

    def redo(self) -> None:
        """Apply the tag edit."""
        self._apply(False)

    def undo(self) -> None:
        """Restore the previous tag state."""
        self._apply(True)


class CreateTagCommand(TagCommand):
    """Create a tag and retain its ID when replaying creation."""

    def __init__(
        self, project: Project, notifier: TagChangeNotifier, name: str
    ) -> None:
        super().__init__(f"Create Tag '{name}'", project, notifier)
        self.name = name.strip()
        self.tag: TagRecord | None = None

    def _write(self, index: ProjectIndex, undo: bool) -> dict[str, str | None]:
        if self.tag is None:
            if undo:
                raise ValueError("Cannot undo a tag that was not created.")
            self.tag = TagRecord(index.create_tag(self.name), self.name, None)
        elif undo:
            index.delete_tag(self.tag.id)
            return {self.tag.name: None}
        else:
            index.restore_tag(self.tag, ())
        return {}


class SetMediaTagsCommand(TagCommand):
    """Replace one file's tags, independently of the current selection."""

    def __init__(
        self,
        project: Project,
        notifier: TagChangeNotifier,
        media_id: int,
        before: frozenset[int],
        after: frozenset[int],
    ) -> None:
        super().__init__("Change File Tags", project, notifier)
        self.media_id = media_id
        self.before = before
        self.after = after

    def _write(self, index: ProjectIndex, undo: bool) -> dict[str, str | None]:
        index.set_media_tags(self.media_id, self.before if undo else self.after)
        return {}

    def _notify_changed(self, undo: bool, renamed: dict[str, str | None]) -> None:
        self.notifier.assignmentsChanged.emit(
            self.project, self.media_id, self.before if undo else self.after
        )


class UpdateTagCommand(TagCommand):
    """Rename or recolor a tag while keeping assignments stable."""

    def __init__(
        self,
        project: Project,
        notifier: TagChangeNotifier,
        before: TagRecord,
        after: TagRecord,
    ) -> None:
        super().__init__(f"Edit Tag '{before.name}'", project, notifier)
        self.before = before
        self.after = after

    def _write(self, index: ProjectIndex, undo: bool) -> dict[str, str | None]:
        source, target = (
            (self.after, self.before) if undo else (self.before, self.after)
        )
        index.update_tag(target.id, target.name, target.color)
        return {source.name: target.name} if source.name != target.name else {}


class DeleteTagCommand(TagCommand):
    """Delete a tag, retaining its assignments for undo."""

    def __init__(
        self,
        project: Project,
        notifier: TagChangeNotifier,
        tag: TagRecord,
        media_ids: tuple[int, ...],
    ) -> None:
        super().__init__(f"Delete Tag '{tag.name}'", project, notifier)
        self.tag = tag
        self.media_ids = media_ids

    def _write(self, index: ProjectIndex, undo: bool) -> dict[str, str | None]:
        if undo:
            index.restore_tag(self.tag, self.media_ids)
            return {}
        index.delete_tag(self.tag.id)
        return {self.tag.name: None}
