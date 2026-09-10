"""Undo/Redo command classes for Visverity."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Literal

from PySide6.QtGui import QUndoCommand

if TYPE_CHECKING:
    from visverity.state.app_state import AppState
    from visverity.projects.project import Project
    from visverity.projects.project_index import AnnotationStateRecord, MediaRecord


class VisverityCommand(QUndoCommand):
    """Base class for all Visverity undo/redo commands.
    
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


class PropertyChangeCommand(VisverityCommand):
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


class MacroCommand(VisverityCommand):
    """Scaffolding for grouping multiple commands into a single undo action.
    
    This allows you to execute multiple commands as a single undoable step.
    """

    def __init__(self, description: str, commands: list[VisverityCommand] | None = None):
        """Initialize a macro command.
        
        Args:
            description: Description for the entire group of commands.
            commands: Optional list of commands to execute.
        """
        super().__init__(description)
        self.commands = commands or []

    def add_command(self, command: VisverityCommand) -> None:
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


class AnnotationCommand(VisverityCommand):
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
        annotation_key: str,
        old_bbox: tuple[float, float, float, float],
        new_bbox: tuple[float, float, float, float],
        on_apply: Callable[
            [str, tuple[float, float, float, float]],
            bool,
        ],
        merge_context: object | None = None,
    ):
        super().__init__(f"Adjust Annotation '{annotation_key}'")
        self.annotation_key = annotation_key
        self.old_bbox = old_bbox
        self.new_bbox = new_bbox
        self.on_apply = on_apply
        self.merge_context = merge_context

    def id(self) -> int:
        return self.MERGE_ID

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not isinstance(other, UpdateAnnotationBBoxCommand):
            return False
        if self.merge_context != other.merge_context:
            return False
        if self.annotation_key != other.annotation_key:
            return False
        self.new_bbox = other.new_bbox
        return True

    def redo(self) -> None:
        self.on_apply(self.annotation_key, self.new_bbox)

    def undo(self) -> None:
        self.on_apply(self.annotation_key, self.old_bbox)


class UpdateAnnotationMaskCommand(AnnotationCommand):
    """Command for editing a single annotation segmentation mask."""

    def __init__(
        self,
        annotation_key: str,
        old_segmentation: dict[str, Any],
        new_segmentation: dict[str, Any],
        on_apply: Callable[[str, dict[str, Any]], bool],
    ):
        super().__init__(f"Edit Mask '{annotation_key}'")
        self.annotation_key = annotation_key
        self.old_segmentation = dict(old_segmentation)
        self.new_segmentation = dict(new_segmentation)
        self.on_apply = on_apply

    def redo(self) -> None:
        self.on_apply(self.annotation_key, self.new_segmentation)

    def undo(self) -> None:
        self.on_apply(self.annotation_key, self.old_segmentation)


class UpdateAnnotationPolygonCommand(AnnotationCommand):
    """Command for editing a single annotation polygon segmentation."""

    MERGE_ID = 0x534C02

    def __init__(
        self,
        annotation_key: str,
        old_polygons: list[list[tuple[float, float]]],
        new_polygons: list[list[tuple[float, float]]],
        on_apply: Callable[[str, list[list[tuple[float, float]]]], bool],
        merge_context: object | None = None,
    ):
        super().__init__(f"Edit Polygon '{annotation_key}'")
        self.annotation_key = annotation_key
        self.old_polygons = copy.deepcopy(old_polygons)
        self.new_polygons = copy.deepcopy(new_polygons)
        self.on_apply = on_apply
        self.merge_context = merge_context

    def id(self) -> int:
        return self.MERGE_ID

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not isinstance(other, UpdateAnnotationPolygonCommand):
            return False
        if self.merge_context != other.merge_context:
            return False
        if self.annotation_key != other.annotation_key:
            return False
        self.new_polygons = copy.deepcopy(other.new_polygons)
        return True

    def redo(self) -> None:
        self.on_apply(
            self.annotation_key,
            copy.deepcopy(self.new_polygons),
        )

    def undo(self) -> None:
        self.on_apply(
            self.annotation_key,
            copy.deepcopy(self.old_polygons),
        )


class CategoryCommand(VisverityCommand):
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
        app_state: AppState,
        category: dict[str, Any],
        on_apply: Callable[[list[dict[str, Any]]], None],
    ):
        """Initialize add category command.
        
        Args:
            app_state: The application state.
            category: The category dict to add.
            on_apply: Callback to apply category changes (typically _set_categories_in_state).
        """
        super().__init__(f"Add Category '{category.get('name', 'New Category')}'")
        self.category = category
        self.on_apply = on_apply
        # Store the state before this command
        self.old_categories = [dict(c) for c in (app_state.project.categories or [])]

    def redo(self) -> None:
        """Add the category."""
        new_categories = [dict(c) for c in self.old_categories]
        new_categories.append(dict(self.category))
        self.on_apply(new_categories)

    def undo(self) -> None:
        """Remove the category."""
        self.on_apply(self.old_categories)


class RemoveCategoryCommand(CategoryCommand):
    """Command for removing a category."""

    def __init__(
        self,
        app_state: AppState,
        category_id: int,
        on_apply: Callable[[list[dict[str, Any]]], None],
    ):
        """Initialize remove category command.
        
        Args:
            app_state: The application state.
            category_id: The ID of the category to remove.
            on_apply: Callback to apply category changes (typically _set_categories_in_state).
        """
        # Find category name for better description
        category_name = "Unknown"
        for cat in (app_state.project.categories or []):
            if isinstance(cat, dict) and cat.get("id") == category_id:
                category_name = cat.get("name", "Unknown")
                break
        
        super().__init__(f"Remove Category '{category_name}'")
        self.category_id = category_id
        self.on_apply = on_apply
        # Store the state before this command
        self.old_categories = [dict(c) for c in (app_state.project.categories or [])]

    def redo(self) -> None:
        """Remove the category."""
        new_categories = [
            dict(c) for c in self.old_categories
            if c.get("id") != self.category_id
        ]
        self.on_apply(new_categories)

    def undo(self) -> None:
        """Restore the category."""
        self.on_apply(self.old_categories)


class ReplaceImageAnnotationsCommand(AnnotationCommand):
    """Command for replacing selected image annotations and selected row key."""

    def __init__(
        self,
        old_annotations: list[dict[str, Any]],
        new_annotations: list[dict[str, Any]],
        old_selected_key: str | None,
        new_selected_key: str | None,
        on_apply: Callable[
            [list[dict[str, Any]], str | None],
            bool,
        ],
        description: str = "Update Annotations",
    ):
        super().__init__(description)
        self.old_annotations = copy.deepcopy(old_annotations)
        self.new_annotations = copy.deepcopy(new_annotations)
        self.old_selected_key = old_selected_key
        self.new_selected_key = new_selected_key
        self.on_apply = on_apply

    def redo(self) -> None:
        self.on_apply(
            copy.deepcopy(self.new_annotations),
            self.new_selected_key,
        )

    def undo(self) -> None:
        self.on_apply(
            copy.deepcopy(self.old_annotations),
            self.old_selected_key,
        )


class DeleteImageAnnotationsCommand(AnnotationCommand):
    """Command for deleting specific annotation rows by index and restoring them on undo."""

    def __init__(
        self,
        removed_entries: list[tuple[int, dict[str, Any]]],
        old_selected_key: str | None,
        new_selected_key: str | None,
        on_apply: Callable[
            [list[tuple[int, dict[str, Any]]], str | None, bool],
            bool,
        ],
        description: str = "Delete Annotation",
    ):
        super().__init__(description)
        self.removed_entries = [
            (int(index), copy.deepcopy(annotation))
            for index, annotation in sorted(removed_entries, key=lambda item: item[0])
        ]
        self.old_selected_key = old_selected_key
        self.new_selected_key = new_selected_key
        self.on_apply = on_apply

    def redo(self) -> None:
        self.on_apply(
            copy.deepcopy(self.removed_entries),
            self.new_selected_key,
            False,
        )

    def undo(self) -> None:
        self.on_apply(
            copy.deepcopy(self.removed_entries),
            self.old_selected_key,
            True,
        )


class DeleteProjectImageCommand(VisverityCommand):
    """Undoable delete for project image media and associated annotation files."""

    def __init__(
        self,
        *,
        project: Project,
        image_path: Path | str,
        on_after_apply: Callable[[Literal["redo", "undo"]], None] | None = None,
    ) -> None:
        target_path = Path(image_path)
        super().__init__(f"Delete Image '{target_path.name}'")
        self._project = project
        self._on_after_apply = on_after_apply
        self._image_path = self._normalize_path(target_path)

        self._media_snapshot: MediaRecord | None = None
        self._annotation_state_snapshot: AnnotationStateRecord | None = None
        self._annotation_file_snapshots: dict[Path, str] = {}
        self._capture_snapshot()

    @staticmethod
    def _normalize_path(path: Path) -> Path:
        try:
            return path.resolve()
        except OSError:
            return path

    def _annotation_paths(self) -> tuple[Path, Path]:
        primary = self._project.annotations_dir / f"{self._image_path.name}.jsonl"
        legacy = self._project.annotation_path(self._image_path.name)
        return (primary, legacy)

    def _capture_snapshot(self) -> None:
        project_root = self._project.path.resolve()
        rel_path: str | None
        try:
            rel_path = self._image_path.relative_to(project_root).as_posix()
        except ValueError:
            rel_path = None

        index = self._project.get_index()
        try:
            media = index.find_media_by_rel_path(rel_path) if rel_path else None
            if media is None:
                media = index.find_media_by_source_path(str(self._image_path))
            self._media_snapshot = media
            if media is not None:
                self._annotation_state_snapshot = index.get_annotation_state(media.id)
        finally:
            index.close()

        for annotation_path in self._annotation_paths():
            if annotation_path.exists() and annotation_path.is_file():
                try:
                    self._annotation_file_snapshots[annotation_path] = annotation_path.read_text(
                        encoding="utf-8"
                    )
                except OSError:
                    continue

    def _after_apply(self, phase: Literal["redo", "undo"]) -> None:
        if self._on_after_apply is not None:
            self._on_after_apply(phase)

    def redo(self) -> None:
        self._project.delete_image(self._image_path)
        self._after_apply("redo")

    def undo(self) -> None:
        media = self._media_snapshot
        if media is not None:
            index = self._project.get_index()
            try:
                restored_media_id = index.restore_media(media)
                annotation_state = self._annotation_state_snapshot
                if annotation_state is not None:
                    index.set_annotation_state(
                        restored_media_id,
                        status=annotation_state.status,
                        has_annotations=annotation_state.has_annotations,
                        object_count=annotation_state.object_count,
                    )
            finally:
                index.close()

        for annotation_path, payload in self._annotation_file_snapshots.items():
            try:
                annotation_path.parent.mkdir(parents=True, exist_ok=True)
                annotation_path.write_text(payload, encoding="utf-8")
            except OSError:
                continue

        self._after_apply("undo")
