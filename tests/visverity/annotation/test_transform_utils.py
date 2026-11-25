from __future__ import annotations

import numpy as np
from pycocotools import mask as coco_mask

from visverity.annotation.shared import transform_utils
from visverity.annotation.types import (
    BBoxAnnotation,
    Keypoint,
    KeypointVisibility,
    KeypointsAnnotation,
    MaskAnnotation,
    PolygonAnnotation,
)


def _sample_mask() -> np.ndarray:
    mask = np.zeros((8, 10), dtype=np.uint8)
    mask[2:6, 3:8] = 1
    return mask


def test_annotation_class_id_from_typed_annotation() -> None:
    assert (
        transform_utils.annotation_class_id(
            BBoxAnnotation(id=1, class_id=7, bbox=(0, 0, 1, 1))
        )
        == 7
    )


def test_annotation_bbox_from_typed_annotation() -> None:
    annotation = BBoxAnnotation(id=1, class_id=7, bbox=(1, 2, 3, 4))
    assert transform_utils.annotation_bbox(annotation) == (1.0, 2.0, 3.0, 4.0)


def test_polygon_segmentation_helpers() -> None:
    annotation = PolygonAnnotation(
        id=1,
        class_id=1,
        segmentation=(((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)),),
    )

    polygons = transform_utils.annotation_segmentation_polygons(annotation)
    center = transform_utils.annotation_segmentation_center(annotation)

    assert polygons == [[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]]
    assert center == (5.0, 5.0)


def test_mask_array_to_coco_rle_round_trip() -> None:
    mask = _sample_mask()
    rle = transform_utils.mask_array_to_coco_rle(mask)

    assert rle.size == (8, 10)
    assert isinstance(rle.counts, str)

    decoded = coco_mask.decode({"size": list(rle.size), "counts": rle.counts})
    if decoded.ndim == 3:
        decoded = decoded[:, :, 0]
    assert np.array_equal(decoded.astype(np.uint8), mask)


def test_mask_projection_helpers_for_rle_payload() -> None:
    mask = _sample_mask()
    rle = transform_utils.mask_array_to_coco_rle(mask)
    annotation = MaskAnnotation(id=1, class_id=1, segmentation=rle)

    mask_array = transform_utils.annotation_segmentation_mask_array(annotation)
    cropped = transform_utils.annotation_segmentation_cropped_mask(annotation)
    anchor = transform_utils.annotation_segmentation_mask_anchor(annotation)

    assert isinstance(mask_array, np.ndarray)
    assert mask_array is not None
    assert mask_array.shape == (8, 10)
    assert cropped is not None
    assert cropped[0].shape == (4, 5)
    assert cropped[1] == (3.0, 2.0)
    assert anchor is not None
    assert anchor == (5.5, 4.0)


def test_annotation_mask_pixel_anchor_returns_foreground_point() -> None:
    mask = _sample_mask()
    anchor = transform_utils.annotation_mask_pixel_anchor(mask)

    assert anchor is not None
    assert mask[int(anchor[1]), int(anchor[0])] == 1
    assert (
        transform_utils.annotation_mask_pixel_anchor(np.zeros((4, 4), dtype=np.uint8))
        is None
    )


def test_annotation_keypoints_anchor_uses_first_visible_keypoint() -> None:
    annotation = KeypointsAnnotation(
        id=1,
        class_id=1,
        keypoints=(
            Keypoint(point=(1.0, 2.0), visibility=KeypointVisibility.NOT_LABELED),
            Keypoint(point=(3.0, 4.0), visibility=KeypointVisibility.VISIBLE),
            Keypoint(point=(9.0, 9.0), visibility=KeypointVisibility.VISIBLE),
        ),
    )
    assert transform_utils.annotation_keypoints_anchor(annotation) == (3.0, 4.0)


def test_geometry_polygon_area_and_bbox() -> None:
    square = [(0.0, 0.0), (3.0, 0.0), (3.0, 2.0), (0.0, 2.0)]

    assert transform_utils.polygon_area(square) == 6.0
    assert transform_utils.polygon_bbox([square]) == (0.0, 0.0, 3.0, 2.0)


def test_build_annotation_render_entry_for_bbox_annotation() -> None:
    annotation = BBoxAnnotation(id=12, class_id=4, bbox=(1.0, 2.0, 3.0, 4.0))
    entry = transform_utils.build_annotation_render_entry(annotation, 1)

    assert entry["annotation"] is annotation
    assert entry["annotation_key"] == "id:12"
    assert entry["annotation_id"] == "12"
    assert entry["class_id"] == 4
    assert entry["primary_modality"] == "Bounding Box"
    assert entry["bbox"] == (1.0, 2.0, 3.0, 4.0)


def test_build_annotation_render_cache_from_annotations() -> None:
    annotations = [
        BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0)),
        PolygonAnnotation(
            id=2, class_id=1, segmentation=(((0.0, 0.0), (2.0, 0.0), (2.0, 2.0)),)
        ),
    ]

    entries, index_map = transform_utils.build_annotation_render_cache_from_annotations(
        annotations
    )

    assert len(entries) == 2
    assert index_map == {"id:1": 0, "id:2": 1}
