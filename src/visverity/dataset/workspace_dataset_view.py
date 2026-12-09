from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator

from PySide6.QtCore import QObject, Signal

from visverity.annotation.types import Annotation
from visverity.annotation.image_loader import ImageLoadResult
from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetQuery,
)
from visverity.dataset.empty_workspace_dataset_writer import EmptyWorkspaceDatasetWriter
from visverity.dataset.workspace_dataset_protocols import (
    WorkspaceDatasetProvider,
    WorkspaceDatasetWriter,
    WorkspaceDatasetWriteResult,
)
from visverity.projects.external_mutation import ExternalMutationInProgress


class WorkspaceDatasetView(QObject):
    """Reactive workspace dataset facade with slice and selection state."""

    activeQueryChanged = Signal(object)  # DatasetQuery
    selectedMediaIdChanged = Signal(object)  # int | None
    mediaPageChanged = Signal(object)  # list[DatasetMediaItem]
    annotationsSnapshotChanged = Signal(object)  # DatasetAnnotationsSnapshot | None
    changed = Signal(str)
    writeCompleted = Signal()  # an annotation write succeeded and files on disk changed

    def __init__(
        self,
        *,
        provider: WorkspaceDatasetProvider,
        writer: WorkspaceDatasetWriter | None = None,
        default_page_limit: int = 200,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._provider = provider
        self._writer = writer or EmptyWorkspaceDatasetWriter()
        self._active_query = DatasetQuery()
        self._selected_media_id: int | None = None
        self._annotations_snapshot: DatasetAnnotationsSnapshot | None = None
        self._default_page_limit = max(1, int(default_page_limit))
        self._history: list[dict[str, Any]] = []
        self._suspended = False

    def set_suspended(self, suspended: bool) -> None:
        self._suspended = bool(suspended)

    @property
    def active_query(self) -> DatasetQuery:
        return self._active_query

    @property
    def selected_media_id(self) -> int | None:
        return self._selected_media_id

    @property
    def annotations_snapshot(self) -> DatasetAnnotationsSnapshot | None:
        return self._annotations_snapshot

    def invalidate_annotations_snapshot(self) -> None:
        """Invalidate the selected snapshot after an external publication."""
        self._annotations_snapshot = None
        self.annotationsSnapshotChanged.emit(None)
        self.changed.emit("annotations_snapshot")

    @contextmanager
    def override(
        self,
        *,
        provider: WorkspaceDatasetProvider | None = None,
        writer: WorkspaceDatasetWriter | None = None,
        active_query: DatasetQuery | None = None,
    ) -> Generator[WorkspaceDatasetView, None, None]:
        """Temporarily apply data sources and restore previous state on exit."""
        state_snapshot = {
            "provider": self._provider,
            "writer": self._writer,
            "active_query": self._active_query,
            "selected_media_id": self._selected_media_id,
            "annotations_snapshot": self._annotations_snapshot,
        }
        self._history.append(state_snapshot)

        try:
            if provider is not None:
                self._provider = provider
                self.changed.emit("provider")

            if writer is not None:
                self._writer = writer
                self.changed.emit("writer")

            if active_query is not None:
                self._active_query = active_query
                self.activeQueryChanged.emit(active_query)
                self.changed.emit("active_query")

            self._selected_media_id = None
            self.selectedMediaIdChanged.emit(None)
            self.changed.emit("selected_media_id")

            self._annotations_snapshot = None
            self.annotationsSnapshotChanged.emit(None)
            self.changed.emit("annotations_snapshot")

            self.refresh_media_page(limit=self._default_page_limit, offset=0)
            yield self
        finally:
            previous = self._history.pop()

            self._provider = previous["provider"]
            self._writer = previous["writer"]
            self._active_query = previous["active_query"]
            self._selected_media_id = previous["selected_media_id"]
            self._annotations_snapshot = previous["annotations_snapshot"]

            self.changed.emit("provider")
            self.changed.emit("writer")
            self.activeQueryChanged.emit(self._active_query)
            self.changed.emit("active_query")
            self.selectedMediaIdChanged.emit(self._selected_media_id)
            self.changed.emit("selected_media_id")
            self.annotationsSnapshotChanged.emit(self._annotations_snapshot)
            self.changed.emit("annotations_snapshot")
            self.refresh_media_page(limit=self._default_page_limit, offset=0)

    def set_provider(self, provider: WorkspaceDatasetProvider) -> None:
        page = (
            []
            if self._suspended
            else provider.get_media_page(
                limit=self._default_page_limit, offset=0, query=self._active_query
            )
        )
        self._provider = provider
        if self._selected_media_id is not None:
            self._selected_media_id = None
            self.selectedMediaIdChanged.emit(None)
            self.changed.emit("selected_media_id")

        if self._annotations_snapshot is not None:
            self._annotations_snapshot = None
            self.annotationsSnapshotChanged.emit(None)
            self.changed.emit("annotations_snapshot")

        self.changed.emit("provider")
        self.mediaPageChanged.emit(page)
        self.changed.emit("media_page")

    def set_writer(self, writer: WorkspaceDatasetWriter) -> None:
        if writer is self._writer:
            return
        self._writer = writer
        self.changed.emit("writer")

    def set_active_query(self, active_query: DatasetQuery) -> None:
        if active_query == self._active_query:
            return
        self._active_query = active_query
        self.activeQueryChanged.emit(active_query)
        self.changed.emit("active_query")
        self.refresh_media_page(limit=self._default_page_limit, offset=0)

    def update_active_query(self, **changes: Any) -> None:
        self.set_active_query(self._active_query.with_changes(**changes))

    def count_media(self) -> int:
        if self._suspended:
            return 0
        return self._provider.count_media(query=self._active_query)

    def resolve_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> DatasetMediaItem | None:
        if self._suspended:
            return None
        return self._provider.resolve_media(media_id=media_id, media_path=media_path)

    def get_media_page(self, *, limit: int, offset: int = 0) -> list[DatasetMediaItem]:
        if self._suspended:
            return []
        normalized_limit = max(1, int(limit))
        normalized_offset = max(0, int(offset))
        return self._provider.get_media_page(
            limit=normalized_limit,
            offset=normalized_offset,
            query=self._active_query,
        )

    def refresh_media_page(
        self, *, limit: int | None = None, offset: int = 0
    ) -> list[DatasetMediaItem]:
        page = self.get_media_page(
            limit=limit or self._default_page_limit, offset=offset
        )
        self.mediaPageChanged.emit(page)
        self.changed.emit("media_page")
        return page

    def select_media(
        self, media_id: int | None, *, reload: bool = False
    ) -> DatasetAnnotationsSnapshot | None:
        """Select a media row; reload=True re-reads the snapshot even when the selection is unchanged."""
        if self._suspended:
            return None
        normalized_media_id = None if media_id is None else int(media_id)
        if normalized_media_id == self._selected_media_id and not reload:
            return self._annotations_snapshot

        if normalized_media_id != self._selected_media_id:
            self._selected_media_id = normalized_media_id
            self.selectedMediaIdChanged.emit(normalized_media_id)
            self.changed.emit("selected_media_id")

        if normalized_media_id is None:
            self._annotations_snapshot = None
            self.annotationsSnapshotChanged.emit(None)
            self.changed.emit("annotations_snapshot")
            return None

        try:
            snapshot = self._provider.load_annotations_snapshot(
                media_id=normalized_media_id
            )
        except Exception:
            self._annotations_snapshot = None
            self.annotationsSnapshotChanged.emit(None)
            self.changed.emit("annotations_snapshot")
            raise
        self._annotations_snapshot = snapshot
        self.annotationsSnapshotChanged.emit(snapshot)
        self.changed.emit("annotations_snapshot")
        return snapshot

    def load_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> ImageLoadResult:
        if self._suspended:
            raise RuntimeError(
                "Project data is unavailable during a repository operation."
            )
        return self._provider.load_media(media_id=media_id, media_path=media_path)

    def get_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        """Load annotations snapshot for a media row without changing current selection."""
        if self._suspended:
            raise RuntimeError(
                "Project data is unavailable during a repository operation."
            )
        return self._provider.load_annotations_snapshot(media_id=int(media_id))

    def replace_annotations(
        self,
        *,
        annotations: list[Annotation],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        target_media_id = self._resolve_target_media_id(media_id)
        if target_media_id is None:
            return WorkspaceDatasetWriteResult(ok=False, error="No media selected")
        result = self._writer.replace_annotations(
            media_id=target_media_id,
            annotations=annotations,
            reason=reason,
        )
        return self._complete_write(target_media_id, result)

    def update_annotation(
        self,
        *,
        annotation_key: str,
        annotation: Annotation,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        target_media_id = self._resolve_target_media_id(media_id)
        if target_media_id is None:
            return WorkspaceDatasetWriteResult(ok=False, error="No media selected")
        result = self._writer.update_annotation(
            media_id=target_media_id,
            annotation_key=annotation_key,
            annotation=annotation,
        )
        return self._complete_write(target_media_id, result)

    def delete_annotations(
        self,
        *,
        annotation_keys: list[str],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        target_media_id = self._resolve_target_media_id(media_id)
        if target_media_id is None:
            return WorkspaceDatasetWriteResult(ok=False, error="No media selected")
        if not annotation_keys:
            return WorkspaceDatasetWriteResult(
                ok=False, error="No annotation keys provided"
            )
        result = self._writer.delete_annotations(
            media_id=target_media_id,
            annotation_keys=annotation_keys,
            reason=reason,
        )
        return self._complete_write(target_media_id, result)

    def _complete_write(
        self, media_id: int, result: WorkspaceDatasetWriteResult
    ) -> WorkspaceDatasetWriteResult:
        if not result.ok and result.published and self._selected_media_id == media_id:
            self.invalidate_annotations_snapshot()
        if result.ok or result.published:
            self.writeCompleted.emit()
        if result.ok:
            try:
                self._refresh_annotations_snapshot_for_selected_media(media_id)
            except (
                ValueError,
                OSError,
                sqlite3.Error,
                ExternalMutationInProgress,
            ) as exc:
                self._annotations_snapshot = None
                self.annotationsSnapshotChanged.emit(None)
                self.changed.emit("annotations_snapshot")
                return WorkspaceDatasetWriteResult(
                    ok=False, error=str(exc), published=True, load_failed=True
                )
        return result

    def _refresh_annotations_snapshot_for_selected_media(self, media_id: int) -> None:
        if self._suspended:
            return
        if self._selected_media_id != int(media_id):
            return
        snapshot = self._provider.load_annotations_snapshot(media_id=int(media_id))
        self._annotations_snapshot = snapshot
        self.annotationsSnapshotChanged.emit(snapshot)
        self.changed.emit("annotations_snapshot")

    def _resolve_target_media_id(self, media_id: int | None) -> int | None:
        if self._suspended:
            return None
        if media_id is not None:
            return int(media_id)
        if self._selected_media_id is not None:
            return int(self._selected_media_id)
        return None
