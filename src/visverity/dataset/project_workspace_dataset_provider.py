from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from visverity.annotation.image_loader import ImageLoadResult, load_image
from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetQuery,
)
from visverity.projects.project import Project, ProjectAccessMode
from visverity.projects.project_index import MediaRecord


class ProjectWorkspaceDatasetProvider:
    """Concrete workspace data provider backed by ProjectIndex and annotation IO."""

    def __init__(
        self,
        *,
        project: Project,
    ) -> None:
        self._project = project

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
            candidate = Path(media_path)
            try:
                normalized = candidate.resolve()
            except OSError:
                normalized = candidate

            try:
                rel_path = normalized.relative_to(
                    self._project.path.resolve()
                ).as_posix()
            except ValueError:
                return None

            record = index.find_media_by_rel_path(rel_path)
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
        annotation_result = self._project.load_annotations_for_image(media_path)
        error = annotation_result.error
        if (
            error is None
            and record.object_count > 0
            and not annotation_result.annotation_path.exists()
        ):
            error = (
                "Missing annotations required by the project index: "
                f"{annotation_result.annotation_path}"
            )
        if error is not None:
            if self._project.access_mode is ProjectAccessMode.EDITABLE:
                self._project.set_access_mode(
                    ProjectAccessMode.BLOCKED,
                    reason=f"{error}. Resolve this problem before editing.",
                )
            raise ValueError(error)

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
        finally:
            index.close()

        media_items: list[DatasetMediaItem] = []
        for record in records:
            annotation_state = status_by_media_id.get(record.id)
            status = (
                annotation_state.annotation_status
                if annotation_state is not None
                else None
            )
            media_items.append(self._build_media_item(record, status=status))
        return media_items

    def _build_media_item(
        self, record: MediaRecord, *, status: str | None
    ) -> DatasetMediaItem:
        return DatasetMediaItem(
            media_id=record.id,
            absolute_path=self._resolve_media_path(record),
            rel_path=record.rel_path,
            width=record.width,
            height=record.height,
            status=status,
        )

    def _resolve_media_path(self, record: MediaRecord) -> Path:
        assert record.rel_path is not None, "Media record must have a relative path"
        return self._project.path / record.rel_path
