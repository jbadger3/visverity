from __future__ import annotations

from pathlib import Path

from visverity.annotation.annotation_io_controller import ImageLoadResult
from visverity.dataset.domain import DatasetAnnotationsSnapshot, DatasetMediaItem, DatasetSlice


class EmptyWorkspaceDatasetProvider:
    """Safe no-project provider used when no workspace project is active."""

    def get_media_page(
        self,
        *,
        limit: int,
        offset: int,
        active_slice: DatasetSlice,
    ) -> list[DatasetMediaItem]:
        del limit, offset, active_slice
        return []

    def count_media(self, *, active_slice: DatasetSlice) -> int:
        del active_slice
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
