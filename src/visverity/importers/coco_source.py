"""COCO JSON import source."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import orjson

from visverity.annotation.types import (
    Annotation,
    KeypointsAnnotation,
    MaskAnnotation,
    PolygonAnnotation,
)
from visverity.importers.coco_annotations import annotation_from_coco
from visverity.importers.source import ImportClass


class CocoSource:
    """Read COCO JSON and translate annotations without mutating source records."""

    def __init__(self, path: Path) -> None:
        dataset = orjson.loads(path.read_bytes())
        if not isinstance(dataset, dict):
            raise ValueError("COCO JSON must be a dictionary object.")
        images = dataset.get("images")
        annotations = dataset.get("annotations", [])
        categories = dataset.get("categories", [])
        if not isinstance(images, list) or not images:
            raise ValueError("COCO JSON must include a non-empty images list.")
        if not isinstance(annotations, list):
            raise ValueError("COCO JSON annotations must be a list.")
        if not isinstance(categories, list):
            raise ValueError("COCO JSON categories must be a list.")
        self._images: list[object] = images
        self._categories: list[object] = categories
        self._source_annotations: list[object] = annotations
        self._annotations: dict[int, list[dict[str, Any]]] = defaultdict(list)

    def prepare_annotations(self, image_ids: set[int]) -> None:
        """Group annotation references for matched images in source order."""
        self._annotations.clear()
        for offset, annotation in enumerate(self._source_annotations):
            if not isinstance(annotation, dict):
                raise ValueError(
                    f"COCO annotation at index {offset} must be an object."
                )
            image_id = annotation.get("image_id")
            if isinstance(image_id, bool) or not isinstance(image_id, int):
                raise ValueError(
                    f"COCO annotation at index {offset} must have an integer image_id."
                )
            if image_id in image_ids:
                self._annotations[image_id].append(annotation)

    @property
    def images(self) -> Sequence[object]:
        return self._images

    @property
    def classes(self) -> Sequence[ImportClass]:
        classes: list[ImportClass] = []
        for category in self._categories:
            if not isinstance(category, dict):
                raise ValueError("Each COCO category must be an object.")
            category_id = category.get("id")
            name = category.get("name")
            if isinstance(category_id, bool) or not isinstance(category_id, int):
                raise ValueError("Each COCO category must have an integer ID.")
            if not isinstance(name, str) or not name:
                raise ValueError(f"COCO category {category_id} must have a name.")
            color = category.get("color")
            if color is not None and not isinstance(color, str):
                raise ValueError(f"Invalid color for COCO category: {name}")
            classes.append(
                ImportClass(
                    source_id=category_id,
                    name=name,
                    color=color,
                    metadata=category,
                )
            )
        return classes

    def annotations_for_image(
        self,
        source_image_id: Hashable,
        project_image_id: int,
        class_ids: Mapping[int, int],
    ) -> Iterable[Annotation]:
        if isinstance(source_image_id, bool) or not isinstance(source_image_id, int):
            raise ValueError("COCO image ID must be an integer.")
        next_id = 1
        for annotation in self._annotations.get(source_image_id, ()):
            remapped: dict[str, Any] = {
                **annotation,
                "id": next_id,
                "image_id": project_image_id,
            }
            if "caption" not in remapped:
                category_id = remapped.get("category_id")
                if (
                    category_id is None
                    or isinstance(category_id, bool)
                    or category_id not in class_ids
                ):
                    raise ValueError(f"Unknown COCO category ID: {category_id}")
                remapped["category_id"] = class_ids[category_id]
                if remapped.get("segmentation") == []:
                    del remapped["segmentation"]
                if "segmentation" in remapped and "keypoints" in remapped:
                    segmentation_record = dict(remapped)
                    del segmentation_record["keypoints"]
                    segmentation_annotation = annotation_from_coco(segmentation_record)
                    if not isinstance(
                        segmentation_annotation, (MaskAnnotation, PolygonAnnotation)
                    ):
                        raise TypeError("Expected a COCO segmentation annotation")
                    keypoints_record = dict(remapped)
                    del keypoints_record["segmentation"]
                    keypoints_record["id"] = next_id + 1
                    keypoints_annotation = annotation_from_coco(keypoints_record)
                    if not isinstance(keypoints_annotation, KeypointsAnnotation):
                        raise TypeError("Expected a COCO keypoints annotation")
                    yield replace(segmentation_annotation, instance_id=next_id)
                    yield replace(keypoints_annotation, instance_id=next_id)
                    next_id += 2
                    continue
            yield annotation_from_coco(remapped)
            next_id += 1
