from __future__ import annotations
import logging

import shutil
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import orjson
from PySide6.QtCore import Slot

from visverity.annotation.codecs import annotation_to_json
from visverity.importers.base import (
    IMAGE_EXTENSIONS,
    ImportWorkerBase,
    parallel_import_map,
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


def _write_coco_annotations(job) -> None:
    path, annotations = job
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        for new_id, annotation in enumerate(annotations, start=1):
            typed_annotation = annotation_from_coco({**annotation, "id": new_id})
            handle.write(orjson.dumps(annotation_to_json(typed_annotation)) + b"\n")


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

            annotation_counts_by_image: dict[int, int] = defaultdict(int)
            class_counts_by_image: dict[int, Counter[int]] = defaultdict(Counter)
            for annotation in annotations:
                if isinstance(annotation, dict):
                    image_id = annotation.get("image_id")
                    if isinstance(image_id, int):
                        annotation_counts_by_image[image_id] += 1
                        class_id = annotation.get("category_id")
                        if isinstance(class_id, int) and not isinstance(class_id, bool):
                            class_counts_by_image[image_id][class_id] += 1

            index = project.get_index()
            # Nest copies under the selected images root's own name so imports
            # from different batches don't collide and stay easy to trace.
            import_root = project.media_dir / self._images_root.name
            resolved_import_root = import_root.resolve()
            import_root.mkdir(parents=True, exist_ok=True)

            annotation_file_by_image_id: dict[int, Path] = {}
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
            try:
                with index.transaction():
                    index.replace_classes(normalized_classes)
                    total = len(jobs)
                    for offset, (image, destination) in enumerate(
                        parallel_import_map(_copy_coco_image, jobs), start=1
                    ):
                        if self._is_canceled():
                            canceled = True
                            break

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
                        indexed_image_path = str(destination)
                        copied_count += 1

                        object_count = annotation_counts_by_image.get(image_id, 0)
                        status = "done" if object_count > 0 else "unstarted"

                        media_id = index.upsert_media(
                            rel_path=rel_path,
                            width=width_value,
                            height=height_value,
                        )
                        index.replace_media_class_counts(
                            media_id,
                            class_counts_by_image.get(image_id, {}),
                            object_count=object_count,
                        )
                        index.set_annotation_state(
                            media_id,
                            status=status,
                            has_annotations=object_count > 0,
                            object_count=object_count,
                        )
                        annotation_file_by_image_id[image_id] = (
                            project.annotation_path_for_image(Path(indexed_image_path))
                        )
                        imported_count += 1

                annotations_by_image_id: dict[int, list[dict[str, Any]]] = defaultdict(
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
                    if not isinstance(image_id, int):
                        continue
                    if image_id not in annotation_file_by_image_id:
                        continue
                    annotations_by_image_id[image_id].append(annotation)

                project.annotations_dir.mkdir(exist_ok=True)
                write_total = len(annotation_file_by_image_id)
                writes = [
                    (path, annotations_by_image_id.get(image_id, []))
                    for image_id, path in annotation_file_by_image_id.items()
                ]
                for offset, _ in enumerate(
                    parallel_import_map(_write_coco_annotations, writes), start=1
                ):
                    if self._is_canceled():
                        canceled = True
                        break
                    self.progress.emit(
                        offset,
                        write_total,
                        f"Writing annotations {offset}/{write_total}",
                    )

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
