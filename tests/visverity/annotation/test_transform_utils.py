from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import gc
import weakref

import numpy as np
import pytest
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


def test_mask_decode_reuses_uint8_buffer_and_normalizes_other_types(
    monkeypatch,
) -> None:
    mask = _sample_mask()
    annotation = MaskAnnotation(
        id=1, class_id=1, segmentation=transform_utils.mask_array_to_coco_rle(mask)
    )
    decoded = np.asfortranarray(mask)
    monkeypatch.setattr(transform_utils.coco_mask, "decode", lambda _payload: decoded)
    result = transform_utils.annotation_segmentation_mask_array(annotation)
    assert result is not None
    assert np.shares_memory(result, decoded)
    np.testing.assert_array_equal(result, mask)

    decoded = decoded.astype(np.int16)[:, :, None]
    normalized = transform_utils.annotation_segmentation_mask_array(annotation)
    assert normalized is not None
    assert normalized.dtype == np.uint8
    np.testing.assert_array_equal(normalized, mask)


def test_cropped_mask_owns_data_after_decoder_buffer_is_released(monkeypatch) -> None:
    mask = _sample_mask()
    annotation = MaskAnnotation(
        id=1, class_id=1, segmentation=transform_utils.mask_array_to_coco_rle(mask)
    )
    real_decode = coco_mask.decode
    references = []

    def record_decoder_buffer(payload):
        decoded = real_decode(payload)
        owner = decoded
        while isinstance(owner.base, np.ndarray):
            owner = owner.base
        references.append((weakref.ref(decoded), weakref.ref(owner)))
        return decoded

    monkeypatch.setattr(transform_utils.coco_mask, "decode", record_decoder_buffer)
    with ThreadPoolExecutor(max_workers=1) as executor:
        cropped = executor.submit(
            transform_utils.annotation_segmentation_cropped_mask, annotation
        ).result()
    gc.collect()

    assert cropped is not None
    assert len(references) == 1
    assert references[0][0]() is None
    assert references[0][1]() is None
    assert cropped[0].flags.owndata
    assert cropped[1] == (3.0, 2.0)
    np.testing.assert_array_equal(cropped[0], mask[2:6, 3:8])


@pytest.mark.parametrize(
    "bbox",
    [None, (3, 2, 5, 4), (4, 3, 1, 1), (0, 0, 10, 8), (3.5, 2, 4.5, 4)],
)
def test_mask_crop_uses_rle_bounds_when_bbox_is_missing_or_inaccurate(
    bbox, monkeypatch
) -> None:
    mask = _sample_mask()
    mask[3:5, 4:6] = 0
    annotation = MaskAnnotation(
        id=1,
        class_id=1,
        segmentation=transform_utils.mask_array_to_coco_rle(mask),
        bbox=bbox,
    )

    def unexpected_scan(*_args, **_kwargs):
        raise AssertionError("cropping should not scan the decoded mask")

    monkeypatch.setattr(transform_utils.np, "nonzero", unexpected_scan)
    cropped = transform_utils.annotation_segmentation_cropped_mask(annotation)
    assert cropped is not None
    assert cropped[1] == (3.0, 2.0)
    np.testing.assert_array_equal(cropped[0], mask[2:6, 3:8])


def test_mask_crop_handles_empty_and_boundary_masks() -> None:
    empty = np.zeros((8, 10), dtype=np.uint8)
    corner = empty.copy()
    corner[-1, -1] = 1
    empty_annotation = MaskAnnotation(
        id=1, class_id=1, segmentation=transform_utils.mask_array_to_coco_rle(empty)
    )
    corner_annotation = MaskAnnotation(
        id=2, class_id=1, segmentation=transform_utils.mask_array_to_coco_rle(corner)
    )

    assert (
        transform_utils.annotation_segmentation_cropped_mask(empty_annotation) is None
    )
    cropped = transform_utils.annotation_segmentation_cropped_mask(corner_annotation)
    assert cropped is not None
    assert cropped[1] == (9.0, 7.0)
    np.testing.assert_array_equal(cropped[0], np.ones((1, 1), dtype=np.uint8))


def test_mask_crop_falls_back_to_scan_if_rle_bounds_fail(monkeypatch, caplog) -> None:
    mask = _sample_mask()
    annotation = MaskAnnotation(
        id=1, class_id=1, segmentation=transform_utils.mask_array_to_coco_rle(mask)
    )

    def fail_bbox(*_args, **_kwargs):
        raise ValueError("invalid bbox")

    monkeypatch.setattr(transform_utils.coco_mask, "toBbox", fail_bbox)
    cropped = transform_utils.annotation_segmentation_cropped_mask(annotation)
    assert cropped is not None
    assert cropped[1] == (3.0, 2.0)
    np.testing.assert_array_equal(cropped[0], mask[2:6, 3:8])
    assert "scanning decoded mask" in caplog.text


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


def test_mask_cache_breakdown_is_aggregated_without_changing_results(
    monkeypatch, caplog
) -> None:
    import logging

    masks = [_sample_mask(), np.zeros((8, 10), dtype=np.uint8)]
    annotations = [
        MaskAnnotation(
            id=i, class_id=1, segmentation=transform_utils.mask_array_to_coco_rle(mask)
        )
        for i, mask in enumerate(masks, start=1)
    ]
    monkeypatch.delenv("VISVERITY_PERFORMANCE_TRACE", raising=False)
    original_clock = transform_utils.perf_counter_ns

    def unexpected_clock() -> int:
        raise AssertionError("disabled tracing must not time individual masks")

    monkeypatch.setattr(transform_utils, "perf_counter_ns", unexpected_clock)
    baseline, baseline_index = (
        transform_utils.build_annotation_render_cache_from_annotations(annotations)
    )
    monkeypatch.setattr(transform_utils, "perf_counter_ns", original_clock)
    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    traced, traced_index = (
        transform_utils.build_annotation_render_cache_from_annotations(annotations)
    )

    assert traced_index == baseline_index
    for before, after in zip(baseline, traced, strict=True):
        for key in before:
            if isinstance(before[key], np.ndarray):
                np.testing.assert_array_equal(before[key], after[key])
            else:
                assert before[key] == after[key]
    breakdown = [
        record.fields
        for record in caplog.records
        if record.fields["event"] == "annotation_cache.mask_breakdown"
    ]
    assert len(breakdown) == 1
    assert breakdown[0]["mask_count"] == 2
    assert breakdown[0]["decoded_mask_count"] == 2
    assert breakdown[0]["source_pixels"] == 160
    assert breakdown[0]["crop_pixels"] == 20
    for name in ("decode_ms", "bounds_crop_ms", "pixel_anchor_ms", "bbox_anchor_ms"):
        assert breakdown[0][name] >= 0
