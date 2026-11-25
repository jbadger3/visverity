from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from visverity.annotation.types import Annotation
from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetQuery,
)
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
    """Minimal app-state facade used by extension startup scaffolding."""

    _app_state: AppState

    # Project related
    def get_project_root(self) -> Path | None:
        project = self._app_state.project.current_project
        return project.path if project else None

    def get_annotations_dir(self) -> Path | None:
        project = self._app_state.project.current_project
        annotations = project.path / "annotations" if project else None
        return annotations if annotations and annotations.exists() else None

    def get_current_image_path(self) -> Path | None:
        return self._app_state.selection.selected_image_path

    def subscribe_to_selectedImagePathChanged(
        self, callback: Callable[[Path], None]
    ) -> None:
        self._app_state.selection.selectedImagePathChanged.connect(callback)

    def override_workspace_dataset_view(
        self,
        *,
        provider: WorkspaceDatasetProvider | None = None,
        writer: WorkspaceDatasetWriter | None = None,
        active_query: DatasetQuery | None = None,
    ) -> AbstractContextManager[WorkspaceDatasetView]:
        return self._app_state.workspace_dataset_view.override(
            provider=provider,
            writer=writer,
            active_query=active_query,
        )

    def get_current_annotations_snapshot(self) -> DatasetAnnotationsSnapshot | None:
        return self._app_state.workspace_dataset_view.annotations_snapshot

    def get_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        return self._app_state.workspace_dataset_view.get_annotations_snapshot(
            media_id=media_id
        )

    def count_media(self) -> int:
        return self._app_state.workspace_dataset_view.count_media()

    def get_media_page(self, *, limit: int, offset: int = 0) -> list[DatasetMediaItem]:
        return self._app_state.workspace_dataset_view.get_media_page(
            limit=limit, offset=offset
        )

    def replace_annotations(
        self,
        *,
        annotations: list[Annotation],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        return self._app_state.workspace_dataset_view.replace_annotations(
            annotations=annotations,
            reason=reason,
            media_id=media_id,
        )

    def update_annotation(
        self,
        *,
        annotation_key: str,
        annotation: Annotation,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        return self._app_state.workspace_dataset_view.update_annotation(
            annotation_key=annotation_key,
            annotation=annotation,
            media_id=media_id,
        )

    def delete_annotations(
        self,
        *,
        annotation_keys: list[str],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        return self._app_state.workspace_dataset_view.delete_annotations(
            annotation_keys=annotation_keys,
            reason=reason,
            media_id=media_id,
        )


__all__ = ["AppStateExtensionFacade", "ExtensionAppStateAPI"]
