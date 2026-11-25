from __future__ import annotations

from pathlib import Path

from visverity.annotation.image_loader import ImageLoadResult
from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetQuery,
)


class EmptyWorkspaceDatasetProvider:
    """Safe no-project provider used when no workspace project is active."""

    def get_media_page(
        self,
        *,
        limit: int,
        offset: int,
        query: DatasetQuery,
    ) -> list[DatasetMediaItem]:
        del limit, offset, query
        return []

    def count_media(self, *, query: DatasetQuery) -> int:
        del query
        return 0

    def resolve_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> DatasetMediaItem | None:
        del media_id, media_path
        return None

    def load_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        raise ValueError(f"No active project for media_id={media_id}")

    def load_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> ImageLoadResult:
        del media_id
        target_path = None if media_path is None else Path(media_path)
        return ImageLoadResult(
            image_path=target_path,
            pixmap=None,
            error="No active project",
        )
