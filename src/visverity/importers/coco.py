from __future__ import annotations
import logging

import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any

import orjson
from PySide6.QtCore import Slot

from visverity.annotation.types import Annotation
from visverity.importers.base import (
    IMAGE_EXTENSIONS,
    ImportWorkerBase,
)
from visverity.importers.coco_annotations import annotation_from_coco
from visverity.projects.project import Project

_logger = logging.getLogger(__name__)


def _coco_import_result_payload(
    *,
    canceled: bool,
    imported_count: int,
    copied_count: int,
    missing_count: int,
    total_media: int,
    counts: dict[str, int],
    classes: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "kind": "coco",
        "canceled": canceled,
        "imported_count": imported_count,
        "copied_count": copied_count,
        "missing_count": missing_count,
        "total_media": total_media,
        "counts": counts,
        "classes": classes,
    }


def _copy_coco_image(job):
    image, source, destination = job
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        shutil.copy2(source, destination)
    return image, destination


class CocoImportWorker(ImportWorkerBase):
    def __init__(
        self,
        project_path: Path,
        coco_json_path: Path,
        images_root: Path,
    ) -> None:
        super().__init__()
        self._project_path = Path(project_path)
        self._coco_json_path = Path(coco_json_path)
        self._images_root = Path(images_root)
        self.published_media_paths: list[Path] = []

    @Slot()
    def run(self) -> None:
        try:
            with open(self._coco_json_path, "r", encoding="utf-8") as handle:
                coco_data = orjson.loads(handle.read())

            if not isinstance(coco_data, dict):
                self.failed.emit("COCO JSON must be a dictionary object.")
                return

            images = coco_data.get("images")
            annotations = coco_data.get("annotations", [])
            categories = coco_data.get("categories", [])

            if not isinstance(images, list) or not images:
                self.failed.emit("COCO JSON must include a non-empty images list.")
                return
            if not isinstance(annotations, list):
                self.failed.emit("COCO JSON annotations must be a list.")
                return
            if not isinstance(categories, list):
                self.failed.emit("COCO JSON categories must be a list.")
                return

            project = Project.open(self._project_path)
            copied_count = 0
            imported_count = 0
            missing_count = 0
            canceled = False

            # Nest copies under the selected images root's own name so imports
            # from different batches don't collide and stay easy to trace.
            import_root = project.media_dir / self._images_root.name
            resolved_import_root = import_root.resolve()
            jobs = []
            destinations = set()
            image_ids = set()
            for image in images:
                if not isinstance(image, dict):
                    continue
                image_id = image.get("id")
                file_name = image.get("file_name")
                if (
                    isinstance(image_id, bool)
                    or not isinstance(image_id, int)
                    or not isinstance(file_name, str)
                    or not file_name
                ):
                    continue
                name = Path(file_name)
                if name.suffix.lower() not in IMAGE_EXTENSIONS:
                    continue
                source = (self._images_root / name).resolve()
                destination = (import_root / name).resolve()
                if not destination.is_relative_to(resolved_import_root):
                    continue
                if destination in destinations or image_id in image_ids:
                    continue
                if not source.is_file():
                    missing_count += 1
                    continue
                destinations.add(destination)
                image_ids.add(image_id)
                jobs.append((image, source, destination))

            normalized_classes = [
                class_def for class_def in categories if isinstance(class_def, dict)
            ]
            # Hold the same mutation guard as interactive saves and archives.
            # Preflight every target before copying media or changing the index.
            with project.annotation_mutation():
                index = project.get_index()
                try:
                    for _, _, destination in jobs:
                        current = project.load_annotations_for_image(
                            destination, for_mutation=True
                        )
                        if not current.ok:
                            raise ValueError(current.error)

                    annotations_by_image_id: dict[int, list[Annotation]] = defaultdict(
                        list
                    )
                    for annotation in annotations:
                        if not isinstance(annotation, dict):
                            continue
                        image_id = annotation.get("image_id")
                        if isinstance(image_id, bool):
                            continue
                        if isinstance(image_id, float):
                            image_id = int(image_id)
                        if not isinstance(image_id, int) or image_id not in image_ids:
                            continue
                        converted = annotation_from_coco(
                            {
                                **annotation,
                                "id": len(annotations_by_image_id[image_id]) + 1,
                                "image_id": image_id,
                            }
                        )
                        annotations_by_image_id[image_id].append(converted)

                    existing_classes = index.list_classes()
                    imported_class_ids = {
                        int(class_def["id"]) for class_def in normalized_classes
                    }
                    available_class_ids = {
                        record.id for record in existing_classes
                    } | imported_class_ids
                    missing_class_ids = {
                        class_id
                        for image_annotations in annotations_by_image_id.values()
                        for annotation in image_annotations
                        if (class_id := getattr(annotation, "class_id", None))
                        is not None
                        and class_id not in available_class_ids
                    }
                    if missing_class_ids:
                        raise ValueError(
                            "COCO annotations reference missing classes: "
                            f"{sorted(missing_class_ids)}"
                        )
                    class_names = {
                        record.id: record.name for record in existing_classes
                    }
                    new_classes: dict[int, dict[str, Any]] = {}
                    for class_def in normalized_classes:
                        class_id = int(class_def["id"])
                        name = str(class_def.get("name") or f"Class {class_id}")
                        existing_name = class_names.get(class_id)
                        if existing_name is not None and existing_name != name:
                            raise ValueError(
                                f"COCO class ID conflict for {class_id}: incoming "
                                f"category {name!r} conflicts with the existing name "
                                f"{existing_name!r}. Assign a non-conflicting category "
                                "ID before importing."
                            )
                        if existing_name is None:
                            class_names[class_id] = name
                            new_classes[class_id] = class_def

                    with index.transaction():
                        for class_id, class_def in new_classes.items():
                            index.upsert_class(
                                class_id=class_id,
                                name=class_names[class_id],
                                color=class_def.get("color"),
                                metadata=class_def,
                            )
                    normalized_classes = [
                        record.to_dict() for record in existing_classes
                    ] + list(new_classes.values())
                    total = len(jobs)
                    for offset, job in enumerate(jobs, start=1):
                        if self._is_canceled():
                            canceled = True
                            break

                        image, destination = _copy_coco_image(job)
                        self.progress.emit(
                            offset, total, f"Processing COCO image {offset}/{total}"
                        )

                        image_id = image.get("id")
                        width = image.get("width")
                        height = image.get("height")
                        width_value = (
                            int(width)
                            if isinstance(width, (int, float))
                            and not isinstance(width, bool)
                            else None
                        )
                        height_value = (
                            int(height)
                            if isinstance(height, (int, float))
                            and not isinstance(height, bool)
                            else None
                        )

                        rel_path = str(destination.relative_to(project.path).as_posix())
                        copied_count += 1

                        media_id = index.upsert_media(
                            rel_path=rel_path,
                            width=width_value,
                            height=height_value,
                        )
                        result = project.save_media_annotations(
                            media_id, annotations_by_image_id.get(image_id, [])
                        )
                        if result.ok or result.published:
                            self.published_media_paths.append(destination)
                        if not result.ok:
                            raise ValueError(result.error)
                        published_media = index.get_media(media_id)
                        if published_media is None:
                            raise ValueError(f"Imported media disappeared: {media_id}")
                        object_count = published_media.object_count
                        index.set_annotation_state(
                            media_id,
                            status="done" if object_count else "unstarted",
                            has_annotations=object_count > 0,
                            object_count=object_count,
                        )
                        imported_count += 1

                    counts = index.counts_by_status()
                    total_media = index.total_media()
                finally:
                    index.close()

            self._complete_import(
                project,
                _coco_import_result_payload(
                    canceled=canceled,
                    imported_count=imported_count,
                    copied_count=copied_count,
                    missing_count=missing_count,
                    total_media=total_media,
                    counts=counts,
                    classes=normalized_classes,
                ),
            )
        except Exception as exc:
            _logger.exception("COCO import failed", extra={"fields": self.log_fields})
            self.failed.emit(f"COCO import failed:\n{exc}")
