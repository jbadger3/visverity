from __future__ import annotations

from typing import Any


def get_annotation_modalities(annotation: dict[str, Any]) -> list[str]:
    """Return a single primary modality for a COCO annotation.

    Annotation payloads can contain both segmentation/keypoints and a bbox fallback.
    To keep UI logic simple and stable, we expose exactly one modality per annotation.
    """
    modality = annotation_primary_modality(annotation)
    if modality is None:
        return []
    return [modality]


def annotation_primary_modality(annotation: dict[str, Any]) -> str | None:
    segmentation = annotation.get("segmentation")
    if isinstance(segmentation, dict) and segmentation.get("counts") is not None:
        return "Segmentation (mask)"
    if isinstance(segmentation, list) and segmentation:
        return "Segmentation (polygon)"

    keypoints = annotation.get("keypoints")
    if isinstance(keypoints, list) and keypoints:
        return "Keypoints"

    bbox = annotation.get("bbox")
    if isinstance(bbox, list) and len(bbox) == 4:
        return "Bounding Box"

    caption = annotation.get("caption")
    if isinstance(caption, str) and caption.strip():
        return "Caption"

    if annotation.get("iscrowd"):
        return "Crowd Mask"

    return None


def _annotation_type(payload: dict[str, Any]) -> str:
    modality = annotation_primary_modality(payload)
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


def _annotation_display_modality(payload: dict[str, Any]) -> str | None:
    return annotation_primary_modality(payload)


def _annotation_is_visible_by_modalities(
    payload: dict[str, Any],
    modality_visibility: dict[str, bool],
) -> bool:
    modality = annotation_primary_modality(payload)
    if modality is None:
        return True
    return modality_visibility.get(modality, True)
