from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from visverity.annotation.types import BBoxAnnotation
from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetQuery,
    SortKey,
    SplitFilter,
)
from visverity.projects.index_models import MediaRecord


def test_dataset_media_item_uses_path_name_as_default_display_name() -> None:
    item = DatasetMediaItem(media_id=42, absolute_path=Path("/tmp/frame_0001.png"))

    assert item.display_name == "frame_0001.png"


def test_dataset_media_item_is_frozen() -> None:
    item = DatasetMediaItem(media_id=1, absolute_path=Path("/tmp/image.jpg"))

    with pytest.raises(FrozenInstanceError):
        item.media_id = 2


def test_dataset_media_item_value_equality() -> None:
    first = DatasetMediaItem(
        media_id=1,
        absolute_path=Path("/tmp/image.jpg"),
        rel_path="media/image.jpg",
        width=640,
        height=480,
        status="unstarted",
    )
    second = DatasetMediaItem(
        media_id=1,
        absolute_path=Path("/tmp/image.jpg"),
        rel_path="media/image.jpg",
        width=640,
        height=480,
        status="unstarted",
    )

    assert first == second


def test_annotations_snapshot_copies_mutable_inputs() -> None:
    image_info = MediaRecord(
        id=99, rel_path=None, width=1280, height=None, media_type="image"
    )
    annotation = BBoxAnnotation(id=1, class_id=2, bbox=(0.0, 0.0, 1.0, 1.0))
    annotations = [annotation]

    snapshot = DatasetAnnotationsSnapshot(
        media_id=99,
        media_path=Path("/tmp/frame.png"),
        annotation_path=Path("/tmp/frame.png.json"),
        image_info=image_info,
        annotations=tuple(annotations),
        source_revision="rev-1",
    )

    annotations.clear()

    assert snapshot.image_info == MediaRecord(
        id=99, rel_path=None, width=1280, height=None, media_type="image"
    )
    assert snapshot.annotations == (annotation,)


def test_annotations_snapshot_is_frozen() -> None:
    snapshot = DatasetAnnotationsSnapshot(media_id=1, media_path=Path("/tmp/image.png"))

    with pytest.raises(FrozenInstanceError):
        snapshot.media_id = 2


def test_dataset_query_defaults_are_unfiltered() -> None:
    query = DatasetQuery()

    assert query.search_text is None
    assert query.media_ids is None
    assert query.statuses == query.class_names == query.tags == ()
    assert query.sort_key is None


def test_dataset_query_from_ids_dedupes_preserving_order() -> None:
    assert DatasetQuery.from_ids([3, 2, 3, 1, 2]).media_ids == (3, 2, 1)


def test_dataset_query_normalizes_text_and_multi_values() -> None:
    query = DatasetQuery(
        search_text="  cat  ", tags=(" a ", "a", ""), class_names=("car", "cat", "car")
    )

    assert query.search_text == "cat"
    assert query.tags == ("a",)
    assert query.class_names == ("car", "cat")
    assert DatasetQuery(search_text="   ").search_text is None


def test_dataset_query_rejects_invalid_split() -> None:
    with pytest.raises(ValueError):
        DatasetQuery(split="invalid")  # type: ignore[arg-type]


def test_replacing_single_and_multiple_splits() -> None:
    query = DatasetQuery(split=SplitFilter.TRAIN)
    query = query.with_changes(splits=(SplitFilter.VAL, SplitFilter.UNASSIGNED))
    assert query.split is None
    assert query.splits == (SplitFilter.VAL, SplitFilter.UNASSIGNED)
    query = query.with_changes(split=SplitFilter.TEST)
    assert query.split is SplitFilter.TEST and query.splits == ()
    with pytest.raises(ValueError):
        DatasetQuery(split=SplitFilter.TRAIN, splits=(SplitFilter.TEST,))


def test_dataset_query_with_changes_returns_new_value() -> None:
    base = DatasetQuery(tags=("x",))
    changed = base.with_changes(search_text="hi")

    assert base.search_text is None
    assert changed.search_text == "hi"
    assert changed.tags == ("x",)


def test_dataset_query_relevance_sort_requires_search_text() -> None:
    with pytest.raises(ValueError):
        DatasetQuery(sort_key=SortKey.RELEVANCE)

    assert (
        DatasetQuery(search_text="a", sort_key=SortKey.RELEVANCE).sort_key
        is SortKey.RELEVANCE
    )


def test_dataset_query_is_frozen() -> None:
    with pytest.raises(FrozenInstanceError):
        DatasetQuery().search_text = "x"
