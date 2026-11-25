from __future__ import annotations

from pathlib import Path

from visverity.annotation.image_loader import ImageLoadResult
from visverity.annotation.types import Annotation, ImageClassAnnotation
from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetQuery,
)
from visverity.dataset.workspace_dataset_protocols import (
    WorkspaceDatasetProvider,
    WorkspaceDatasetWriter,
    WorkspaceDatasetWriteResult,
)


class _ProviderStub:
    def get_media_page(
        self,
        *,
        limit: int,
        offset: int,
        query: DatasetQuery,
    ) -> list[DatasetMediaItem]:
        del limit, offset, query
        return [
            DatasetMediaItem(
                media_id=1,
                absolute_path=Path("/tmp/image_0001.png"),
            )
        ]

    def count_media(self, *, query: DatasetQuery) -> int:
        del query
        return 1

    def resolve_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> DatasetMediaItem | None:
        if media_id == 1:
            return DatasetMediaItem(
                media_id=1, absolute_path=Path("/tmp/image_0001.png")
            )
        if media_path is not None:
            return DatasetMediaItem(media_id=1, absolute_path=Path(media_path))
        return None

    def load_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        return DatasetAnnotationsSnapshot(
            media_id=media_id,
            media_path=Path("/tmp/image_0001.png"),
            annotations=(ImageClassAnnotation(id=1, class_id=1),),
        )

    def load_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> ImageLoadResult:
        resolved_path = Path("/tmp/image_0001.png")
        if media_path is not None:
            resolved_path = Path(media_path)
        if media_id == 1 or media_path is not None:
            return ImageLoadResult(image_path=resolved_path, pixmap=None)
        return ImageLoadResult(image_path=resolved_path, pixmap=None, error="not found")


class _CommandGatewayStub:
    def replace_annotations(
        self,
        *,
        media_id: int,
        annotations: list[Annotation],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        del media_id, annotations, reason
        return WorkspaceDatasetWriteResult(ok=True)

    def update_annotation(
        self,
        *,
        media_id: int,
        annotation_key: str,
        annotation: Annotation,
    ) -> WorkspaceDatasetWriteResult:
        del media_id, annotation_key, annotation
        return WorkspaceDatasetWriteResult(ok=True)

    def delete_annotations(
        self,
        *,
        media_id: int,
        annotation_keys: list[str],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        del media_id, annotation_keys, reason
        return WorkspaceDatasetWriteResult(ok=True)


def test_provider_stub_matches_protocol_contract() -> None:
    provider: WorkspaceDatasetProvider = _ProviderStub()

    page = provider.get_media_page(limit=50, offset=0, query=DatasetQuery())
    assert len(page) == 1
    assert page[0].media_id == 1
    assert provider.count_media(query=DatasetQuery()) == 1
    assert provider.resolve_media(media_id=1) is not None

    snapshot = provider.load_annotations_snapshot(media_id=1)
    assert snapshot.media_id == 1
    assert snapshot.annotations == (ImageClassAnnotation(id=1, class_id=1),)


def test_data_writer_stub_matches_protocol_contract() -> None:
    gateway: WorkspaceDatasetWriter = _CommandGatewayStub()

    assert (
        gateway.replace_annotations(
            media_id=1,
            annotations=[ImageClassAnnotation(id=1, class_id=1)],
            reason="test",
        ).ok
        is True
    )
    assert (
        gateway.update_annotation(
            media_id=1,
            annotation_key="annotation:1",
            annotation=ImageClassAnnotation(id=1, class_id=1),
        ).ok
        is True
    )
    assert (
        gateway.delete_annotations(
            media_id=1, annotation_keys=["id:1"], reason="test"
        ).ok
        is True
    )
