"""Pure conversion from typed annotations to external COCO records."""

from __future__ import annotations

from typing import Any

from hotcoco import mask as coco_mask

from visverity.annotation._codec_utils import (
    AnnotationCodecError,
    bbox,
    integer,
    number,
)
from visverity.annotation.types import (
    Annotation,
    BBox,
    BBoxAnnotation,
    CaptionAnnotation,
    ImageClassAnnotation,
    KeypointVisibility,
    KeypointsAnnotation,
    MaskAnnotation,
    Polygon,
    PolygonAnnotation,
)


def _coco_id(value: int | str, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AnnotationCodecError(
            f"COCO {field} must be an integer; received {value!r}"
        )
    return value


def _polygon_bbox(polygons: tuple[Polygon, ...]) -> BBox:
    points = [point for polygon in polygons for point in polygon]
    if not points:
        raise AnnotationCodecError("cannot derive bbox from empty polygons")
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    return (min_x, min_y, max_x - min_x, max_y - min_y)


def _polygon_area(polygons: tuple[Polygon, ...]) -> float:
    area = 0.0
    for polygon in polygons:
        area += (
            abs(
                sum(
                    polygon[index][0] * polygon[(index + 1) % len(polygon)][1]
                    - polygon[(index + 1) % len(polygon)][0] * polygon[index][1]
                    for index in range(len(polygon))
                )
            )
            / 2.0
        )
    return area


def _bbox_area(value: BBox) -> float:
    return value[2] * value[3]


def _base_to_coco(annotation: Annotation, *, with_class: bool) -> dict[str, Any]:
    if annotation.image_id is None:
        raise AnnotationCodecError("COCO export requires image_id")
    result: dict[str, Any] = {
        "id": _coco_id(annotation.id, "id"),
        "image_id": integer(annotation.image_id, "image_id"),
    }
    if with_class:
        result["category_id"] = integer(getattr(annotation, "class_id"), "class_id")
    if annotation.score is not None:
        result["score"] = number(annotation.score, "score")
    return result


def annotation_to_coco_box(
    annotation: BBoxAnnotation | MaskAnnotation | PolygonAnnotation,
) -> dict[str, Any]:
    """Export a box from a box or segmentation record."""
    annotation_bbox = annotation.bbox
    if annotation_bbox is None and isinstance(annotation, MaskAnnotation):
        try:
            annotation_bbox = tuple(
                float(value)
                for value in coco_mask.toBbox(  # type: ignore
                    {
                        "size": list(annotation.segmentation.size),
                        "counts": annotation.segmentation.counts,
                    }
                )
            )
        except Exception as exc:
            raise AnnotationCodecError(
                "mask RLE could not be decoded for COCO box export"
            ) from exc
    if annotation_bbox is None and isinstance(annotation, PolygonAnnotation):
        annotation_bbox = _polygon_bbox(annotation.segmentation)
    if annotation_bbox is None:
        raise AnnotationCodecError("COCO box export requires a bounding box")
    resolved_bbox = bbox(annotation_bbox)
    return {
        **_base_to_coco(annotation, with_class=True),
        "bbox": list(resolved_bbox),
        "area": _bbox_area(resolved_bbox),
        "iscrowd": int(annotation.iscrowd),
    }


def annotation_to_coco(annotation: Annotation) -> dict[str, Any]:
    """Convert a supported typed annotation to a COCO annotation object.

    App-only provenance and ``source_type`` are not part of COCO records.
    Per-keypoint confidence scores cannot be represented by standard COCO and
    therefore cause an error rather than being silently dropped.
    """
    if isinstance(annotation, CaptionAnnotation):
        return {
            **_base_to_coco(annotation, with_class=False),
            "caption": annotation.caption,
        }
    if isinstance(annotation, ImageClassAnnotation):
        raise AnnotationCodecError(
            "COCO standard annotations have no image-class record type"
        )

    result = _base_to_coco(annotation, with_class=True)
    if isinstance(annotation, BBoxAnnotation):
        annotation_bbox = bbox(annotation.bbox)
        result.update(
            bbox=list(annotation_bbox),
            area=annotation.area
            if annotation.area is not None
            else _bbox_area(annotation_bbox),
            iscrowd=int(annotation.iscrowd),
        )
        return result
    if isinstance(annotation, MaskAnnotation):
        segmentation = {
            "size": list(annotation.segmentation.size),
            "counts": annotation.segmentation.counts,
        }
        try:
            annotation_bbox = annotation.bbox or tuple(
                float(value)
                for value in coco_mask.toBbox(segmentation)  # type: ignore
            )
            annotation_area = (
                annotation.area
                if annotation.area is not None
                else float(coco_mask.area(segmentation))  # type: ignore
            )
        except Exception as exc:
            raise AnnotationCodecError(
                "mask RLE could not be decoded for COCO export"
            ) from exc
        result.update(
            segmentation=segmentation,
            bbox=list(bbox(annotation_bbox)),
            area=number(annotation_area, "area"),
            iscrowd=int(annotation.iscrowd),
        )
        return result
    if isinstance(annotation, PolygonAnnotation):
        annotation_bbox = annotation.bbox or _polygon_bbox(annotation.segmentation)
        annotation_area = (
            annotation.area
            if annotation.area is not None
            else _polygon_area(annotation.segmentation)
        )
        result.update(
            segmentation=[
                [coordinate for point in polygon for coordinate in point]
                for polygon in annotation.segmentation
            ],
            bbox=list(bbox(annotation_bbox)),
            area=number(annotation_area, "area"),
            iscrowd=int(annotation.iscrowd),
        )
        return result
    if isinstance(annotation, KeypointsAnnotation):
        if annotation.bbox is None or annotation.area is None:
            raise AnnotationCodecError("COCO keypoint export requires bbox and area")
        flat_keypoints: list[int | float] = []
        num_keypoints = 0
        for index, keypoint in enumerate(annotation.keypoints):
            if keypoint.score is not None:
                raise AnnotationCodecError(
                    f"COCO cannot represent keypoints[{index}].score"
                )
            if keypoint.visibility is None:
                raise AnnotationCodecError(
                    f"COCO export requires keypoints[{index}].visibility"
                )
            if keypoint.visibility == KeypointVisibility.NOT_LABELED:
                if keypoint.point is not None:
                    raise AnnotationCodecError(
                        f"keypoints[{index}] with visibility 0 must have no point"
                    )
                flat_keypoints.extend((0, 0, int(keypoint.visibility)))
            else:
                if keypoint.point is None:
                    raise AnnotationCodecError(
                        f"keypoints[{index}] with visibility 1 or 2 must have a point"
                    )
                flat_keypoints.extend((*keypoint.point, int(keypoint.visibility)))
                num_keypoints += 1
        result.update(
            keypoints=flat_keypoints,
            num_keypoints=num_keypoints,
            bbox=list(bbox(annotation.bbox)),
            area=number(annotation.area, "area"),
            iscrowd=int(annotation.iscrowd),
        )
        return result
    raise AnnotationCodecError(
        f"unsupported annotation subtype: {type(annotation).__name__}"
    )
