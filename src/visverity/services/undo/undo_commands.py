"""Undo/Redo command classes for Visverity."""

from __future__ import annotations

import copy
import logging
import sqlite3
from pathlib import Path
import os
from typing import TYPE_CHECKING, Any, Callable, Literal

from PySide6.QtGui import QUndoCommand

if TYPE_CHECKING:
    from visverity.annotation.types import Annotation, RLEMask
    from visverity.state.app_state import AppState
    from visverity.projects.project import Project
    from visverity.projects.project_index import MediaRecord

_logger = logging.getLogger(__name__)


class VisverityCommand(QUndoCommand):
    """Base class for all Visverity undo/redo commands.

    Subclasses should implement redo() and undo() methods.
    """

    def __init__(
        self, description: str = "Command", parent: QUndoCommand | None = None
    ):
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

    def __init__(
        self, description: str, commands: list[VisverityCommand] | None = None
    ):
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

    def __init__(
        self,
        description: str = "Modify Annotation",
        *,
        media_id: int | None,
        image_path: Path | None,
    ):
        """Initialize annotation command.

        Args:
            description: Human-readable description.
            media_id: ID of the image the command applies to.
            image_path: Image path used to identify it to the user.
        """
        super().__init__(description)
        self.media_id = media_id
        self.image_path = image_path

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
        *,
        media_id: int | None,
        image_path: Path | None,
    ):
        super().__init__(
            f"Adjust Annotation '{annotation_key}'",
            media_id=media_id,
            image_path=image_path,
        )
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
        if self.media_id is None or self.media_id != other.media_id:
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
        old_segmentation: RLEMask,
        new_segmentation: RLEMask,
        on_apply: Callable[[str, RLEMask], bool],
        *,
        media_id: int | None,
        image_path: Path | None,
    ):
        super().__init__(
            f"Edit Mask '{annotation_key}'",
            media_id=media_id,
            image_path=image_path,
        )
        self.annotation_key = annotation_key
        self.old_segmentation = old_segmentation
        self.new_segmentation = new_segmentation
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
        *,
        media_id: int | None,
        image_path: Path | None,
    ):
        super().__init__(
            f"Edit Polygon '{annotation_key}'",
            media_id=media_id,
            image_path=image_path,
        )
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
        if self.media_id is None or self.media_id != other.media_id:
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


class ClassCommandError(RuntimeError):
    """A class undo command failed to persist its change."""


class ClassCommand(VisverityCommand):
    """Base class for class-related undo commands."""

    def __init__(self, description: str = "Modify Class"):
        """Initialize class command.

        Args:
            description: Human-readable description.
        """
        super().__init__(description)
        self.error: Exception | None = None

    def _apply(self, on_apply: Callable[[], None]) -> None:
        self.error = None
        try:
            on_apply()
        except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
            # Report after Qt returns; exceptions escaping its virtual callback
            # can be diverted into an unrelated signal handler.
            self.error = exc
            _logger.exception("Could not save class command")

    def redo(self) -> None:
        """Execute the class change."""
        raise NotImplementedError("Subclasses must implement redo()")

    def undo(self) -> None:
        """Undo the class change."""
        raise NotImplementedError("Subclasses must implement undo()")


class AddClassCommand(ClassCommand):
    """Command for adding a new class."""

    def __init__(
        self,
        app_state: AppState,
        class_def: dict[str, Any],
        on_apply: Callable[[list[dict[str, Any]]], None],
    ):
        """Initialize add class command.

        Args:
            app_state: The application state.
            class_def: The class dict to add.
            on_apply: Callback to apply class changes (typically _set_classes_in_state).
        """
        super().__init__(f"Add Class '{class_def.get('name', 'New Class')}'")
        self.class_def = class_def
        self.on_apply = on_apply
        # Store the state before this command
        self.old_classes = [dict(c) for c in (app_state.project.classes or [])]

    def redo(self) -> None:
        """Add the class."""
        new_classes = [dict(c) for c in self.old_classes]
        new_classes.append(dict(self.class_def))
        self._apply(lambda: self.on_apply(new_classes))

    def undo(self) -> None:
        """Remove the class."""
        self._apply(lambda: self.on_apply(self.old_classes))


class SetClassArchivedCommand(ClassCommand):
    """Command for archiving or restoring a class."""

    def __init__(
        self,
        app_state: AppState,
        class_id: int,
        archived: bool,
        on_apply: Callable[[int, bool], None],
    ):
        """Initialize the archive command.

        Args:
            app_state: The application state.
            class_id: The ID of the class to update.
            archived: Whether to archive or restore the class.
            on_apply: Callback to update the selected class's archive state.
        """
        # Find class name for better description
        selected_class: dict[str, Any] | None = None
        for cls_def in app_state.project.classes or []:
            if isinstance(cls_def, dict) and cls_def.get("id") == class_id:
                selected_class = cls_def
                break
        if selected_class is None:
            raise ValueError(f"Class {class_id} does not exist")

        action = "Archive" if archived else "Restore"
        class_name = selected_class.get("name", "Unknown")
        super().__init__(f"{action} Class '{class_name}'")
        self.class_id = class_id
        self.archived = archived
        self.on_apply = on_apply
        self.old_archived = bool(selected_class.get("is_archived", False))

    def redo(self) -> None:
        """Apply the archive state."""
        self._apply(lambda: self.on_apply(self.class_id, self.archived))

    def undo(self) -> None:
        """Restore the previous archive state."""
        self._apply(lambda: self.on_apply(self.class_id, self.old_archived))


class ReplaceImageAnnotationsCommand(AnnotationCommand):
    """Command for replacing selected image annotations and selected row key."""

    def __init__(
        self,
        old_annotations: list[Annotation],
        new_annotations: list[Annotation],
        old_selected_keys: list[str],
        new_selected_keys: list[str],
        on_apply: Callable[
            [list[Annotation], list[str], tuple[Annotation, ...]],
            bool,
        ],
        description: str = "Update Annotations",
        *,
        media_id: int | None,
        image_path: Path | None,
    ):
        super().__init__(description, media_id=media_id, image_path=image_path)
        self.old_annotations = copy.deepcopy(old_annotations)
        self.new_annotations = copy.deepcopy(new_annotations)
        self.old_selected_keys = list(old_selected_keys)
        self.new_selected_keys = list(new_selected_keys)
        self.on_apply = on_apply
        self._applied_successfully = False

    def redo(self) -> None:
        restored = (
            self.new_annotations if self._applied_successfully else self.old_annotations
        )
        self._applied_successfully = self.on_apply(
            copy.deepcopy(self.new_annotations),
            list(self.new_selected_keys),
            tuple(copy.deepcopy(restored)),
        )

    def undo(self) -> None:
        self.on_apply(
            copy.deepcopy(self.old_annotations),
            list(self.old_selected_keys),
            tuple(copy.deepcopy(self.old_annotations)),
        )


class DeleteImageAnnotationsCommand(AnnotationCommand):
    """Command for deleting specific annotation rows by index and restoring them on undo."""

    def __init__(
        self,
        removed_entries: list[tuple[int, Annotation]],
        old_selected_keys: list[str],
        new_selected_keys: list[str],
        on_apply: Callable[
            [list[tuple[int, Annotation]], list[str], bool],
            bool,
        ],
        description: str = "Delete Annotation",
        *,
        media_id: int | None,
        image_path: Path | None,
    ):
        super().__init__(description, media_id=media_id, image_path=image_path)
        self.removed_entries = [
            (int(index), copy.deepcopy(annotation))
            for index, annotation in sorted(removed_entries, key=lambda item: item[0])
        ]
        self.old_selected_keys = list(old_selected_keys)
        self.new_selected_keys = list(new_selected_keys)
        self.on_apply = on_apply

    def redo(self) -> None:
        self.on_apply(
            copy.deepcopy(self.removed_entries),
            list(self.new_selected_keys),
            False,
        )

    def undo(self) -> None:
        self.on_apply(
            copy.deepcopy(self.removed_entries),
            list(self.old_selected_keys),
            True,
        )


class DeleteProjectImageCommand(VisverityCommand):
    """Undoable delete for project image media and associated annotation files."""

    def __init__(
        self,
        *,
        project: Project,
        image_path: Path | str | None,
        media_id: int | None = None,
        on_after_apply: Callable[[Literal["redo", "undo"]], None] | None = None,
    ) -> None:
        if image_path is None and media_id is None:
            raise ValueError("A media ID or image path is required.")
        target_path = Path(image_path) if image_path is not None else None
        super().__init__(
            f"Delete Image '{target_path.name if target_path is not None else media_id}'"
        )
        self._project = project
        self._on_after_apply = on_after_apply
        self._image_path = self._normalize_path(target_path) if target_path else None
        self._media_id = media_id

        self._media_snapshot: MediaRecord | None = None
        self._annotation_state_snapshot: MediaRecord | None = None
        self._annotation_file_snapshots: dict[Path, str] = {}
        self._capture_snapshot()

    @staticmethod
    def _normalize_path(path: Path) -> Path:
        return Path(os.path.abspath(path))

    def _capture_snapshot(self) -> None:
        index = self._project.get_index()
        try:
            if self._media_id is not None:
                media = index.get_media(self._media_id)
            else:
                assert self._image_path is not None
                media = self._project.find_media_by_path(self._image_path, index=index)
            if self._media_id is not None and media is None:
                raise ValueError(f"Unknown project media ID: {self._media_id}")
            self._media_snapshot = media
            if media is not None:
                self._annotation_state_snapshot = index.get_annotation_state(media.id)
        finally:
            index.close()

        if media is not None:
            annotation_path = self._project.annotation_path_for_media(media)
        else:
            assert self._image_path is not None
            annotation_path = self._project.annotation_path_for_image(self._image_path)
        if annotation_path.exists() and annotation_path.is_file():
            try:
                self._annotation_file_snapshots[annotation_path] = (
                    annotation_path.read_text(encoding="utf-8")
                )
            except OSError:
                pass

    def _after_apply(self, phase: Literal["redo", "undo"]) -> None:
        if self._on_after_apply is not None:
            self._on_after_apply(phase)

    def redo(self) -> None:
        self._project.delete_image(self._image_path, media_id=self._media_id)
        self._after_apply("redo")

    def undo(self) -> None:
        self._project.require_editable()
        media = self._media_snapshot
        if media is not None:
            index = self._project.get_index()
            try:
                restored_media_id = index.restore_media(media)
                annotation_state = self._annotation_state_snapshot
                if annotation_state is not None:
                    index.set_annotation_state(
                        restored_media_id,
                        status=annotation_state.annotation_status,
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
