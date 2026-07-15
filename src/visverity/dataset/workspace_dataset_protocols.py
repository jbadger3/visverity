from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from visverity.annotation.annotation_io_controller import ImageLoadResult
from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetSlice,
)


class WorkspaceDatasetProvider(Protocol):
    """Read-only provider contract for workspace dataset access."""

    def get_media_page(
        self,
        *,
        limit: int,
        offset: int,
        active_slice: DatasetSlice,
    ) -> list[DatasetMediaItem]:
        """Return a deterministic page of media rows for the active slice."""
        ...

    def count_media(self, *, active_slice: DatasetSlice) -> int:
        """Return the number of media rows visible in the active slice."""
        ...

    def resolve_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> DatasetMediaItem | None:
        """Resolve a media row by identifier or path."""
        ...

    def load_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        """Load selected-media annotations and related metadata for one media item."""
        ...

    def load_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> ImageLoadResult:
        """Load media pixels for rendering by identifier or path."""
        ...


@dataclass(frozen=True, slots=True)
class WorkspaceDatasetWriteResult:
    """Explicit write outcome used by UI callers for user-facing error handling."""

    ok: bool
    error: str | None = None


class WorkspaceDatasetWriter(Protocol):
    """Validated write contract reserved for later phases."""

    def replace_annotations(
        self,
        *,
        media_id: int,
        annotations: list[dict[str, Any]],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        """Replace all annotations for a media item in one validated command."""
        ...

    def update_annotation(
        self,
        *,
        media_id: int,
        annotation_key: str,
        patch: dict[str, Any],
    ) -> WorkspaceDatasetWriteResult:
        """Apply a validated partial update to a single annotation."""
        ...

    def delete_annotations(
        self,
        *,
        media_id: int,
        annotation_keys: list[str],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        """Delete one or more annotations for a media item by annotation keys."""
        ...
