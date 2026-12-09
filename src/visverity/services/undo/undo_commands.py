"""Undo/Redo command classes for Visverity."""

from __future__ import annotations

import copy
import hashlib
import os
from pathlib import Path
import tempfile
from typing import TYPE_CHECKING, Any, Callable, Literal

from PySide6.QtGui import QUndoCommand

from visverity.projects.index_archive import sync_directory

if TYPE_CHECKING:
    from visverity.annotation.types import Annotation, RLEMask
    from visverity.state.app_state import AppState
    from visverity.projects.project import Project
    from visverity.projects.project_index import MediaRecord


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

    def __init__(self, description: str = "Modify Annotation"):
        """Initialize annotation command.

        Args:
            description: Human-readable description.
        """
        super().__init__(description)
        self._skip_stack_transition = False

    def redo(self) -> None:
        """Execute the annotation change."""
        if self._skip_stack_transition:
            self._skip_stack_transition = False
        else:
            self._redo()

    def undo(self) -> None:
        """Undo the annotation change."""
        if self._skip_stack_transition:
            self._skip_stack_transition = False
        else:
            self._undo()

    def skip_next_stack_transition(self) -> None:
        """Skip the Qt callback for a transition already applied."""
        self._skip_stack_transition = True

    def _redo(self) -> None:
        raise NotImplementedError

    def _undo(self) -> None:
        raise NotImplementedError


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

    def _redo(self) -> None:
        self.on_apply(self.annotation_key, self.new_bbox)

    def _undo(self) -> None:
        self.on_apply(self.annotation_key, self.old_bbox)


class UpdateAnnotationMaskCommand(AnnotationCommand):
    """Command for editing a single annotation segmentation mask."""

    def __init__(
        self,
        annotation_key: str,
        old_segmentation: RLEMask,
        new_segmentation: RLEMask,
        on_apply: Callable[[str, RLEMask], bool],
    ):
        super().__init__(f"Edit Mask '{annotation_key}'")
        self.annotation_key = annotation_key
        self.old_segmentation = old_segmentation
        self.new_segmentation = new_segmentation
        self.on_apply = on_apply

    def _redo(self) -> None:
        self.on_apply(self.annotation_key, self.new_segmentation)

    def _undo(self) -> None:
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

    def _redo(self) -> None:
        self.on_apply(
            self.annotation_key,
            copy.deepcopy(self.new_polygons),
        )

    def _undo(self) -> None:
        self.on_apply(
            self.annotation_key,
            copy.deepcopy(self.old_polygons),
        )


class ClassCommand(VisverityCommand):
    """Base class for class-related undo commands."""

    def __init__(self, description: str = "Modify Class"):
        """Initialize class command.

        Args:
            description: Human-readable description.
        """
        super().__init__(description)
        self.blocked_by_import = False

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
        self.on_apply(new_classes)

    def undo(self) -> None:
        """Remove the class."""
        self.on_apply(self.old_classes)


class RemoveClassCommand(ClassCommand):
    """Command for removing a class."""

    def __init__(
        self,
        app_state: AppState,
        class_id: int,
        on_apply: Callable[[list[dict[str, Any]]], None],
    ):
        """Initialize remove class command.

        Args:
            app_state: The application state.
            class_id: The ID of the class to remove.
            on_apply: Callback to apply class changes (typically _set_classes_in_state).
        """
        # Find class name for better description
        class_name = "Unknown"
        for cls_def in app_state.project.classes or []:
            if isinstance(cls_def, dict) and cls_def.get("id") == class_id:
                class_name = cls_def.get("name", "Unknown")
                break

        super().__init__(f"Remove Class '{class_name}'")
        self.class_id = class_id
        self.on_apply = on_apply
        # Store the state before this command
        self.old_classes = [dict(c) for c in (app_state.project.classes or [])]

    def redo(self) -> None:
        """Remove the class."""
        new_classes = [
            dict(c) for c in self.old_classes if c.get("id") != self.class_id
        ]
        self.on_apply(new_classes)

    def undo(self) -> None:
        """Restore the class."""
        self.on_apply(self.old_classes)


class ReplaceImageAnnotationsCommand(AnnotationCommand):
    """Command for replacing selected image annotations and selected row key."""

    def __init__(
        self,
        old_annotations: list[Annotation],
        new_annotations: list[Annotation],
        old_selected_keys: list[str],
        new_selected_keys: list[str],
        on_apply: Callable[
            [list[Annotation], list[str]],
            bool,
        ],
        description: str = "Update Annotations",
    ):
        super().__init__(description)
        self.old_annotations = copy.deepcopy(old_annotations)
        self.new_annotations = copy.deepcopy(new_annotations)
        self.old_selected_keys = list(old_selected_keys)
        self.new_selected_keys = list(new_selected_keys)
        self.on_apply = on_apply

    def _redo(self) -> None:
        self.on_apply(
            copy.deepcopy(self.new_annotations),
            list(self.new_selected_keys),
        )

    def _undo(self) -> None:
        self.on_apply(
            copy.deepcopy(self.old_annotations),
            list(self.old_selected_keys),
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
    ):
        super().__init__(description)
        self.removed_entries = [
            (int(index), copy.deepcopy(annotation))
            for index, annotation in sorted(removed_entries, key=lambda item: item[0])
        ]
        self.old_selected_keys = list(old_selected_keys)
        self.new_selected_keys = list(new_selected_keys)
        self.on_apply = on_apply

    def _redo(self) -> None:
        self.on_apply(
            copy.deepcopy(self.removed_entries),
            list(self.new_selected_keys),
            False,
        )

    def _undo(self) -> None:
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
        image_path: Path | str,
        on_after_apply: Callable[[Literal["redo", "undo"]], None] | None = None,
    ) -> None:
        target_path = Path(image_path)
        super().__init__(f"Delete Image '{target_path.name}'")
        self._project = project
        self._on_after_apply = on_after_apply
        self._image_path = self._normalize_path(target_path)

        self._media_snapshot: MediaRecord | None = None
        self._annotation_state_snapshot: MediaRecord | None = None
        self._annotations_snapshot: list[Annotation] = []
        self._annotation_payload_snapshot: bytes | None = None
        self._had_annotation_file = False
        self._skip_next_redo = False
        self._skip_next_undo = False
        self._undo_load_failed = False
        self._initial_delete_attempted = False
        with self._project.annotation_mutation():
            self._capture_snapshot()

    @staticmethod
    def _normalize_path(path: Path) -> Path:
        try:
            return path.resolve()
        except OSError:
            return path

    def _capture_snapshot(self) -> None:
        load = self._project.load_annotations_for_image(
            self._image_path, for_mutation=True
        )
        if not load.ok:
            raise ValueError(load.error)
        self._annotations_snapshot = copy.deepcopy(load.annotations)
        self._had_annotation_file = load.annotation_path.is_file()
        if self._had_annotation_file:
            self._annotation_payload_snapshot = load.annotation_path.read_bytes()
        project_root = self._project.path.resolve()
        index = self._project.get_index()
        try:
            try:
                rel_path = self._image_path.relative_to(project_root).as_posix()
                media = index.find_media_by_rel_path(rel_path)
            except ValueError:
                media = None
            self._media_snapshot = media
            if media is not None:
                self._annotation_state_snapshot = index.get_annotation_state(media.id)
        finally:
            index.close()

    def _after_apply(self, phase: Literal["redo", "undo"]) -> None:
        if self._on_after_apply is not None:
            self._on_after_apply(phase)

    def _restore_annotation_payload(self, annotation_path: Path) -> None:
        payload = self._annotation_payload_snapshot
        if payload is None:
            return
        temporary_path: Path | None = None
        try:
            missing_directories: list[Path] = []
            directory = annotation_path.parent
            while not directory.exists():
                missing_directories.append(directory)
                directory = directory.parent
            annotation_path.parent.mkdir(parents=True, exist_ok=True)
            for directory in reversed(missing_directories):
                sync_directory(directory.parent)
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=annotation_path.parent,
                prefix=f"{annotation_path.name}.tmp-",
                delete=False,
            ) as handle:
                temporary_path = Path(handle.name)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            temporary_path.replace(annotation_path)
            sync_directory(annotation_path.parent)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def prepare_for_push(self) -> None:
        """Perform the initial deletion before the undo stack changes."""
        self.redo()
        self._skip_next_redo = True

    def redo(self) -> None:
        if self._skip_next_redo:
            self._skip_next_redo = False
            return
        with self._project.annotation_mutation():
            if not self._initial_delete_attempted:
                self._capture_snapshot()
                self._initial_delete_attempted = True
            self._project.delete_image(self._image_path)
        self._after_apply("redo")

    def prepare_for_undo(self) -> None:
        """Perform the undo before the undo stack changes."""
        self.undo()
        self._skip_next_undo = True

    @property
    def undo_load_failed(self) -> bool:
        """Whether the last undo failed to load this image's annotations."""
        return self._undo_load_failed

    def reload_failed_annotations(self, project: Project | None) -> bool:
        """Explicitly reload this command's failed image in its original project."""
        if not self._undo_load_failed or project is not self._project:
            return False
        result = self._project.load_annotations_for_image(self._image_path)
        if not result.ok:
            raise ValueError(result.error)
        self._undo_load_failed = False
        return True

    def undo(self) -> None:
        if self._skip_next_undo:
            self._skip_next_undo = False
            return
        with self._project.annotation_mutation():
            current = self._project.load_annotations_for_image(
                self._image_path, for_mutation=True
            )
            if not current.ok:
                self._undo_load_failed = True
                raise ValueError(current.error)
            self._undo_load_failed = False
            media = self._media_snapshot
            if media is not None:
                index = self._project.get_index()
                try:
                    restored_annotations = (
                        self._annotations_snapshot
                        if self._had_annotation_file
                        else current.annotations
                    )
                    class_ids = {record.id for record in index.list_classes()}
                    missing_classes = {
                        class_id
                        for annotation in restored_annotations
                        if (class_id := getattr(annotation, "class_id", None))
                        is not None
                        and class_id not in class_ids
                    }
                    if missing_classes:
                        raise ValueError(
                            f"Cannot restore {current.annotation_path}: annotations "
                            f"reference missing classes {sorted(missing_classes)}"
                        )
                    if self._had_annotation_file:
                        payload = self._annotation_payload_snapshot
                        if payload is None:
                            raise ValueError("Missing annotation snapshot")
                        current_media = index.get_media(media.id, include_deleted=True)
                        restore_sha256 = (
                            hashlib.sha256(payload).hexdigest()
                            if current_media is not None and current_media.is_deleted
                            else None
                        )
                        index.mark_annotation_pending(
                            media.id, restore_sha256=restore_sha256
                        )
                        self._restore_annotation_payload(current.annotation_path)
                    with index.transaction():
                        restored_media_id = index.restore_media(media)
                        index.reconcile_annotation_counts(
                            restored_media_id, restored_annotations
                        )
                        annotation_state = self._annotation_state_snapshot
                        if annotation_state is not None:
                            index.set_annotation_state(
                                restored_media_id,
                                status=annotation_state.annotation_status,
                                has_annotations=bool(restored_annotations),
                                object_count=len(restored_annotations),
                                run_id=annotation_state.current_run_id,
                                annotator_id=annotation_state.annotator_id,
                            )
                finally:
                    index.close()
            elif self._had_annotation_file:
                result = self._project.save_annotations(
                    current.annotation_path, copy.deepcopy(self._annotations_snapshot)
                )
                if not result.ok:
                    raise ValueError(result.error)
                self._restore_annotation_payload(result.annotation_path)

        self._after_apply("undo")
