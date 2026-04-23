"""Undo/Redo management for SimplyLabel."""

from __future__ import annotations

from PySide6.QtGui import QAction, QUndoCommand, QUndoStack
from PySide6.QtWidgets import QMainWindow


class UndoManager:
    """Manages undo/redo operations for the application.
    
    This manager wraps QUndoStack and provides a centralized way to
    push commands and manage undo/redo state.
    """

    def __init__(self, main_window: QMainWindow | None = None, undo_limit: int = 100):
        """Initialize the undo manager.
        
        Args:
            main_window: Optional reference to the main window.
            undo_limit: Maximum number of commands to keep in the stack.
        """
        self.main_window = main_window
        self.undo_stack = QUndoStack()
        self.undo_stack.setUndoLimit(undo_limit)
        
        # Connect signals if main window is provided
        if main_window:
            self._setup_main_window()

    def _setup_main_window(self) -> None:
        """Set up undo/redo actions in the main window.

        Wires up existing UI actions to the undo stack.
        """
        if not self.main_window:
            return

        # Wire up existing toolbar UI actions (keep text simple)
        undo_action = self.main_window.findChild(QAction, "actionUndo")
        if undo_action is None:
            # Create new action if not found in UI
            undo_action = QAction("Undo", self.main_window)
            undo_action.setObjectName("actionUndo")
        
        redo_action = self.main_window.findChild(QAction, "actionRedo")
        if redo_action is None:
            # Create new action if not found in UI
            redo_action = QAction("Redo", self.main_window)
            redo_action.setObjectName("actionRedo")
        
        # Connect toolbar actions to undo stack (no text updates for toolbar)
        if undo_action:
            undo_action.triggered.connect(self.undo_stack.undo)
        
        if redo_action:
            redo_action.triggered.connect(self.undo_stack.redo)

        def _safe_set_enabled(action: QAction | None, enabled: bool) -> None:
            if action is None:
                return
            try:
                action.setEnabled(enabled)
            except RuntimeError:
                # Action C++ object may already be destroyed during shutdown.
                return
        
        # Update enabled states based on undo stack
        self.undo_stack.canUndoChanged.connect(
            lambda can, action=undo_action: _safe_set_enabled(action, can)
        )
        self.undo_stack.canRedoChanged.connect(
            lambda can, action=redo_action: _safe_set_enabled(action, can)
        )

    def push_command(self, command: QUndoCommand) -> None:
        """Push a command onto the undo stack.
        
        The command's redo() method is called immediately.
        
        Args:
            command: The command to execute and push.
        """
        self.undo_stack.push(command)

    def undo(self) -> None:
        """Undo the last command."""
        self.undo_stack.undo()

    def redo(self) -> None:
        """Redo the last undone command."""
        self.undo_stack.redo()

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
