"""Pure conversion from external COCO annotation records to typed marks."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hotcoco import mask as coco_mask  # pyright: ignore[reportMissingModuleSource]

from visverity.annotation._codec_utils import (
    AnnotationCodecError,
    area,
    check_fields,
    integer,
    iscrowd,
    mapping,
    number,
    optional_bbox,
    rle_mask,
    rle_size,
)
from visverity.annotation.types import (
    Annotation,
    BBoxAnnotation,
    CaptionAnnotation,
    Keypoint,
    KeypointVisibility,
    KeypointsAnnotation,
    MaskAnnotation,
    Polygon,
    PolygonAnnotation,
    RLEMask,
)


def _coco_rle_mask(value: Mapping[str, Any]) -> RLEMask:
    counts = value.get("counts")
    if not isinstance(counts, list):
        return rle_mask(value)
    check_fields(
        value,
        allowed={"size", "counts"},
        required={"size", "counts"},
        context="RLE segmentation",
    )
    height, width = rle_size(value["size"])
    if not counts or any(
        isinstance(count, bool) or not isinstance(count, int) or count < 0
        for count in counts
    ):
        raise AnnotationCodecError(
            "Uncompressed RLE counts must be non-negative integers"
        )
    if sum(counts) != height * width:
        raise AnnotationCodecError("Uncompressed RLE counts do not match the mask size")
    try:
        encoded = coco_mask.frPyObjects(dict(value), height, width)
    except (OverflowError, TypeError, ValueError) as exc:
        raise AnnotationCodecError(f"Invalid uncompressed RLE: {exc}") from exc
    return rle_mask(encoded)


def _coco_common(payload: Mapping[str, Any], *, with_class: bool) -> dict[str, Any]:
    annotation_id = integer(payload.get("id"), "COCO id")
    image_id = integer(payload.get("image_id"), "COCO image_id")
    common: dict[str, Any] = {"id": annotation_id, "image_id": image_id}
    if with_class:
        common["class_id"] = integer(payload.get("category_id"), "COCO category_id")
    score = payload.get("score")
    if score is not None:
        common["score"] = number(score, "COCO score")
    return common


def annotation_from_coco(value: object) -> Annotation:
    """Convert one supported COCO annotation object to the app's typed model.

    Unknown COCO metadata is intentionally not retained. COCO image-class
    annotations are not defined by the standard annotation format.
    """
    payload = mapping(value, "COCO annotation")
    if "caption" in payload:
        if not isinstance(payload["caption"], str):
            raise AnnotationCodecError("COCO caption must be a string")
        return CaptionAnnotation(
            **_coco_common(payload, with_class=False), caption=payload["caption"]
        )

    common = _coco_common(payload, with_class=True)
    bbox = optional_bbox(payload.get("bbox"), "COCO bbox")
    annotation_area = area(payload.get("area"))
    crowd = iscrowd(payload.get("iscrowd", 0), coco=True)
    if "segmentation" in payload:
        segmentation = payload["segmentation"]
        if "keypoints" in payload:
            raise AnnotationCodecError(
                "COCO annotation cannot contain both segmentation and keypoints"
            )
        if isinstance(segmentation, Mapping):
            if bbox is None or annotation_area is None:
                raise AnnotationCodecError(
                    "COCO mask annotations require bbox and area"
                )
            return MaskAnnotation(
                **common,
                segmentation=_coco_rle_mask(mapping(segmentation, "segmentation")),
                bbox=bbox,
                area=annotation_area,
                iscrowd=crowd,
            )
        if isinstance(segmentation, list):
            if bbox is None or annotation_area is None:
                raise AnnotationCodecError(
                    "COCO polygon annotations require bbox and area"
                )
            polygons: list[Polygon] = []
            for index, raw in enumerate(segmentation):
                if not isinstance(raw, (list, tuple)) or len(raw) < 6 or len(raw) % 2:
                    raise AnnotationCodecError(
                        f"COCO segmentation[{index}] must be a flat even-length coordinate list"
                    )
                coordinates = [
                    number(item, f"COCO segmentation[{index}]") for item in raw
                ]
                polygons.append(
                    tuple(
                        (coordinates[i], coordinates[i + 1])
                        for i in range(0, len(coordinates), 2)
                    )
                )
            return PolygonAnnotation(
                **common,
                segmentation=tuple(polygons),
                bbox=bbox,
                area=annotation_area,
                iscrowd=crowd,
            )
        raise AnnotationCodecError(
            "COCO segmentation must be an RLE object or a polygon list"
        )

    if "keypoints" in payload:
        if bbox is None or annotation_area is None:
            raise AnnotationCodecError(
                "COCO keypoint annotations require bbox and area"
            )
        raw_keypoints = payload["keypoints"]
        if (
            not isinstance(raw_keypoints, list)
            or not raw_keypoints
            or len(raw_keypoints) % 3
        ):
            raise AnnotationCodecError(
                "COCO keypoints must be a non-empty flat list of (x, y, visibility) triples"
            )
        keypoints: list[Keypoint] = []
        for index in range(0, len(raw_keypoints), 3):
            x = number(raw_keypoints[index], f"COCO keypoints[{index}]")
            y = number(raw_keypoints[index + 1], f"COCO keypoints[{index + 1}]")
            visibility_value = integer(
                raw_keypoints[index + 2], f"COCO keypoints[{index + 2}]"
            )
            try:
                visibility = KeypointVisibility(visibility_value)
            except ValueError as exc:
                raise AnnotationCodecError(
                    "COCO keypoint visibility must be 0, 1, or 2"
                ) from exc
            if visibility == KeypointVisibility.NOT_LABELED:
                if x != 0 or y != 0:
                    raise AnnotationCodecError(
                        "COCO unlabeled keypoints must use (0, 0) coordinates"
                    )
                point = None
            else:
                point = (x, y)
            keypoints.append(Keypoint(point=point, visibility=visibility))
        num_keypoints = payload.get("num_keypoints")
        if num_keypoints is not None:
            expected = sum(
                keypoint.visibility != KeypointVisibility.NOT_LABELED
                for keypoint in keypoints
            )
            if integer(num_keypoints, "COCO num_keypoints") != expected:
                raise AnnotationCodecError(
                    "COCO num_keypoints does not match keypoint visibility values"
                )
        return KeypointsAnnotation(
            **common,
            keypoints=tuple(keypoints),
            bbox=bbox,
            area=annotation_area,
            iscrowd=crowd,
        )

    if bbox is None:
        raise AnnotationCodecError(
            "COCO object annotation must contain bbox, segmentation, or keypoints"
        )
    return BBoxAnnotation(**common, bbox=bbox, area=annotation_area, iscrowd=crowd)
