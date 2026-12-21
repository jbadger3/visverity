from __future__ import annotations

from collections import Counter
from pathlib import Path
from uuid import uuid4

import orjson
import pytest
from visverity.annotation.codecs import annotation_to_json
from visverity.annotation.types import (
    Annotation,
    CaptionAnnotation,
    ImageClassAnnotation,
    annotation_count_key,
)
from visverity.dataset.domain import DatasetQuery
from visverity.dataset.folder_dataset_provider import (
    FolderDatasetProvider,
)
from visverity.dataset.workspace_dataset_protocols import WorkspaceDatasetProvider
from visverity.dataset.dataset import Dataset
from visverity.dataset import media_roots
from visverity.dataset.media_roots import MediaRoots
from visverity.dataset.folder_dataset_writer import (
    FolderDatasetWriter,
)
from visverity.dataset.dataset_index import MediaRecord, DatasetIndex


def _create_dataset(tmp_path: Path) -> Dataset:
    dataset_path = tmp_path / "dataset-provider.slproj"
    dataset = Dataset(path=dataset_path)
    dataset.initialize()
    return dataset


def _seed_media(
    dataset: Dataset,
    *,
    rel_path: str,
    source_path: Path,
    width: int,
    height: int,
    status: str,
    annotations: list[Annotation],
) -> int:
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(b"img")

    index = dataset.get_index()
    try:
        media_id = index.upsert_media(
            rel_path=rel_path,
            width=width,
            height=height,
        )
        for annotation in annotations:
            if isinstance(annotation, ImageClassAnnotation):
                index.upsert_class(
                    class_id=annotation.class_id,
                    name=f"Class {annotation.class_id}",
                    color=None,
                )
        index.replace_media_class_counts(
            media_id, Counter(map(annotation_count_key, annotations))
        )
        index.set_annotation_state(media_id, status=status)
    finally:
        index.close()

    annotation_path = dataset.annotations_dir / f"{source_path.name}.jsonl"
    with open(annotation_path, "w", encoding="utf-8") as handle:
        for annotation in annotations:
            handle.write(orjson.dumps(annotation_to_json(annotation)).decode("utf-8"))
            handle.write("\n")

    return media_id


def test_dataset_workspace_dataset_provider_matches_protocol(tmp_path: Path) -> None:
    dataset = _create_dataset(tmp_path)

    provider: WorkspaceDatasetProvider = FolderDatasetProvider(dataset=dataset)

    assert provider.count_media(query=DatasetQuery()) == 0


def test_get_media_page_and_count_media_use_dataset_index(tmp_path: Path) -> None:
    dataset = _create_dataset(tmp_path)
    first_id = _seed_media(
        dataset,
        rel_path="media/a.png",
        source_path=dataset.path / "media" / "a.png",
        width=640,
        height=480,
        status="unstarted",
        annotations=[],
    )
    second_id = _seed_media(
        dataset,
        rel_path="media/b.png",
        source_path=dataset.path / "media" / "b.png",
        width=1280,
        height=720,
        status="done",
        annotations=[ImageClassAnnotation(id=2, class_id=1)],
    )

    provider = FolderDatasetProvider(dataset=dataset)

    page = provider.get_media_page(limit=10, offset=0, query=DatasetQuery())

    assert [item.media_id for item in page] == [first_id, second_id]
    assert [item.status for item in page] == ["unstarted", "done"]
    assert provider.count_media(query=DatasetQuery()) == 2


def test_media_ids_query_preserves_requested_order(tmp_path: Path) -> None:
    dataset = _create_dataset(tmp_path)
    first_id = _seed_media(
        dataset,
        rel_path="media/a.png",
        source_path=dataset.path / "media" / "a.png",
        width=10,
        height=10,
        status="unstarted",
        annotations=[],
    )
    second_id = _seed_media(
        dataset,
        rel_path="media/b.png",
        source_path=dataset.path / "media" / "b.png",
        width=10,
        height=10,
        status="review",
        annotations=[],
    )

    provider = FolderDatasetProvider(dataset=dataset)
    query = DatasetQuery.from_ids([second_id, first_id])

    page = provider.get_media_page(limit=10, offset=0, query=query)

    assert [item.media_id for item in page] == [second_id, first_id]
    assert provider.count_media(query=query) == 2


def test_status_query_filters_rows(tmp_path: Path) -> None:
    dataset = _create_dataset(tmp_path)
    _seed_media(
        dataset,
        rel_path="media/a.png",
        source_path=dataset.path / "media" / "a.png",
        width=10,
        height=10,
        status="unstarted",
        annotations=[],
    )
    done_id = _seed_media(
        dataset,
        rel_path="media/b.png",
        source_path=dataset.path / "media" / "b.png",
        width=10,
        height=10,
        status="done",
        annotations=[ImageClassAnnotation(id=3, class_id=1)],
    )

    provider = FolderDatasetProvider(dataset=dataset)

    page = provider.get_media_page(
        limit=10, offset=0, query=DatasetQuery(statuses=("done",))
    )

    assert [item.media_id for item in page] == [done_id]
    assert provider.count_media(query=DatasetQuery(statuses=("done",))) == 1


def test_resolve_media_by_id_and_path(tmp_path: Path) -> None:
    dataset = _create_dataset(tmp_path)
    source_path = dataset.path / "media" / "a.png"
    media_id = _seed_media(
        dataset,
        rel_path="media/a.png",
        source_path=source_path,
        width=50,
        height=20,
        status="review",
        annotations=[],
    )

    provider = FolderDatasetProvider(dataset=dataset)

    resolved_by_id = provider.resolve_media(media_id=media_id)
    resolved_by_path = provider.resolve_media(media_path=source_path)

    assert resolved_by_id is not None
    assert resolved_by_id.media_id == media_id
    assert resolved_by_path is not None
    assert resolved_by_path.media_id == media_id


def test_load_annotations_snapshot_returns_expected_payload(tmp_path: Path) -> None:
    dataset = _create_dataset(tmp_path)
    source_path = dataset.path / "media" / "annotated.png"
    media_id = _seed_media(
        dataset,
        rel_path="media/annotated.png",
        source_path=source_path,
        width=320,
        height=240,
        status="done",
        annotations=[ImageClassAnnotation(id=7, class_id=9)],
    )

    provider = FolderDatasetProvider(dataset=dataset)

    snapshot = provider.load_annotations_snapshot(media_id=media_id)

    assert snapshot.media_id == media_id
    assert snapshot.media_path == source_path
    assert snapshot.annotation_path == dataset.annotations_dir / "annotated.png.jsonl"
    assert snapshot.annotations == (ImageClassAnnotation(id=7, class_id=9),)
    assert snapshot.image_info is not None
    assert snapshot.image_info.id == media_id
    assert snapshot.image_info.annotation_status == "done"
    assert snapshot.source_revision is not None


def test_get_media_page_uses_batched_annotation_state_lookup() -> None:
    class _IndexStub:
        def __init__(self) -> None:
            self.get_annotation_states_calls = 0

        def query_media(self, query, *, limit, offset) -> list[MediaRecord]:
            del query, limit, offset
            return [
                MediaRecord(1, "media/a.png", 10, 10, "image"),
                MediaRecord(2, "media/b.png", 20, 20, "image"),
            ]

        def get_annotation_states(self, media_ids: list[int]) -> dict[int, object]:
            self.get_annotation_states_calls += 1
            assert media_ids == [1, 2]
            return {
                1: type("State", (), {"annotation_status": "unstarted"})(),
                2: type("State", (), {"annotation_status": "done"})(),
            }

        def duplicate_filenames(self, filenames: list[str]) -> set[str]:
            return set()

        def close(self) -> None:
            return

    class _DatasetStub:
        def __init__(self, index: _IndexStub) -> None:
            self.path = Path("/tmp/provider-page.slproj")
            self._index = index

        def get_index(self) -> _IndexStub:
            return self._index

        def resolve_media_path(self, record, *, roots=None) -> Path:
            assert roots is None
            return self.path / record.rel_path

    index = _IndexStub()
    provider = FolderDatasetProvider(dataset=_DatasetStub(index))  # type: ignore[arg-type]

    page = provider.get_media_page(limit=10, offset=0, query=DatasetQuery())

    assert [item.media_id for item in page] == [1, 2]
    assert [item.status for item in page] == ["unstarted", "done"]
    assert index.get_annotation_states_calls == 1


def test_linked_media_annotations_survive_missing_and_relocated_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    dataset = _create_dataset(tmp_path)
    import_id = uuid4()
    index = dataset.get_index()
    try:
        media_id = index.upsert_media(rel_path="train/images/dog.jpg")
        index._get_connection().execute(
            "UPDATE media SET import_id = ?, is_linked = 1 WHERE id = ?",
            (str(import_id), media_id),
        )
    finally:
        index.close()

    writer = FolderDatasetWriter(dataset=dataset)
    annotation = CaptionAnnotation(id=1, caption="a dog")
    assert writer.replace_annotations(
        media_id=media_id, annotations=[annotation], reason="test"
    ).ok
    annotation_path = (
        dataset.annotations_dir
        / "linked"
        / str(import_id)
        / "train/images/dog.jpg.jsonl"
    )
    assert annotation_path.is_file()
    provider = FolderDatasetProvider(dataset=dataset)
    item = provider.get_media_page(limit=10, offset=0, query=DatasetQuery())[0]
    assert item.absolute_path is None
    assert item.display_name == "dog.jpg"
    assert provider.load_media(media_id=media_id).error is not None
    snapshot = provider.load_annotations_snapshot(media_id=media_id)
    assert snapshot.media_path is None
    assert snapshot.annotations == (annotation,)
    assert snapshot.image_info is not None
    assert snapshot.image_info.annotation_count == 1

    dataset.archive_dataset_index()
    restored_index = DatasetIndex(tmp_path / "recovered.sqlite")
    restored_index.rehydrate(
        dataset.metadata_dir, annotations_dir=dataset.annotations_dir
    )
    try:
        restored = restored_index.get_media(media_id)
        assert restored is not None
        assert restored.annotation_count == 1
        assert restored.is_linked
        assert restored_index.prune_missing_files(dataset.path) == 0
    finally:
        restored_index.close()

    roots = MediaRoots(dataset.uuid)
    roots.set(import_id, tmp_path / "source")
    first_path = tmp_path / "source/train/images/dog.jpg"
    assert provider.resolve_media(media_id=media_id).absolute_path == first_path
    assert provider.resolve_media(media_path=first_path).media_id == media_id
    roots.set(import_id, tmp_path / "relocated")
    second_path = tmp_path / "relocated/train/images/dog.jpg"
    assert provider.resolve_media(media_id=media_id).absolute_path == second_path
    assert provider.resolve_media(media_path=first_path) is None
    assert provider.resolve_media(media_path=second_path).media_id == media_id
    assert provider.load_annotations_snapshot(media_id=media_id).annotations == (
        annotation,
    )
    assert annotation_path.is_file()
