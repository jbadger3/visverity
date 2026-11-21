from __future__ import annotations

from visverity.annotation.types import (
    Annotation,
    BBoxAnnotation,
    CaptionAnnotation,
    KeypointsAnnotation,
    MaskAnnotation,
    PolygonAnnotation,
)


def get_annotation_modalities(annotation: Annotation) -> list[str]:
    """Return the primary modality for a typed annotation.

    Segmentation and keypoint annotations may also carry an enclosing bbox. Their
    concrete annotation type remains the primary modality.
    """
    modality = annotation_primary_modality(annotation)
    if modality is None:
        return []
    return [modality]


def annotation_primary_modality(annotation: Annotation) -> str | None:
    if isinstance(annotation, MaskAnnotation):
        return "Segmentation (mask)"
    if isinstance(annotation, PolygonAnnotation):
        return "Segmentation (polygon)"
    if isinstance(annotation, KeypointsAnnotation):
        return "Keypoints"
    if isinstance(annotation, BBoxAnnotation):
        return "Bounding Box"
    if isinstance(annotation, CaptionAnnotation) and annotation.caption.strip():
        return "Caption"
    return None


def _annotation_type(annotation: Annotation) -> str:
    modality = annotation_primary_modality(annotation)
    if modality == "Segmentation (mask)":
        return "segmentation (mask)"
    if modality == "Segmentation (polygon)":
        return "segmentation (poly)"
    if modality == "Keypoints":
        return "keypoints"
    if modality == "Bounding Box":
        return "bbox"
    if modality == "Caption":
        return "caption"
    if modality == "Crowd Mask":
        return "crowd_mask"
    return "unknown"


def _annotation_display_modality(annotation: Annotation) -> str | None:
    return annotation_primary_modality(annotation)


def _annotation_is_visible_by_modalities(
    annotation: Annotation,
    modality_visibility: dict[str, bool],
) -> bool:
    modality = annotation_primary_modality(annotation)
    if modality is None:
        return True
    return modality_visibility.get(modality, True)
