from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from visverity.annotation.annotation_io_controller import ImageLoadResult
from visverity.dataset.domain import DatasetAnnotationsSnapshot, DatasetMediaItem, DatasetSlice
from .empty_workspace_data_writer import EmptyWorkspaceDataWriter
from visverity.dataset.workspace_data_protocols import (
    WorkspaceDataProvider,
    WorkspaceDataWriter,
    WorkspaceWriteResult,
)


class WorkspaceDataView(QObject):
    """Reactive workspace dataset facade with slice and selection state."""

    activeSliceChanged = Signal(object)  # DatasetSlice
    selectedMediaIdChanged = Signal(object)  # int | None
    mediaPageChanged = Signal(object)  # list[DatasetMediaItem]
    annotationsSnapshotChanged = Signal(object)  # DatasetAnnotationsSnapshot | None
    changed = Signal(str)

    def __init__(
        self,
        *,
        provider: WorkspaceDataProvider,
        writer: WorkspaceDataWriter | None = None,
        default_page_limit: int = 200,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._provider = provider
        self._writer = writer or EmptyWorkspaceDataWriter()
        self._active_slice = DatasetSlice.mirror_all()
        self._selected_media_id: int | None = None
        self._annotations_snapshot: DatasetAnnotationsSnapshot | None = None
        self._default_page_limit = max(1, int(default_page_limit))

    @property
    def active_slice(self) -> DatasetSlice:
        return self._active_slice

    @property
    def selected_media_id(self) -> int | None:
        return self._selected_media_id

    @property
    def annotations_snapshot(self) -> DatasetAnnotationsSnapshot | None:
        return self._annotations_snapshot

    def set_provider(self, provider: WorkspaceDataProvider) -> None:
        if provider is self._provider:
            return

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
        self.refresh_media_page(limit=self._default_page_limit, offset=0)

    def set_writer(self, writer: WorkspaceDataWriter) -> None:
        if writer is self._writer:
            return
        self._writer = writer
        self.changed.emit("writer")

    def set_active_slice(self, active_slice: DatasetSlice) -> None:
        if active_slice == self._active_slice:
            return
        self._active_slice = active_slice
        self.activeSliceChanged.emit(active_slice)
        self.changed.emit("active_slice")
        self.refresh_media_page(limit=self._default_page_limit, offset=0)

    def count_media(self) -> int:
        return self._provider.count_media(active_slice=self._active_slice)

    def resolve_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> DatasetMediaItem | None:
        return self._provider.resolve_media(media_id=media_id, media_path=media_path)

    def get_media_page(self, *, limit: int, offset: int = 0) -> list[DatasetMediaItem]:
        normalized_limit = max(1, int(limit))
        normalized_offset = max(0, int(offset))
        return self._provider.get_media_page(
            limit=normalized_limit,
            offset=normalized_offset,
            active_slice=self._active_slice,
        )

    def refresh_media_page(self, *, limit: int | None = None, offset: int = 0) -> list[DatasetMediaItem]:
        page = self.get_media_page(limit=limit or self._default_page_limit, offset=offset)
        self.mediaPageChanged.emit(page)
        self.changed.emit("media_page")
        return page

    def select_media(self, media_id: int | None) -> DatasetAnnotationsSnapshot | None:
        normalized_media_id = None if media_id is None else int(media_id)
        if normalized_media_id == self._selected_media_id:
            return self._annotations_snapshot

        self._selected_media_id = normalized_media_id
        self.selectedMediaIdChanged.emit(normalized_media_id)
        self.changed.emit("selected_media_id")

        if normalized_media_id is None:
            self._annotations_snapshot = None
            self.annotationsSnapshotChanged.emit(None)
            self.changed.emit("annotations_snapshot")
            return None

        snapshot = self._provider.load_annotations_snapshot(media_id=normalized_media_id)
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
        return self._provider.load_media(media_id=media_id, media_path=media_path)

    def replace_annotations(
        self,
        *,
        annotations: list[dict[str, Any]],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceWriteResult:
        target_media_id = self._resolve_target_media_id(media_id)
        if target_media_id is None:
            return WorkspaceWriteResult(ok=False, error="No media selected")
        return self._writer.replace_annotations(
            media_id=target_media_id,
            annotations=annotations,
            reason=reason,
        )

    def update_annotation(
        self,
        *,
        annotation_key: str,
        patch: dict[str, Any],
        media_id: int | None = None,
    ) -> WorkspaceWriteResult:
        target_media_id = self._resolve_target_media_id(media_id)
        if target_media_id is None:
            return WorkspaceWriteResult(ok=False, error="No media selected")
        return self._writer.update_annotation(
            media_id=target_media_id,
            annotation_key=annotation_key,
            patch=patch,
        )

    def delete_annotations(
        self,
        *,
        annotation_keys: list[str],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceWriteResult:
        target_media_id = self._resolve_target_media_id(media_id)
        if target_media_id is None:
            return WorkspaceWriteResult(ok=False, error="No media selected")
        if not annotation_keys:
            return WorkspaceWriteResult(ok=False, error="No annotation keys provided")
        return self._writer.delete_annotations(
            media_id=target_media_id,
            annotation_keys=annotation_keys,
            reason=reason,
        )

    def _resolve_target_media_id(self, media_id: int | None) -> int | None:
        if media_id is not None:
            return int(media_id)
        if self._selected_media_id is not None:
            return int(self._selected_media_id)
        return None
