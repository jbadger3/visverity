"""Undo/Redo command classes for SimplyLabel."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any, Callable

from PySide6.QtGui import QUndoCommand

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow
    from simplylabel.state import AppState


class SimplyLabelCommand(QUndoCommand):
    """Base class for all SimplyLabel undo/redo commands.
    
    Subclasses should implement redo() and undo() methods.
    """

    def __init__(self, description: str = "Command", parent: QUndoCommand | None = None):
        """Initialize the command.
        
        Args:
            description: Human-readable description of the command.
            parent: Parent command (for command compression).
        """
        super().__init__(description, parent)

    def redo(self) -> None:
        """Execute or re-execute the command."""
        raise NotImplementedError("Subclasses must implement redo()")

    def undo(self) -> None:
        """Undo the command."""
        raise NotImplementedError("Subclasses must implement undo()")


class PropertyChangeCommand(SimplyLabelCommand):
    """Generic command for changing an object property.
    
    This scaffolding command can be used for simple property changes.
    Subclass it for more complex operations.
    """

    def __init__(
        self,
        obj: Any,
        property_name: str,
        new_value: Any,
        old_value: Any,
        description: str | None = None,
    ):
        """Initialize a property change command.
        
        Args:
            obj: The object whose property will change.
            property_name: Name of the property to change.
            new_value: The new value for the property.
            old_value: The old value for the property (for undo).
            description: Optional description (defaults to "Change {property_name}").
        """
        if description is None:
            description = f"Change {property_name}"
        super().__init__(description)
        
        self.obj = obj
        self.property_name = property_name
        self.new_value = new_value
        self.old_value = old_value

    def redo(self) -> None:
        """Apply the new value."""
        setattr(self.obj, self.property_name, self.new_value)

    def undo(self) -> None:
        """Restore the old value."""
        setattr(self.obj, self.property_name, self.old_value)


class MacroCommand(SimplyLabelCommand):
    """Scaffolding for grouping multiple commands into a single undo action.
    
    This allows you to execute multiple commands as a single undoable step.
    """

    def __init__(self, description: str, commands: list[SimplyLabelCommand] | None = None):
        """Initialize a macro command.
        
        Args:
            description: Description for the entire group of commands.
            commands: Optional list of commands to execute.
        """
        super().__init__(description)
        self.commands = commands or []

    def add_command(self, command: SimplyLabelCommand) -> None:
        """Add a command to this macro.
        
        Args:
            command: The command to add.
        """
        self.commands.append(command)

    def redo(self) -> None:
        """Execute all commands in order."""
        for command in self.commands:
            command.redo()

    def undo(self) -> None:
        """Undo all commands in reverse order."""
        for command in reversed(self.commands):
            command.undo()


# Scaffolding for domain-specific commands
# Uncomment and modify these as you identify specific undoable operations


class AnnotationCommand(SimplyLabelCommand):
    """Base class for annotation-related undo commands."""

    def __init__(self, description: str = "Modify Annotation"):
        """Initialize annotation command.
        
        Args:
            description: Human-readable description.
        """
        super().__init__(description)

    def redo(self) -> None:
        """Execute the annotation change."""
        raise NotImplementedError("Subclasses must implement redo()")

    def undo(self) -> None:
        """Undo the annotation change."""
        raise NotImplementedError("Subclasses must implement undo()")


class UpdateAnnotationBBoxCommand(AnnotationCommand):
    """Command for moving/resizing a single annotation bbox."""

    MERGE_ID = 0x534C01

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        annotation_key: str,
        old_bbox: tuple[float, float, float, float],
        new_bbox: tuple[float, float, float, float],
        on_apply: Callable[
            [QMainWindow, AppState, str, tuple[float, float, float, float]],
            bool,
        ],
    ):
        super().__init__(f"Adjust Annotation '{annotation_key}'")
        self.window = window
        self.app_state = app_state
        self.annotation_key = annotation_key
        self.old_bbox = old_bbox
        self.new_bbox = new_bbox
        self.on_apply = on_apply

    def id(self) -> int:
        return self.MERGE_ID

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not isinstance(other, UpdateAnnotationBBoxCommand):
            return False
        if self.window is not other.window:
            return False
        if self.annotation_key != other.annotation_key:
            return False
        self.new_bbox = other.new_bbox
        return True

    def redo(self) -> None:
        self.on_apply(self.window, self.app_state, self.annotation_key, self.new_bbox)

    def undo(self) -> None:
        self.on_apply(self.window, self.app_state, self.annotation_key, self.old_bbox)


class UpdateAnnotationMaskCommand(AnnotationCommand):
    """Command for editing a single annotation segmentation mask."""

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        annotation_key: str,
        old_segmentation: dict[str, Any],
        new_segmentation: dict[str, Any],
        on_apply: Callable[[QMainWindow, AppState, str, dict[str, Any]], bool],
    ):
        super().__init__(f"Edit Mask '{annotation_key}'")
        self.window = window
        self.app_state = app_state
        self.annotation_key = annotation_key
        self.old_segmentation = dict(old_segmentation)
        self.new_segmentation = dict(new_segmentation)
        self.on_apply = on_apply

    def redo(self) -> None:
        self.on_apply(self.window, self.app_state, self.annotation_key, self.new_segmentation)

    def undo(self) -> None:
        self.on_apply(self.window, self.app_state, self.annotation_key, self.old_segmentation)


class UpdateAnnotationPolygonCommand(AnnotationCommand):
    """Command for editing a single annotation polygon segmentation."""

    MERGE_ID = 0x534C02

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        annotation_key: str,
        old_polygons: list[list[tuple[float, float]]],
        new_polygons: list[list[tuple[float, float]]],
        on_apply: Callable[[QMainWindow, AppState, str, list[list[tuple[float, float]]]], bool],
    ):
        super().__init__(f"Edit Polygon '{annotation_key}'")
        self.window = window
        self.app_state = app_state
        self.annotation_key = annotation_key
        self.old_polygons = copy.deepcopy(old_polygons)
        self.new_polygons = copy.deepcopy(new_polygons)
        self.on_apply = on_apply

    def id(self) -> int:
        return self.MERGE_ID

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not isinstance(other, UpdateAnnotationPolygonCommand):
            return False
        if self.window is not other.window:
            return False
        if self.annotation_key != other.annotation_key:
            return False
        self.new_polygons = copy.deepcopy(other.new_polygons)
        return True

    def redo(self) -> None:
        self.on_apply(
            self.window,
            self.app_state,
            self.annotation_key,
            copy.deepcopy(self.new_polygons),
        )

    def undo(self) -> None:
        self.on_apply(
            self.window,
            self.app_state,
            self.annotation_key,
            copy.deepcopy(self.old_polygons),
        )


class CategoryCommand(SimplyLabelCommand):
    """Base class for category-related undo commands."""

    def __init__(self, description: str = "Modify Category"):
        """Initialize category command.
        
        Args:
            description: Human-readable description.
        """
        super().__init__(description)

    def redo(self) -> None:
        """Execute the category change."""
        raise NotImplementedError("Subclasses must implement redo()")

    def undo(self) -> None:
        """Undo the category change."""
        raise NotImplementedError("Subclasses must implement undo()")


class AddCategoryCommand(CategoryCommand):
    """Command for adding a new category."""

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        category: dict[str, Any],
        on_apply: Callable[[QMainWindow, AppState, list[dict[str, Any]]], None],
    ):
        """Initialize add category command.
        
        Args:
            window: The main window.
            app_state: The application state.
            category: The category dict to add.
            on_apply: Callback to apply category changes (typically _set_categories_in_state).
        """
        super().__init__(f"Add Category '{category.get('name', 'New Category')}'")
        self.window = window
        self.app_state = app_state
        self.category = category
        self.on_apply = on_apply
        # Store the state before this command
        self.old_categories = [dict(c) for c in (app_state.categories or [])]

    def redo(self) -> None:
        """Add the category."""
        new_categories = [dict(c) for c in self.old_categories]
        new_categories.append(dict(self.category))
        self.on_apply(self.window, self.app_state, new_categories)

    def undo(self) -> None:
        """Remove the category."""
        self.on_apply(self.window, self.app_state, self.old_categories)


class RemoveCategoryCommand(CategoryCommand):
    """Command for removing a category."""

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        category_id: int,
        on_apply: Callable[[QMainWindow, AppState, list[dict[str, Any]]], None],
    ):
        """Initialize remove category command.
        
        Args:
            window: The main window.
            app_state: The application state.
            category_id: The ID of the category to remove.
            on_apply: Callback to apply category changes (typically _set_categories_in_state).
        """
        # Find category name for better description
        category_name = "Unknown"
        for cat in (app_state.categories or []):
            if isinstance(cat, dict) and cat.get("id") == category_id:
                category_name = cat.get("name", "Unknown")
                break
        
        super().__init__(f"Remove Category '{category_name}'")
        self.window = window
        self.app_state = app_state
        self.category_id = category_id
        self.on_apply = on_apply
        # Store the state before this command
        self.old_categories = [dict(c) for c in (app_state.categories or [])]

    def redo(self) -> None:
        """Remove the category."""
        new_categories = [
            dict(c) for c in self.old_categories
            if c.get("id") != self.category_id
        ]
        self.on_apply(self.window, self.app_state, new_categories)

    def undo(self) -> None:
        """Restore the category."""
        self.on_apply(self.window, self.app_state, self.old_categories)


class ReplaceImageAnnotationsCommand(AnnotationCommand):
    """Command for replacing selected image annotations and selected row key."""

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        old_annotations: list[dict[str, Any]],
        new_annotations: list[dict[str, Any]],
        old_selected_key: str | None,
        new_selected_key: str | None,
        on_apply: Callable[
            [QMainWindow, AppState, list[dict[str, Any]], str | None],
            bool,
        ],
        description: str = "Update Annotations",
    ):
        super().__init__(description)
        self.window = window
        self.app_state = app_state
        self.old_annotations = copy.deepcopy(old_annotations)
        self.new_annotations = copy.deepcopy(new_annotations)
        self.old_selected_key = old_selected_key
        self.new_selected_key = new_selected_key
        self.on_apply = on_apply

    def redo(self) -> None:
        self.on_apply(
            self.window,
            self.app_state,
            copy.deepcopy(self.new_annotations),
            self.new_selected_key,
        )

    def undo(self) -> None:
        self.on_apply(
            self.window,
            self.app_state,
            copy.deepcopy(self.old_annotations),
            self.old_selected_key,
        )


class DeleteImageAnnotationsCommand(AnnotationCommand):
    """Command for deleting specific annotation rows by index and restoring them on undo."""

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        removed_entries: list[tuple[int, dict[str, Any]]],
        old_selected_key: str | None,
        new_selected_key: str | None,
        on_apply: Callable[
            [QMainWindow, AppState, list[tuple[int, dict[str, Any]]], str | None, bool],
            bool,
        ],
        description: str = "Delete Annotation",
    ):
        super().__init__(description)
        self.window = window
        self.app_state = app_state
        self.removed_entries = [
            (int(index), copy.deepcopy(annotation))
            for index, annotation in sorted(removed_entries, key=lambda item: item[0])
        ]
        self.old_selected_key = old_selected_key
        self.new_selected_key = new_selected_key
        self.on_apply = on_apply

    def redo(self) -> None:
        self.on_apply(
            self.window,
            self.app_state,
            copy.deepcopy(self.removed_entries),
            self.new_selected_key,
            False,
        )

    def undo(self) -> None:
        self.on_apply(
            self.window,
            self.app_state,
            copy.deepcopy(self.removed_entries),
            self.old_selected_key,
            True,
        )
