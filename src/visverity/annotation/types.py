"""Data-only annotation types shared across application layers.

Coordinate values use the source image's pixel coordinate system. The origin is
``(0, 0)`` at the top-left corner. Bounding boxes use COCO ``[x, y, w, h]``
ordering: ``x`` and ``y`` identify the top-left corner, while ``w`` and ``h``
are width and height.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import ClassVar, TypeAlias


class AnnotationType(StrEnum):
    """Canonical type discriminator for annotation marks.

    Attributes:
        BBOX: Axis-aligned bounding box annotation.
        MASK: COCO run-length encoded segmentation mask.
        POLYGON: One or more flat-coordinate segmentation polygons.
        KEYPOINTS: Ordered keypoint locations with optional visibility and scores.
        CAPTION: Image-level natural-language text.
        IMAGE_CLASS: Image-level classification label.
    """

    BBOX = "bbox"
    MASK = "mask"
    POLYGON = "polygon"
    KEYPOINTS = "keypoints"
    CAPTION = "caption"
    IMAGE_CLASS = "image_class"


# Image coordinates are pixel values relative to the source image's top-left origin.
BBox: TypeAlias = tuple[float, float, float, float]
"""A bounding box in ``(x, y, w, h)`` form.

``x`` and ``y`` are the top-left corner. ``w`` and ``h`` are the box width and
height. The coordinate system is not normalized.
"""

Point: TypeAlias = tuple[float, float]
"""An image-space point in ``(x, y)`` form."""

Polygon: TypeAlias = tuple[Point, ...]
"""A polygon represented by an ordered tuple of ``(x, y)`` points."""


class KeypointVisibility(IntEnum):
    """COCO visibility annotation for one keypoint."""

    NOT_LABELED = 0
    LABELED_NOT_VISIBLE = 1
    VISIBLE = 2


@dataclass(frozen=True, slots=True)
class Keypoint:
    """One keypoint location with optional annotation and prediction metadata.

    Attributes:
        point: Image-space ``(x, y)`` pixel coordinate, or ``None`` when no
            coordinate is available.
        visibility: Optional COCO visibility label. ``None`` means the source
            did not provide visibility; values 0, 1, and 2 mean not labeled,
            labeled but not visible, and labeled and visible, respectively.
        score: Optional model confidence for this keypoint. This is independent
            of visibility and is not part of the COCO keypoint triple.
    """

    point: Point | None
    visibility: KeypointVisibility | None = None
    score: float | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AnnotationOrigin:
    """Identifies the original source that created an annotation.

    This describes creation provenance and should remain unchanged when the
    annotation is later edited. Subsequent edit history is tracked separately.

    Attributes:
        kind: Source category, such as ``"model"``, ``"human"``,
            ``"import"``, or ``"manual"``.
        id: Stable identifier for the source, such as a model ID or annotator
            ID. It identifies the source, not the annotation itself.
        version: Optional model or source version, such as a model variant.
        run_id: Optional inference or processing run identifier.
    """

    kind: str
    id: str
    version: str | None = None
    run_id: str | None = None


@dataclass(frozen=True, slots=True)
class RLEMask:
    """COCO run-length encoded segmentation mask.

    Attributes:
        size: Mask dimensions in ``(height, width)`` order.
        counts: COCO compressed RLE counts as a string. Bytes are decoded to
            text at the JSONL and adapter boundaries.
    """

    size: tuple[int, int]
    counts: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Annotation:
    """Common metadata for an annotation mark.

    Attributes:
        id: Required stable app or dataset identifier. Integer and string IDs
            are supported.
        image_id: Optional identifier of the image containing the mark.
        origin: Optional information about how the mark was originally created.
        score: Optional confidence or prediction score.
        source_type: Optional adapter or producer identifier.
        annotation_type: Canonical annotation type discriminator implemented by
            concrete subclasses.
    """

    id: int | str
    image_id: int | None = None
    origin: AnnotationOrigin | None = None
    score: float | None = None
    source_type: str | None = None
    annotation_type: ClassVar[AnnotationType]


@dataclass(frozen=True, slots=True, kw_only=True)
class ObjectAnnotation(Annotation):
    """Common identity metadata for annotations describing objects.

    Attributes:
        instance_id: Optional identifier shared by annotations of the same
            object within an image.
        track_id: Optional identifier used to track an object across video
            frames.
    """

    instance_id: int | str | None = None
    track_id: int | str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class BBoxAnnotation(ObjectAnnotation):
    """Axis-aligned bounding box object annotation.

    Attributes:
        class_id: Required identifier of the assigned app class.
        bbox: Box coordinates in ``(x, y, w, h)`` image-space form.
        area: Optional box area. When derived from ``bbox``, it is ``w * h``.
        iscrowd: Whether the COCO-style object mark represents a crowd region.
    """

    class_id: int
    bbox: BBox
    area: float | None = None
    iscrowd: bool = False
    annotation_type: ClassVar[AnnotationType] = AnnotationType.BBOX


@dataclass(frozen=True, slots=True, kw_only=True)
class MaskAnnotation(ObjectAnnotation):
    """COCO run-length encoded object mask annotation.

    Attributes:
        class_id: Required identifier of the assigned app class.
        segmentation: Typed COCO RLE mask in ``(height, width)`` format.
        bbox: Optional fallback extent in ``(x, y, w, h)`` image-space form.
        area: Optional mask area in pixels.
        iscrowd: Whether the COCO-style object mark represents a crowd region.
    """

    class_id: int
    segmentation: RLEMask
    bbox: BBox | None = None
    area: float | None = None
    iscrowd: bool = False
    annotation_type: ClassVar[AnnotationType] = AnnotationType.MASK


@dataclass(frozen=True, slots=True, kw_only=True)
class PolygonAnnotation(ObjectAnnotation):
    """One or more polygon object-segmentation annotations.

    Attributes:
        class_id: Required identifier of the assigned app class.
        segmentation: Outer tuple of polygons. Each polygon is an ordered tuple of
            ``(x, y)`` image-space points.
        bbox: Optional fallback extent in ``(x, y, w, h)`` image-space form.
        area: Optional polygon area in image-space square pixels.
        iscrowd: Whether the COCO-style object mark represents a crowd region.
    """

    class_id: int
    segmentation: tuple[Polygon, ...]
    bbox: BBox | None = None
    area: float | None = None
    iscrowd: bool = False
    annotation_type: ClassVar[AnnotationType] = AnnotationType.POLYGON


@dataclass(frozen=True, slots=True, kw_only=True)
class KeypointsAnnotation(ObjectAnnotation):
    """Ordered object keypoints with optional COCO visibility and model scores.

    Attributes:
        class_id: Required identifier of the assigned app class.
        keypoints: Ordered tuple of per-point values. The point order follows
            the keypoint schema for the assigned class.
        bbox: Optional enclosing object extent in ``(x, y, w, h)`` image-space
            form.
        area: Optional object area in image-space square pixels.
        iscrowd: Whether the COCO-style object mark represents a crowd region.
    """

    class_id: int
    keypoints: tuple[Keypoint, ...]
    bbox: BBox | None = None
    area: float | None = None
    iscrowd: bool = False
    annotation_type: ClassVar[AnnotationType] = AnnotationType.KEYPOINTS


@dataclass(frozen=True, slots=True, kw_only=True)
class CaptionAnnotation(Annotation):
    """Image-level natural-language caption annotation.

    Attributes:
        caption: Caption text. It is not spatial and does not carry a class ID.
    """

    caption: str
    annotation_type: ClassVar[AnnotationType] = AnnotationType.CAPTION


@dataclass(frozen=True, slots=True, kw_only=True)
class ImageClassAnnotation(Annotation):
    """Image-level classification label annotation.

    Attributes:
        class_id: Required identifier of the class assigned to the whole image.
    """

    class_id: int
    annotation_type: ClassVar[AnnotationType] = AnnotationType.IMAGE_CLASS


def annotation_count_key(annotation: Annotation) -> tuple[str, int]:
    """Return the representation and class ID used to count an annotation.

    Captions are classless and use the reserved class ID -1.
    """
    if isinstance(annotation, CaptionAnnotation):
        return annotation.annotation_type.value, -1
    if isinstance(
        annotation,
        (
            BBoxAnnotation,
            MaskAnnotation,
            PolygonAnnotation,
            KeypointsAnnotation,
            ImageClassAnnotation,
        ),
    ):
        return annotation.annotation_type.value, annotation.class_id
    raise TypeError(f"Unsupported annotation type: {type(annotation).__name__}")
