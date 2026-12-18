"""Validated codecs for native annotation JSON and external COCO records."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from visverity.annotation._codec_utils import (
    AnnotationCodecError,
    area as _area,
    bbox as _bbox,
    check_fields as _check_fields,
    integer as _integer,
    iscrowd as _iscrowd,
    mapping as _mapping,
    number as _number,
    optional_bbox as _optional_bbox,
    optional_number as _optional_number,
    rle_mask as _rle_mask,
)

from visverity.annotation.types import (
    Annotation,
    AnnotationOrigin,
    AnnotationType,
    BBoxAnnotation,
    CaptionAnnotation,
    ImageClassAnnotation,
    Keypoint,
    KeypointVisibility,
    KeypointsAnnotation,
    MaskAnnotation,
    ObjectAnnotation,
    Point,
    Polygon,
    PolygonAnnotation,
)


def _annotation_id(value: object, field: str = "id") -> int | str:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise AnnotationCodecError(f"{field} must be an integer or non-empty string")
    if isinstance(value, str) and not value.strip():
        raise AnnotationCodecError(f"{field} must not be empty")
    return value


def _point(value: object, field: str) -> Point:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise AnnotationCodecError(f"{field} must be a pair of (x, y) coordinates")
    return (_number(value[0], field), _number(value[1], field))


def _optional_class_id(value: object) -> int | None:
    return None if value is None else _integer(value, "class_id")


def _required_class_id(value: object) -> int:
    return _integer(value, "class_id")


def _polygons(value: object) -> tuple[Polygon, ...]:
    if not isinstance(value, (list, tuple)) or not value:
        raise AnnotationCodecError("segmentation must contain at least one polygon")
    polygons: list[Polygon] = []
    for index, raw_polygon in enumerate(value):
        if not isinstance(raw_polygon, (list, tuple)) or len(raw_polygon) < 3:
            raise AnnotationCodecError(
                f"segmentation[{index}] must contain at least three points"
            )
        polygons.append(
            tuple(_point(point, f"segmentation[{index}]") for point in raw_polygon)
        )
    return tuple(polygons)


def _keypoint(value: object, index: int) -> Keypoint:
    raw = _mapping(value, f"keypoints[{index}]")
    _check_fields(
        raw,
        allowed={"point", "visibility", "score"},
        required={"point"},
        context=f"keypoints[{index}]",
    )
    point = (
        None
        if raw["point"] is None
        else _point(raw["point"], f"keypoints[{index}].point")
    )
    visibility_value = raw.get("visibility")
    visibility: KeypointVisibility | None
    if visibility_value is None:
        visibility = None
    else:
        raw_visibility = _integer(visibility_value, f"keypoints[{index}].visibility")
        try:
            visibility = KeypointVisibility(raw_visibility)
        except ValueError as exc:
            raise AnnotationCodecError(
                f"keypoints[{index}].visibility must be 0, 1, or 2"
            ) from exc
    if point is None and visibility in (
        KeypointVisibility.LABELED_NOT_VISIBLE,
        KeypointVisibility.VISIBLE,
    ):
        raise AnnotationCodecError(
            f"keypoints[{index}] needs a point for visibility 1 or 2"
        )
    if point is not None and visibility == KeypointVisibility.NOT_LABELED:
        raise AnnotationCodecError(
            f"keypoints[{index}] cannot have a point when visibility is 0"
        )
    return Keypoint(
        point=point,
        visibility=visibility,
        score=_optional_number(raw.get("score"), f"keypoints[{index}].score"),
    )


def _common_from_json(value: Mapping[str, Any]) -> dict[str, Any]:
    annotation_id = _annotation_id(value["id"])
    image_id = value.get("image_id")
    if image_id is not None:
        image_id = _integer(image_id, "image_id")
    origin: AnnotationOrigin | None = None
    if value.get("origin") is not None:
        raw_origin = _mapping(value["origin"], "origin")
        _check_fields(
            raw_origin,
            allowed={"kind", "id", "version", "run_id"},
            required={"kind", "id"},
            context="origin",
        )
        kind = raw_origin["kind"]
        origin_id = raw_origin["id"]
        if not isinstance(kind, str) or not kind.strip():
            raise AnnotationCodecError("origin.kind must be a non-empty string")
        if not isinstance(origin_id, str) or not origin_id.strip():
            raise AnnotationCodecError("origin.id must be a non-empty string")
        version = raw_origin.get("version")
        run_id = raw_origin.get("run_id")
        if version is not None and not isinstance(version, str):
            raise AnnotationCodecError("origin.version must be a string or null")
        if run_id is not None and not isinstance(run_id, str):
            raise AnnotationCodecError("origin.run_id must be a string or null")
        origin = AnnotationOrigin(
            kind=kind, id=origin_id, version=version, run_id=run_id
        )
    source_type = value.get("source_type")
    if source_type is not None and not isinstance(source_type, str):
        raise AnnotationCodecError("source_type must be a string or null")
    return {
        "id": annotation_id,
        "image_id": image_id,
        "origin": origin,
        "score": _optional_number(value.get("score"), "score"),
        "source_type": source_type,
    }


def annotation_from_json(value: object) -> Annotation:
    """Decode one app-native annotation JSON object into a typed mark.

    Args:
        value: JSON-decoded annotation object with an ``annotation_type`` field.

    Returns:
        The matching immutable annotation subtype.

    Raises:
        AnnotationCodecError: If the value is malformed or contains unsupported fields.
    """
    payload = _mapping(value, "annotation")
    if "annotation_type" not in payload:
        raise AnnotationCodecError(
            "annotation is missing required field: annotation_type"
        )
    try:
        annotation_type = AnnotationType(payload["annotation_type"])
    except (ValueError, TypeError) as exc:
        raise AnnotationCodecError("annotation_type is not supported") from exc

    if "id" not in payload:
        raise AnnotationCodecError("annotation is missing required field: id")

    common_allowed = {
        "annotation_type",
        "id",
        "image_id",
        "origin",
        "score",
        "source_type",
    }
    common_required = {"annotation_type", "id"}
    common = _common_from_json(payload)
    if annotation_type in (
        AnnotationType.BBOX,
        AnnotationType.MASK,
        AnnotationType.POLYGON,
        AnnotationType.KEYPOINTS,
    ):
        common_allowed |= {"instance_id", "track_id"}
        for field in ("instance_id", "track_id"):
            if payload.get(field) is not None:
                common[field] = _annotation_id(payload[field], field)

    if annotation_type == AnnotationType.BBOX:
        _check_fields(
            payload,
            allowed=common_allowed | {"class_id", "bbox", "area", "iscrowd"},
            required=common_required | {"class_id", "bbox"},
            context="bbox annotation",
        )
        return BBoxAnnotation(
            **common,
            class_id=_required_class_id(payload["class_id"]),
            bbox=_bbox(payload["bbox"]),
            area=_area(payload.get("area")),
            iscrowd=_iscrowd(payload.get("iscrowd", False)),
        )
    if annotation_type == AnnotationType.MASK:
        _check_fields(
            payload,
            allowed=common_allowed
            | {"class_id", "segmentation", "bbox", "area", "iscrowd"},
            required=common_required | {"class_id", "segmentation"},
            context="mask annotation",
        )
        return MaskAnnotation(
            **common,
            class_id=_required_class_id(payload["class_id"]),
            segmentation=_rle_mask(payload["segmentation"]),
            bbox=_optional_bbox(payload.get("bbox")),
            area=_area(payload.get("area")),
            iscrowd=_iscrowd(payload.get("iscrowd", False)),
        )
    if annotation_type == AnnotationType.POLYGON:
        _check_fields(
            payload,
            allowed=common_allowed
            | {"class_id", "segmentation", "bbox", "area", "iscrowd"},
            required=common_required | {"class_id", "segmentation"},
            context="polygon annotation",
        )
        return PolygonAnnotation(
            **common,
            class_id=_required_class_id(payload["class_id"]),
            segmentation=_polygons(payload["segmentation"]),
            bbox=_optional_bbox(payload.get("bbox")),
            area=_area(payload.get("area")),
            iscrowd=_iscrowd(payload.get("iscrowd", False)),
        )
    if annotation_type == AnnotationType.KEYPOINTS:
        _check_fields(
            payload,
            allowed=common_allowed
            | {"class_id", "keypoints", "bbox", "area", "iscrowd"},
            required=common_required | {"class_id", "keypoints"},
            context="keypoints annotation",
        )
        raw_keypoints = payload["keypoints"]
        if not isinstance(raw_keypoints, (list, tuple)) or not raw_keypoints:
            raise AnnotationCodecError("keypoints must contain at least one keypoint")
        return KeypointsAnnotation(
            **common,
            class_id=_required_class_id(payload["class_id"]),
            keypoints=tuple(
                _keypoint(item, index) for index, item in enumerate(raw_keypoints)
            ),
            bbox=_optional_bbox(payload.get("bbox")),
            area=_area(payload.get("area")),
            iscrowd=_iscrowd(payload.get("iscrowd", False)),
        )
    if annotation_type == AnnotationType.CAPTION:
        _check_fields(
            payload,
            allowed=common_allowed | {"caption"},
            required=common_required | {"caption"},
            context="caption annotation",
        )
        caption = payload["caption"]
        if not isinstance(caption, str):
            raise AnnotationCodecError("caption must be a string")
        return CaptionAnnotation(**common, caption=caption)

    _check_fields(
        payload,
        allowed=common_allowed | {"class_id"},
        required=common_required | {"class_id"},
        context="image-class annotation",
    )
    return ImageClassAnnotation(
        **common, class_id=_required_class_id(payload["class_id"])
    )


def _origin_to_json(origin: AnnotationOrigin) -> dict[str, str]:
    result = {"kind": origin.kind, "id": origin.id}
    if origin.version is not None:
        result["version"] = origin.version
    if origin.run_id is not None:
        result["run_id"] = origin.run_id
    return result


def _keypoint_to_json(keypoint: Keypoint) -> dict[str, Any]:
    return {
        "point": list(keypoint.point) if keypoint.point is not None else None,
        "visibility": int(keypoint.visibility)
        if keypoint.visibility is not None
        else None,
        "score": keypoint.score,
    }


def annotation_to_json(annotation: Annotation) -> dict[str, Any]:
    """Encode a typed mark as one app-native JSON annotation object."""
    if type(annotation) is Annotation:
        raise AnnotationCodecError(
            "the base Annotation type cannot be serialized without a concrete subtype"
        )
    result: dict[str, Any] = {
        "annotation_type": annotation.annotation_type.value,
        "id": annotation.id,
    }
    if annotation.image_id is not None:
        result["image_id"] = annotation.image_id
    if annotation.origin is not None:
        result["origin"] = _origin_to_json(annotation.origin)
    if annotation.score is not None:
        result["score"] = annotation.score
    if annotation.source_type is not None:
        result["source_type"] = annotation.source_type
    if isinstance(annotation, ObjectAnnotation):
        if annotation.instance_id is not None:
            result["instance_id"] = _annotation_id(
                annotation.instance_id, "instance_id"
            )
        if annotation.track_id is not None:
            result["track_id"] = _annotation_id(annotation.track_id, "track_id")

    if isinstance(annotation, BBoxAnnotation):
        result.update(
            class_id=annotation.class_id,
            bbox=list(annotation.bbox),
            iscrowd=annotation.iscrowd,
        )
        if annotation.area is not None:
            result["area"] = annotation.area
    elif isinstance(annotation, MaskAnnotation):
        result.update(
            class_id=annotation.class_id,
            segmentation={
                "size": list(annotation.segmentation.size),
                "counts": annotation.segmentation.counts,
            },
            iscrowd=annotation.iscrowd,
        )
        if annotation.bbox is not None:
            result["bbox"] = list(annotation.bbox)
        if annotation.area is not None:
            result["area"] = annotation.area
    elif isinstance(annotation, PolygonAnnotation):
        result.update(
            class_id=annotation.class_id,
            segmentation=[
                [list(point) for point in polygon]
                for polygon in annotation.segmentation
            ],
            iscrowd=annotation.iscrowd,
        )
        if annotation.bbox is not None:
            result["bbox"] = list(annotation.bbox)
        if annotation.area is not None:
            result["area"] = annotation.area
    elif isinstance(annotation, KeypointsAnnotation):
        result.update(
            class_id=annotation.class_id,
            keypoints=[
                _keypoint_to_json(keypoint) for keypoint in annotation.keypoints
            ],
            iscrowd=annotation.iscrowd,
        )
        if annotation.bbox is not None:
            result["bbox"] = list(annotation.bbox)
        if annotation.area is not None:
            result["area"] = annotation.area
    elif isinstance(annotation, CaptionAnnotation):
        result["caption"] = annotation.caption
    elif isinstance(annotation, ImageClassAnnotation):
        result["class_id"] = annotation.class_id
    else:
        raise AnnotationCodecError(
            f"unsupported annotation subtype: {type(annotation).__name__}"
        )
    return result
