from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetSlice,
    DatasetSliceKind,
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
    image_info = MediaRecord(id=99, rel_path=None, width=1280, height=None, media_type="image")
    annotations = [{"id": 1, "category_id": 2}]

    snapshot = DatasetAnnotationsSnapshot(
        media_id=99,
        media_path=Path("/tmp/frame.png"),
        annotation_path=Path("/tmp/frame.png.json"),
        image_info=image_info,
        annotations=tuple(annotations),
        source_revision="rev-1",
    )

    annotations[0]["category_id"] = -1

    assert snapshot.image_info == MediaRecord(id=99, rel_path=None, width=1280, height=None, media_type="image")
    assert snapshot.annotations == ({"id": 1, "category_id": 2},)


def test_annotations_snapshot_is_frozen() -> None:
    snapshot = DatasetAnnotationsSnapshot(media_id=1, media_path=Path("/tmp/image.png"))

    with pytest.raises(FrozenInstanceError):
        snapshot.media_id = 2


def test_dataset_slice_mirror_all_constructor() -> None:
    slice_value = DatasetSlice.mirror_all()

    assert slice_value.kind is DatasetSliceKind.MIRROR_ALL
    assert slice_value.media_ids == ()
    assert slice_value.predicate_key is None


def test_dataset_slice_id_subset_constructor_dedupes_preserving_order() -> None:
    slice_value = DatasetSlice.id_subset([3, 2, 3, 1, 2])

    assert slice_value.kind is DatasetSliceKind.ID_SUBSET
    assert slice_value.media_ids == (3, 2, 1)
    assert slice_value.predicate_key is None


def test_dataset_slice_predicate_constructor_strips_key() -> None:
    slice_value = DatasetSlice.predicate("  hard-negatives  ")

    assert slice_value.kind is DatasetSliceKind.PREDICATE_KEY
    assert slice_value.predicate_key == "hard-negatives"
    assert slice_value.media_ids == ()


def test_dataset_slice_rejects_invalid_state() -> None:
    with pytest.raises(ValueError):
        DatasetSlice(kind=DatasetSliceKind.MIRROR_ALL, media_ids=(1,))

    with pytest.raises(ValueError):
        DatasetSlice(kind=DatasetSliceKind.ID_SUBSET, media_ids=(1,), predicate_key="x")

    with pytest.raises(ValueError):
        DatasetSlice(kind=DatasetSliceKind.PREDICATE_KEY, predicate_key="")
