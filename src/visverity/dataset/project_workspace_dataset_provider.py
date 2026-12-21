from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Mapping
from uuid import UUID

from visverity.annotation.image_loader import ImageLoadResult, load_image
from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetQuery,
)
from visverity.projects.project import AnnotationLoadError, Project
from visverity.projects.project_index import MediaRecord
from visverity.projects.media_roots import MediaRoots


class ProjectWorkspaceDatasetProvider:
    """Concrete workspace data provider backed by ProjectIndex and annotation IO."""

    def __init__(
        self,
        *,
        project: Project,
    ) -> None:
        self._project = project

    @property
    def project(self) -> Project:
        """Return the project backing this provider."""
        return self._project

    def get_media_page(
        self,
        *,
        limit: int,
        offset: int,
        query: DatasetQuery,
    ) -> list[DatasetMediaItem]:
        normalized_limit = max(0, int(limit))
        normalized_offset = max(0, int(offset))
        if normalized_limit == 0:
            return []

        index = self._project.get_index()
        try:
            records = index.query_media(
                query, limit=normalized_limit, offset=normalized_offset
            )
        finally:
            index.close()
        return self._records_to_media_items(records)

    def count_media(self, *, query: DatasetQuery) -> int:
        index = self._project.get_index()
        try:
            return index.count_media(query)
        finally:
            index.close()

    def resolve_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> DatasetMediaItem | None:
        if media_id is None and media_path is None:
            return None

        index = self._project.get_index()
        try:
            if media_id is not None:
                record = index.get_media(int(media_id))
                if record is None:
                    return None
                annotation_state = index.get_annotation_state(record.id)
                return self._build_media_item(
                    record,
                    status=annotation_state.annotation_status
                    if annotation_state is not None
                    else None,
                )

            assert media_path is not None
            record = self._project.find_media_by_path(media_path, index=index)
            if record is None:
                return None

            annotation_state = index.get_annotation_state(record.id)
            return self._build_media_item(
                record,
                status=annotation_state.annotation_status
                if annotation_state is not None
                else None,
            )
        finally:
            index.close()

    def load_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        index = self._project.get_index()
        try:
            record = index.get_media(int(media_id))
            annotation_state = index.get_annotation_state(int(media_id))
        finally:
            index.close()

        if record is None:
            raise ValueError(f"Unknown media_id: {media_id}")

        media_path = self._resolve_media_path(record)
        annotation_result = self._project.load_annotations(
            self._project.annotation_path_for_media(record)
        )
        if not annotation_result.ok:
            raise AnnotationLoadError(annotation_result.error)

        image_info = record
        if (
            annotation_state is not None
            and annotation_state.annotation_status != record.annotation_status
        ):
            image_info = replace(
                record, annotation_status=annotation_state.annotation_status
            )

        source_revision = None
        if annotation_result.annotation_path.exists():
            source_revision = str(
                int(annotation_result.annotation_path.stat().st_mtime_ns)
            )

        return DatasetAnnotationsSnapshot(
            media_id=record.id,
            media_path=media_path,
            annotation_path=annotation_result.annotation_path,
            image_info=image_info,
            annotations=tuple(annotation_result.annotations),
            source_revision=source_revision,
        )

    def load_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> ImageLoadResult:
        target_path: Path | None = None
        if media_id is not None:
            media_item = self.resolve_media(media_id=media_id)
            if media_item is not None:
                target_path = media_item.absolute_path
                if target_path is None:
                    return ImageLoadResult(
                        image_path=None,
                        pixmap=None,
                        error="The linked media source is not mapped on this machine.",
                    )
        elif media_path is not None:
            target_path = Path(media_path)

        return load_image(target_path)

    def _records_to_media_items(
        self, records: list[MediaRecord]
    ) -> list[DatasetMediaItem]:
        if not records:
            return []

        index = self._project.get_index()
        try:
            status_by_media_id = index.get_annotation_states(
                [record.id for record in records]
            )
            duplicate_names = index.duplicate_filenames(
                [Path(record.rel_path).name for record in records if record.rel_path]
            )
        finally:
            index.close()

        media_items: list[DatasetMediaItem] = []
        roots = (
            MediaRoots(self._project.uuid).load()
            if any(record.is_linked for record in records)
            else None
        )
        for record in records:
            annotation_state = status_by_media_id.get(record.id)
            status = (
                annotation_state.annotation_status
                if annotation_state is not None
                else None
            )
            media_items.append(
                self._build_media_item(
                    record, status=status, roots=roots, duplicate_names=duplicate_names
                )
            )
        return media_items

    def _build_media_item(
        self,
        record: MediaRecord,
        *,
        status: str | None,
        roots: Mapping[UUID, Path] | None = None,
        duplicate_names: set[str] | None = None,
    ) -> DatasetMediaItem:
        name = Path(record.rel_path).name if record.rel_path else ""
        display_name = (
            f"{name} ({(record.import_id or 'project')[:8]} / {record.id})"
            if duplicate_names is not None and name in duplicate_names
            else ""
        )
        return DatasetMediaItem(
            media_id=record.id,
            absolute_path=self._resolve_media_path(record, roots=roots),
            rel_path=record.logical_path if record.is_linked else record.rel_path,
            width=record.width,
            height=record.height,
            status=status,
            import_id=record.import_id,
            is_linked=record.is_linked,
            is_deleted=record.is_deleted,
            display_name=display_name,
        )

    def _resolve_media_path(
        self, record: MediaRecord, *, roots: Mapping[UUID, Path] | None = None
    ) -> Path | None:
        return self._project.resolve_media_path(record, roots=roots)
