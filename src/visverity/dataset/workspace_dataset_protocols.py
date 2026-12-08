from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from visverity.annotation.types import Annotation
from visverity.annotation.image_loader import ImageLoadResult
from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetQuery,
)


class WorkspaceDatasetProvider(Protocol):
    """Read-only provider contract for workspace dataset access."""

    def get_media_page(
        self,
        *,
        limit: int,
        offset: int,
        query: DatasetQuery,
    ) -> list[DatasetMediaItem]:
        """Return a deterministic page of media rows matching the query."""
        ...

    def count_media(self, *, query: DatasetQuery) -> int:
        """Return the number of media rows matching the query."""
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
    published: bool = False
    load_failed: bool = False


class WorkspaceDatasetWriter(Protocol):
    """Validated write contract reserved for later phases."""

    def replace_annotations(
        self,
        *,
        media_id: int,
        annotations: list[Annotation],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        """Replace all annotations for a media item in one validated command."""
        ...

    def update_annotation(
        self,
        *,
        media_id: int,
        annotation_key: str,
        annotation: Annotation,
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
