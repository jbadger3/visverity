"""Undo/Redo management for Visverity."""

from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterator

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack

from visverity.services.undo.undo_commands import (
    AnnotationCommand,
    AddClassCommand,
    ClassCommand,
    DeleteProjectImageCommand,
    RemoveClassCommand,
)

if TYPE_CHECKING:
    from visverity.projects.project import Project


@dataclass
class AnnotationTransition:
    """Outcome of an annotation history transition."""

    allowed: bool = True
    rejected: bool = False


class UndoManager(QObject):
    """Manages undo/redo operations for the application.

    This manager wraps QUndoStack and provides a centralized way to
    push commands and manage undo/redo state.
    """

    blockedChanged = Signal(bool)

    def __init__(self, undo_limit: int = 100):
        """Initialize the undo manager.

        Args:
            undo_limit: Maximum number of commands to keep in the stack.
        """
        super().__init__()
        self._blocked = False
        self._class_blocked = False
        self._annotation_transition_active = False
        self._failed_delete_command: DeleteProjectImageCommand | None = None
        self._annotation_guard: Callable[
            [], AbstractContextManager[AnnotationTransition]
        ] = lambda: nullcontext(AnnotationTransition())
        self.undo_stack = QUndoStack()
        self.undo_stack.setUndoLimit(undo_limit)

    def set_annotation_guard(
        self, guard: Callable[[], AbstractContextManager[AnnotationTransition]]
    ) -> None:
        """Set the guard held around annotation history transitions."""
        self._annotation_guard = guard

    @contextmanager
    def _guard(self, command: QUndoCommand | None) -> Iterator[AnnotationTransition]:
        if isinstance(command, AnnotationCommand):
            self._annotation_transition_active = True
            try:
                with self._annotation_guard() as transition:
                    yield transition
            finally:
                self._annotation_transition_active = False
        else:
            yield AnnotationTransition()

    def set_blocked(self, blocked: bool) -> None:
        """Block command execution without altering the undo history."""
        if blocked != self._blocked:
            self._blocked = blocked
            self.blockedChanged.emit(blocked)

    def set_class_blocked(self, blocked: bool) -> None:
        """Block class history transitions while class state is stale."""
        if self._class_blocked != blocked:
            self._class_blocked = blocked
            self.blockedChanged.emit(self._blocked)

    def preserve_imported_classes(
        self, previous: list[dict[str, Any]], current: list[dict[str, Any]]
    ) -> None:
        """Keep newly imported classes in older class-command snapshots."""
        previous_ids = {item.get("id") for item in previous}
        added = [item for item in current if item.get("id") not in previous_ids]
        added_ids = {item.get("id") for item in added}
        added_names = {item.get("name") for item in added}
        if not added:
            return
        for i in range(self.undo_stack.count()):
            command = self.undo_stack.command(i)
            if not isinstance(command, (AddClassCommand, RemoveClassCommand)):
                continue
            historical_ids = {item.get("id") for item in command.old_classes}
            target_id = (
                command.class_def.get("id")
                if isinstance(command, AddClassCommand)
                else command.class_id
            )
            historical_names = {item.get("name") for item in command.old_classes}
            if isinstance(command, AddClassCommand):
                historical_names.add(command.class_def.get("name"))
            if (
                historical_ids & added_ids
                or target_id in added_ids
                or historical_names & added_names
            ):
                command.blocked_by_import = True
            else:
                command.old_classes.extend(dict(item) for item in added)

    def _class_transition_blocked(self, command: QUndoCommand | None) -> bool:
        return isinstance(command, ClassCommand) and (
            self._class_blocked or command.blocked_by_import
        )

    def push_command(self, command: QUndoCommand) -> None:
        """Push a command onto the undo stack.

        The command's redo() method is called immediately.

        Args:
            command: The command to execute and push.
        """
        if (
            not self._blocked
            and not self._annotation_transition_active
            and not self._class_transition_blocked(command)
        ):
            with self._guard(command) as transition:
                if transition.allowed and not self._blocked:
                    if isinstance(command, AnnotationCommand):
                        command.redo()
                        if transition.rejected:
                            return
                        command.skip_next_stack_transition()
                    if isinstance(command, DeleteProjectImageCommand):
                        command.prepare_for_push()
                    self.undo_stack.push(command)

    def undo(self) -> None:
        """Undo the last command."""
        if not self._blocked and not self._annotation_transition_active:
            index = self.undo_stack.index()
            command = self.undo_stack.command(index - 1) if index else None
            if self._class_transition_blocked(command):
                return
            with self._guard(command) as transition:
                if transition.allowed and not self._blocked:
                    if isinstance(command, AnnotationCommand):
                        command.undo()
                        if transition.rejected:
                            return
                        command.skip_next_stack_transition()
                    if isinstance(command, DeleteProjectImageCommand):
                        try:
                            command.prepare_for_undo()
                        except Exception:
                            if command.undo_load_failed:
                                self._failed_delete_command = command
                            raise
                        self._failed_delete_command = None
                    self.undo_stack.undo()

    def redo(self) -> None:
        """Redo the last undone command."""
        if not self._blocked and not self._annotation_transition_active:
            index = self.undo_stack.index()
            command = (
                self.undo_stack.command(index)
                if index < self.undo_stack.count()
                else None
            )
            if self._class_transition_blocked(command):
                return
            with self._guard(command) as transition:
                if transition.allowed and not self._blocked:
                    if isinstance(command, AnnotationCommand):
                        command.redo()
                        if transition.rejected:
                            return
                        command.skip_next_stack_transition()
                    if isinstance(command, DeleteProjectImageCommand):
                        command.prepare_for_push()
                    self.undo_stack.redo()

    def can_undo(self) -> bool:
        """Check if undo is available.

        Returns:
            True if there are commands to undo.
        """
        index = self.undo_stack.index()
        command = self.undo_stack.command(index - 1) if index else None
        return (
            not self._blocked
            and not self._class_transition_blocked(command)
            and self.undo_stack.canUndo()
        )

    def can_redo(self) -> bool:
        """Check if redo is available.

        Returns:
            True if there are commands to redo.
        """
        index = self.undo_stack.index()
        command = (
            self.undo_stack.command(index) if index < self.undo_stack.count() else None
        )
        return (
            not self._blocked
            and not self._class_transition_blocked(command)
            and self.undo_stack.canRedo()
        )

    def undo_text(self) -> str:
        """Get the text describing the undo command.

        Returns:
            Description of the next command to undo.
        """
        return self.undo_stack.undoText()

    def redo_text(self) -> str:
        """Get the text describing the redo command.

        Returns:
            Description of the next command to redo.
        """
        return self.undo_stack.redoText()

    def clear(self) -> None:
        """Clear all commands from the undo stack."""
        self._failed_delete_command = None
        self.undo_stack.clear()

    def reload_failed_delete_annotations(self, project: Project | None) -> bool:
        """Reload a deleted image that blocked a history transition."""
        command = self._failed_delete_command
        if command is None:
            return False
        if not any(
            self.undo_stack.command(i) is command
            for i in range(self.undo_stack.count())
        ):
            self._failed_delete_command = None
            return False
        if not command.reload_failed_annotations(project):
            return False
        self._failed_delete_command = None
        return True

    def set_clean(self) -> None:
        """Mark the current state as clean (no unsaved changes)."""
        self.undo_stack.setClean()

    def is_clean(self) -> bool:
        """Check if the current state is clean.

        Returns:
            True if there are no unsaved changes since the last setClean().
        """
        return self.undo_stack.isClean()

    def set_undo_limit(self, limit: int) -> None:
        """Set the maximum number of commands to keep.

        Args:
            limit: Maximum number of commands.
        """
        self.undo_stack.setUndoLimit(limit)

    def index(self) -> int:
        """Get the current index in the undo stack.

        Returns:
            Current command index.
        """
        return self.undo_stack.index()

    def count(self) -> int:
        """Get the total number of commands in the stack.

        Returns:
            Number of commands.
        """
        return self.undo_stack.count()
