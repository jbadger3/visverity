from __future__ import annotations

import numpy as np
from pycocotools import mask as coco_mask

from visverity.annotation.shared import transform_utils


def _sample_mask() -> np.ndarray:
    mask = np.zeros((8, 10), dtype=np.uint8)
    mask[2:6, 3:8] = 1
    return mask


def test_annotation_category_id_handles_common_types() -> None:
    assert transform_utils.annotation_category_id({"category_id": 7}) == 7
    assert transform_utils.annotation_category_id({"category_id": 7.9}) == 7
    assert transform_utils.annotation_category_id({"category_id": " 12 "}) == 12
    assert transform_utils.annotation_category_id({"category_id": True}) is None
    assert transform_utils.annotation_category_id({"category_id": "abc"}) is None


def test_annotation_bbox_validates_payload() -> None:
    assert transform_utils.annotation_bbox({"bbox": [1, 2, 3, 4]}) == (1.0, 2.0, 3.0, 4.0)
    assert transform_utils.annotation_bbox({"bbox": [1, 2, 3]}) is None
    assert transform_utils.annotation_bbox({"bbox": [1, 2, True, 4]}) is None


def test_polygon_segmentation_helpers() -> None:
    payload = {"segmentation": [[0, 0, 10, 0, 10, 10, 0, 10]]}

    polygons = transform_utils.annotation_segmentation_polygons(payload)
    center = transform_utils.annotation_segmentation_center(payload)

    assert polygons == [[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]]
    assert center == (5.0, 5.0)


def test_mask_array_to_coco_rle_round_trip() -> None:
    mask = _sample_mask()
    rle = transform_utils.mask_array_to_coco_rle(mask)

    assert rle["size"] == [8, 10]
    assert isinstance(rle["counts"], str)

    decoded = coco_mask.decode(rle)
    if decoded.ndim == 3:
        decoded = decoded[:, :, 0]
    assert np.array_equal(decoded.astype(np.uint8), mask)


def test_mask_projection_helpers_for_rle_payload() -> None:
    mask = _sample_mask()
    payload = {"segmentation": transform_utils.mask_array_to_coco_rle(mask)}

    mask_array = transform_utils.annotation_segmentation_mask_array(payload)
    cropped = transform_utils.annotation_segmentation_cropped_mask(payload)
    anchor = transform_utils.annotation_segmentation_mask_anchor(payload)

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
    assert transform_utils.annotation_mask_pixel_anchor(np.zeros((4, 4), dtype=np.uint8)) is None


def test_annotation_keypoints_anchor_uses_first_visible_keypoint() -> None:
    payload = {"keypoints": [1, 2, 0, 3, 4, 2, 9, 9, 2]}
    assert transform_utils.annotation_keypoints_anchor(payload) == (3.0, 4.0)


def test_geometry_polygon_area_and_bbox() -> None:
    square = [(0.0, 0.0), (3.0, 0.0), (3.0, 2.0), (0.0, 2.0)]

    assert transform_utils.polygon_area(square) == 6.0
    assert transform_utils.polygon_bbox([square]) == (0.0, 0.0, 3.0, 2.0)


def test_build_annotation_render_entry_for_bbox_annotation() -> None:
    annotation = {"id": 12, "category_id": 4, "bbox": [1, 2, 3, 4], "iscrowd": 0}
    entry = transform_utils.build_annotation_render_entry(annotation, 1)

    assert entry["annotation"] is annotation
    assert entry["annotation_key"] == "id:12"
    assert entry["annotation_id"] == "12"
    assert entry["category_id"] == 4
    assert entry["primary_modality"] == "Bounding Box"
    assert entry["bbox"] == (1.0, 2.0, 3.0, 4.0)


def test_build_annotation_render_cache_from_annotations_skips_non_dict() -> None:
    annotations = [
        {"id": 1, "bbox": [0, 0, 1, 1]},
        "skip",
        {"id": 2, "segmentation": [[0, 0, 2, 0, 2, 2]]},
    ]

    entries, index_map = transform_utils.build_annotation_render_cache_from_annotations(annotations)  # type: ignore[arg-type]

    assert len(entries) == 2
    assert index_map == {"id:1": 0, "id:2": 1}
