"""Undo/Redo management for Visverity."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QUndoCommand, QUndoStack

from visverity.services.undo.undo_commands import (
    AnnotationCommand,
    ClassCommand,
    ClassCommandError,
)
from visverity.services.undo.tag_commands import TagCommand, TagCommandError


class AnnotationImageMismatchError(ValueError):
    """An annotation command targets a different or unavailable image."""


class UndoManager:
    """Manages undo/redo operations for the application.

    This manager wraps QUndoStack and provides a centralized way to
    push commands and manage undo/redo state.
    """

    def __init__(self, undo_limit: int = 100):
        """Initialize the undo manager.

        Args:
            undo_limit: Maximum number of commands to keep in the stack.
        """
        self.undo_stack = QUndoStack()
        self.undo_stack.setUndoLimit(undo_limit)

    def push_command(self, command: QUndoCommand) -> None:
        """Push a command onto the undo stack.

        The command's redo() method is called immediately.

        Args:
            command: The command to execute and push.
        """
        self.undo_stack.push(command)
        self._check_persistence_command(command)

    def undo(
        self,
        *,
        selected_media_id: int | None = None,
        selected_image_path: Path | None = None,
    ) -> None:
        """Undo the last command.

        Args:
            selected_media_id: ID of the currently selected image, if any.
            selected_image_path: Path of the currently selected image, if any.

        Raises:
            AnnotationImageMismatchError: The command targets a different image.
        """
        command = self.undo_stack.command(self.undo_stack.index() - 1)
        self._check_annotation_image(command, selected_media_id, selected_image_path)
        self.undo_stack.undo()
        self._check_persistence_command(command)

    def redo(
        self,
        *,
        selected_media_id: int | None = None,
        selected_image_path: Path | None = None,
    ) -> None:
        """Redo the last undone command.

        Args:
            selected_media_id: ID of the currently selected image, if any.
            selected_image_path: Path of the currently selected image, if any.

        Raises:
            AnnotationImageMismatchError: The command targets a different image.
        """
        command = self.undo_stack.command(self.undo_stack.index())
        self._check_annotation_image(command, selected_media_id, selected_image_path)
        self.undo_stack.redo()
        self._check_persistence_command(command)

    def _check_annotation_image(
        self,
        command: QUndoCommand | None,
        selected_media_id: int | None,
        selected_image_path: Path | None,
    ) -> None:
        if not isinstance(command, AnnotationCommand):
            return
        if command.media_id is None or command.image_path is None:
            raise AnnotationImageMismatchError(
                "The original image for this annotation change is unavailable."
            )
        if (
            command.media_id != selected_media_id
            or command.image_path != selected_image_path
        ):
            raise AnnotationImageMismatchError(
                f"Select image '{command.image_path}' before undoing or redoing this annotation change."
            )

    def _check_persistence_command(self, command: QUndoCommand | None) -> None:
        if isinstance(command, TagCommand) and command.error is not None:
            error = command.error
            self.undo_stack.clear()
            raise TagCommandError(str(error)) from error
        if isinstance(command, ClassCommand) and command.error is not None:
            error = command.error
            self.undo_stack.clear()
            raise ClassCommandError(str(error)) from error

    def can_undo(self) -> bool:
        """Check if undo is available.

        Returns:
            True if there are commands to undo.
        """
        return self.undo_stack.canUndo()

    def can_redo(self) -> bool:
        """Check if redo is available.

        Returns:
            True if there are commands to redo.
        """
        return self.undo_stack.canRedo()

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
        self.undo_stack.clear()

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
