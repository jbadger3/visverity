from __future__ import annotations

from pathlib import Path

from visverity.annotation.annotation_io_controller import AnnotationIOController, ImageLoadResult
from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetSlice,
    DatasetSliceKind,
)
from visverity.projects.project import Project
from visverity.projects.project_index import AssetRecord, VALID_STATUSES


class ProjectWorkspaceDatasetProvider:
    """Concrete workspace data provider backed by ProjectIndex and annotation IO."""

    def __init__(
        self,
        *,
        project: Project,
        annotation_io: AnnotationIOController | None = None,
    ) -> None:
        self._project = project
        self._annotation_io = annotation_io or AnnotationIOController()

    def get_media_page(
        self,
        *,
        limit: int,
        offset: int,
        active_slice: DatasetSlice,
    ) -> list[DatasetMediaItem]:
        normalized_limit = max(0, int(limit))
        normalized_offset = max(0, int(offset))
        if normalized_limit == 0:
            return []

        if active_slice.kind is DatasetSliceKind.MIRROR_ALL:
            records = self._list_assets_page(
                status=None,
                limit=normalized_limit,
                offset=normalized_offset,
            )
            return self._records_to_media_items(records)

        if active_slice.kind is DatasetSliceKind.PREDICATE_KEY:
            status = self._status_from_slice(active_slice)
            if status is None:
                return []
            records = self._list_assets_page(
                status=status,
                limit=normalized_limit,
                offset=normalized_offset,
            )
            return self._records_to_media_items(records, status_hint=status)

        if active_slice.kind is DatasetSliceKind.ID_SUBSET:
            page_media_ids = active_slice.media_ids[
                normalized_offset : normalized_offset + normalized_limit
            ]
            index = self._project.get_index()
            try:
                records: list[AssetRecord] = []
                for media_id in page_media_ids:
                    record = index.get_asset(int(media_id))
                    if record is not None:
                        records.append(record)
                return self._records_to_media_items(records)
            finally:
                index.close()

        return []

    def count_media(self, *, active_slice: DatasetSlice) -> int:
        if active_slice.kind is DatasetSliceKind.MIRROR_ALL:
            index = self._project.get_index()
            try:
                return index.total_assets()
            finally:
                index.close()

        if active_slice.kind is DatasetSliceKind.PREDICATE_KEY:
            status = self._status_from_slice(active_slice)
            if status is None:
                return 0
            index = self._project.get_index()
            try:
                return int(index.counts_by_status().get(status, 0))
            finally:
                index.close()

        if active_slice.kind is DatasetSliceKind.ID_SUBSET:
            index = self._project.get_index()
            try:
                found_count = 0
                for media_id in active_slice.media_ids:
                    if index.get_asset(int(media_id)) is not None:
                        found_count += 1
                return found_count
            finally:
                index.close()

        return 0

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
                record = index.get_asset(int(media_id))
                if record is None:
                    return None
                annotation_state = index.get_annotation_state(record.id)
                return self._build_media_item(
                    record,
                    status=annotation_state.status if annotation_state is not None else None,
                )

            assert media_path is not None
            candidate = Path(media_path)
            try:
                normalized = candidate.resolve()
            except OSError:
                normalized = candidate

            record = None
            try:
                rel_path = normalized.relative_to(self._project.path.resolve()).as_posix()
                record = index.find_asset_by_rel_path(rel_path)
            except ValueError:
                rel_path = None

            if record is None:
                record = index.find_asset_by_source_path(str(normalized))
            if record is None and rel_path is not None:
                record = index.find_asset_by_source_path(str(self._project.path / rel_path))
            if record is None:
                return None

            annotation_state = index.get_annotation_state(record.id)
            return self._build_media_item(
                record,
                status=annotation_state.status if annotation_state is not None else None,
            )
        finally:
            index.close()

    def load_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        index = self._project.get_index()
        try:
            record = index.get_asset(int(media_id))
            annotation_state = index.get_annotation_state(int(media_id))
        finally:
            index.close()

        if record is None:
            raise ValueError(f"Unknown media_id: {media_id}")

        media_path = self._resolve_asset_path(record)
        annotation_result = self._annotation_io.load_annotations_for_image(self._project, media_path)
        image_info_result = self._annotation_io.load_image_info_for_image(self._project, media_path)

        image_info = image_info_result.payload if image_info_result.ok else None
        if image_info is not None and annotation_state is not None:
            image_info = {
                **image_info,
                "status": annotation_state.status,
            }

        source_revision = None
        if annotation_result.annotation_path.exists():
            source_revision = str(int(annotation_result.annotation_path.stat().st_mtime_ns))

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

        return self._annotation_io.load_image(target_path)

    def _list_assets_page(
        self,
        *,
        status: str | None,
        limit: int,
        offset: int,
    ) -> list[AssetRecord]:
        index = self._project.get_index()
        try:
            return index.list_assets(status=status, limit=limit, offset=offset)
        finally:
            index.close()

    def _status_from_slice(self, active_slice: DatasetSlice) -> str | None:
        if active_slice.kind is not DatasetSliceKind.PREDICATE_KEY:
            return None

        predicate_key = active_slice.predicate_key or ""
        if not predicate_key.startswith("status:"):
            return None

        status = predicate_key.split(":", 1)[1].strip()
        if status not in VALID_STATUSES:
            return None
        return status

    def _records_to_media_items(
        self,
        records: list[AssetRecord],
        *,
        status_hint: str | None = None,
    ) -> list[DatasetMediaItem]:
        if not records:
            return []

        index = self._project.get_index()
        try:
            status_by_asset_id = (
                {}
                if status_hint is not None
                else index.get_annotation_states([record.id for record in records])
            )
            media_items: list[DatasetMediaItem] = []
            for record in records:
                status = status_hint
                if status is None:
                    annotation_state = status_by_asset_id.get(record.id)
                    status = annotation_state.status if annotation_state is not None else None
                media_items.append(self._build_media_item(record, status=status))
            return media_items
        finally:
            index.close()

    def _build_media_item(self, record: AssetRecord, *, status: str | None) -> DatasetMediaItem:
        return DatasetMediaItem(
            media_id=record.id,
            absolute_path=self._resolve_asset_path(record),
            rel_path=record.rel_path,
            source_path=record.source_path,
            width=record.width,
            height=record.height,
            status=status,
        )

    def _resolve_asset_path(self, record: AssetRecord) -> Path:
        if record.rel_path:
            return self._project.path / record.rel_path
        if record.source_path:
            return Path(record.source_path)
        return self._project.path / f"asset_{record.id}"
