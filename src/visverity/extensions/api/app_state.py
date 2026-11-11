"""Concrete app-state facade exposed to extensions as ``ExtensionContext.state``.

Wraps :class:`AppState` so extensions get scoped project, selection, and dataset
access without touching the underlying state objects.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from visverity.dataset.domain import DatasetAnnotationsSnapshot, DatasetMediaItem, DatasetQuery
from visverity.dataset.workspace_dataset_protocols import (
    WorkspaceDatasetProvider,
    WorkspaceDatasetWriteResult,
    WorkspaceDatasetWriter,
)
from visverity.extensions.extension_protocols import ExtensionAppStateAPI
from visverity.state.app_state import AppState

if TYPE_CHECKING:
    from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView


@dataclass(slots=True)
class AppStateExtensionFacade(ExtensionAppStateAPI):
    """Minimal app-state facade used by extension startup scaffolding.

    Attributes:
        _app_state: Application state wrapped by this facade.
    """

    _app_state: AppState

    # Project related
    def get_project_root(self) -> Path | None:
        """Returns the root path of the current project.

        Returns:
            The project root, or ``None`` if no project is open.
        """
        project = self._app_state.project.current_project
        return project.path if project else None

    def get_annotations_dir(self) -> Path | None:
        """Returns the annotations directory of the current project.

        Returns:
            The ``annotations`` directory, or ``None`` if no project is open or
            the directory does not exist.
        """
        project = self._app_state.project.current_project
        annotations = project.path / "annotations" if project else None
        return annotations if annotations and annotations.exists() else None

    def get_current_image_path(self) -> Path | None:
        """Returns the path of the currently selected image.

        Returns:
            The selected image path, or ``None`` if no image is selected.
        """
        return self._app_state.selection.selected_image_path

    def subscribe_to_selectedImagePathChanged(self, callback: Callable[[Path], None]) -> None:
        """Subscribes to changes of the selected image.

        Args:
            callback: Called with the new image path whenever the selection changes.
        """
        self._app_state.selection.selectedImagePathChanged.connect(callback)

    def override_workspace_dataset_view(
        self,
        *,
        provider: WorkspaceDatasetProvider | None = None,
        writer: WorkspaceDatasetWriter | None = None,
        active_query: DatasetQuery | None = None,
    ) -> AbstractContextManager[WorkspaceDatasetView]:
        """Temporarily overrides workspace dataset state.

        Use as a context manager. Previous provider, writer, query, selection, and
        snapshot are restored on exit, even if an error is raised.

        Args:
            provider: Replacement data provider, or ``None`` to keep the current one.
            writer: Replacement data writer, or ``None`` to keep the current one.
            active_query: Replacement active query, or ``None`` to keep the current one.

        Returns:
            A context manager yielding the overridden dataset view.
        """
        return self._app_state.workspace_dataset_view.override(
            provider=provider,
            writer=writer,
            active_query=active_query,
        )

    def get_current_annotations_snapshot(self) -> DatasetAnnotationsSnapshot | None:
        """Returns the annotations snapshot for the currently selected media.

        Returns:
            The current snapshot, or ``None`` if no media is selected.
        """
        return self._app_state.workspace_dataset_view.annotations_snapshot

    def get_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        """Loads the annotations snapshot for a media item.

        The current selection is not changed.

        Args:
            media_id: Identifier of the media item.

        Returns:
            The annotations snapshot for ``media_id``.

        Raises:
            RuntimeError: If project data is unavailable during a repository operation.
        """
        return self._app_state.workspace_dataset_view.get_annotations_snapshot(media_id=media_id)

    def count_media(self) -> int:
        """Counts media items in the active query slice.

        Returns:
            The number of matching media items, or ``0`` if data is unavailable.
        """
        return self._app_state.workspace_dataset_view.count_media()

    def get_media_page(self, *, limit: int, offset: int = 0) -> list[DatasetMediaItem]:
        """Returns a deterministic page of media for the active query slice.

        Args:
            limit: Maximum number of items to return (clamped to at least 1).
            offset: Number of items to skip (clamped to at least 0).

        Returns:
            The media items for the requested page, or an empty list if data is
            unavailable.
        """
        return self._app_state.workspace_dataset_view.get_media_page(limit=limit, offset=offset)

    def replace_annotations(
        self,
        *,
        annotations: list[dict[str, Any]],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        """Replaces all annotations for a media item.

        Args:
            annotations: New annotation records.
            reason: Human-readable reason recorded with the change.
            media_id: Target media item. Defaults to the currently selected media.

        Returns:
            A result with ``ok=False`` and an error message if no media is
            available or the write fails.
        """
        return self._app_state.workspace_dataset_view.replace_annotations(
            annotations=annotations,
            reason=reason,
            media_id=media_id,
        )

    def update_annotation(
        self,
        *,
        annotation_key: str,
        patch: dict[str, Any],
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        """Applies a partial update to a single annotation.

        Args:
            annotation_key: Key identifying the annotation to update.
            patch: Fields to change on the annotation.
            media_id: Target media item. Defaults to the currently selected media.

        Returns:
            A result with ``ok=False`` and an error message if no media is
            available or the write fails.
        """
        return self._app_state.workspace_dataset_view.update_annotation(
            annotation_key=annotation_key,
            patch=patch,
            media_id=media_id,
        )

    def delete_annotations(
        self,
        *,
        annotation_keys: list[str],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        """Deletes one or more annotations from a media item.

        Args:
            annotation_keys: Keys of the annotations to delete.
            reason: Human-readable reason recorded with the change.
            media_id: Target media item. Defaults to the currently selected media.

        Returns:
            A result with ``ok=False`` and an error message if no media is
            available, no keys are given, or the write fails.
        """
        return self._app_state.workspace_dataset_view.delete_annotations(
            annotation_keys=annotation_keys,
            reason=reason,
            media_id=media_id,
        )

    

__all__ = ["AppStateExtensionFacade", "ExtensionAppStateAPI"]
