from __future__ import annotations

import logging
import os
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from uuid import uuid4

import orjson
from PySide6.QtCore import Slot

from visverity.annotation.codecs import annotation_to_json
from visverity.annotation.types import annotation_count_key
from visverity.importers.base import (
    IMAGE_EXTENSIONS,
    DatasetSplit,
    ImportWorkerBase,
    importing_batch,
    portable_import_path,
)
from visverity.importers.coco_annotations import annotation_from_coco
from visverity.projects.media_paths import media_relative_path
from visverity.projects.project import Project
from visverity.projects.project_index import ProjectIndex

_logger = logging.getLogger(__name__)


def _merge_categories(index: ProjectIndex, categories: list[Any]) -> dict[int, int]:
    existing = index.list_classes()
    by_name = {record.name: record for record in existing}
    if len(by_name) != len(existing):
        raise ValueError("Project contains ambiguous duplicate class names.")
    used_ids = {record.id for record in existing}
    mapping: dict[int, int] = {}
    seen_names: set[str] = set()
    for category in categories:
        if not isinstance(category, dict):
            raise ValueError("Each COCO category must be an object.")
        category_id = category.get("id")
        name = category.get("name")
        if isinstance(category_id, bool) or not isinstance(category_id, int):
            raise ValueError("Each COCO category must have an integer ID.")
        if not isinstance(name, str) or not name:
            raise ValueError(f"COCO category {category_id} must have a name.")
        if category_id in mapping or name in seen_names:
            raise ValueError(f"Duplicate COCO category ID or name: {name}")
        seen_names.add(name)
        match = by_name.get(name)
        if match is not None:
            if match.is_archived:
                raise ValueError(f"COCO category matches an archived class: {name}")
            mapping[category_id] = match.id
            continue
        class_id = category_id
        if class_id in used_ids:
            class_id = max(used_ids, default=0) + 1
        color = category.get("color")
        if color is not None and not isinstance(color, str):
            raise ValueError(f"Invalid color for COCO category: {name}")
        index.insert_imported_class(
            class_id=class_id, name=name, color=color, metadata=category
        )
        used_ids.add(class_id)
        mapping[category_id] = class_id
    return mapping


class CocoImportWorker(ImportWorkerBase):
    def __init__(
        self,
        project: Project,
        coco_json_path: Path,
        images_root: Path,
        *,
        split_root: Path | None = None,
        copy_media: bool = False,
        split: DatasetSplit | None = None,
    ) -> None:
        super().__init__(project)
        self._coco_json_path = Path(coco_json_path)
        self._images_root = Path(images_root)
        self._split_root = (
            Path(split_root) if split_root is not None else self._images_root
        )
        self._copy_media = copy_media
        self._split = split

    @Slot()
    def run(self) -> None:
        try:
            project = self.project
            project.require_editable()
            coco_data = orjson.loads(self._coco_json_path.read_bytes())
            if not isinstance(coco_data, dict):
                raise ValueError("COCO JSON must be a dictionary object.")
            images = coco_data.get("images")
            annotations = coco_data.get("annotations", [])
            categories = coco_data.get("categories", [])
            if not isinstance(images, list) or not images:
                raise ValueError("COCO JSON must include a non-empty images list.")
            if not isinstance(annotations, list):
                raise ValueError("COCO JSON annotations must be a list.")
            if not isinstance(categories, list):
                raise ValueError("COCO JSON categories must be a list.")

            split_root = Path(os.path.abspath(self._split_root))
            images_root = Path(os.path.abspath(self._images_root))
            if (
                not split_root.is_dir()
                or not split_root.name
                or not images_root.is_dir()
                or not images_root.is_relative_to(split_root)
                or not images_root.resolve().is_relative_to(split_root.resolve())
            ):
                raise ValueError(
                    "The COCO image root must be inside the selected split folder."
                )

            candidates_by_name: dict[str, list[Path]] = defaultdict(list)
            for candidate in images_root.rglob("*"):
                if candidate.suffix.lower() in IMAGE_EXTENSIONS and candidate.is_file():
                    candidates_by_name[candidate.name].append(candidate)

            jobs: list[tuple[dict[str, Any], Path, str]] = []
            image_ids: set[int] = set()
            missing_count = 0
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
                name = media_relative_path(file_name)
                if name.suffix.lower() not in IMAGE_EXTENSIONS:
                    continue
                anchored_paths = {
                    name.parts[position + 1 :]
                    for position, part in enumerate(name.parts[:-1])
                    if part == images_root.name
                }
                matches = [
                    candidate
                    for candidate in candidates_by_name.get(name.name, [])
                    if (
                        candidate.relative_to(images_root).parts[-len(name.parts) :]
                        == name.parts
                        or candidate.relative_to(images_root).parts in anchored_paths
                    )
                ]
                if not matches:
                    missing_count += 1
                    continue
                if len(matches) > 1:
                    raise ValueError(
                        f"Ambiguous COCO image path {file_name!r}: "
                        + ", ".join(
                            sorted(
                                path.relative_to(images_root).as_posix()
                                for path in matches
                            )
                        )
                    )
                source = matches[0]
                if not source.resolve().is_relative_to(images_root.resolve()):
                    raise ValueError(
                        f"COCO image is outside the image root: {file_name}"
                    )
                if image_id in image_ids:
                    raise ValueError(f"Duplicate COCO image ID: {image_id}")
                image_ids.add(image_id)
                logical_path = (
                    Path(self._split if self._split is not None else images_root.name)
                    / source.relative_to(images_root)
                ).as_posix()
                jobs.append((image, source, portable_import_path(logical_path)))

            annotations_by_image: dict[int, list[dict[str, Any]]] = defaultdict(list)
            for annotation in annotations:
                if not isinstance(annotation, dict):
                    continue
                image_id = annotation.get("image_id")
                if isinstance(image_id, bool):
                    continue
                if isinstance(image_id, float):
                    image_id = int(image_id)
                if isinstance(image_id, int) and image_id in image_ids:
                    annotations_by_image[image_id].append(annotation)

            if not jobs:
                raise ValueError(
                    f"No available supported COCO images were found ({missing_count} missing)."
                )

            import_id = uuid4()
            source_paths = [
                source.relative_to(images_root).as_posix() for _, source, _ in jobs
            ]
            index = project.get_index()
            try:
                duplicates = self.confirm_duplicate_sources(
                    index, images_root, source_paths
                )
                with importing_batch(
                    project,
                    index,
                    import_id,
                    source_root=images_root,
                    is_linked=not self._copy_media,
                    source_paths=source_paths,
                    confirmed_duplicates=duplicates,
                ) as batch:
                    category_ids = _merge_categories(index, categories)
                    for offset, (image, source, logical) in enumerate(jobs, start=1):
                        if self._is_canceled():
                            raise InterruptedError(
                                "Import canceled; no images were imported."
                            )
                        self.progress.emit(
                            offset,
                            len(jobs),
                            f"Processing COCO image {offset}/{len(jobs)}",
                        )
                        image_id = image["id"]
                        width = image.get("width")
                        height = image.get("height")
                        record = index.insert_imported_media(
                            import_id=import_id,
                            logical_path=logical,
                            is_linked=not self._copy_media,
                            sample_source_path=source_paths[offset - 1],
                            width=int(width)
                            if isinstance(width, (int, float))
                            and not isinstance(width, bool)
                            else None,
                            height=int(height)
                            if isinstance(height, (int, float))
                            and not isinstance(height, bool)
                            else None,
                        )
                        if self._split is not None:
                            index.assign_media_split(record.id, self._split)
                        encoded: list[bytes] = []
                        class_counts: Counter[tuple[str, int]] = Counter()
                        for new_id, annotation in enumerate(
                            annotations_by_image[image_id], start=1
                        ):
                            remapped = {
                                **annotation,
                                "id": new_id,
                                "image_id": record.id,
                            }
                            if "caption" not in remapped:
                                category_id = remapped.get("category_id")
                                if (
                                    isinstance(category_id, bool)
                                    or category_id not in category_ids
                                ):
                                    raise ValueError(
                                        f"Unknown COCO category ID: {category_id}"
                                    )
                                remapped["category_id"] = category_ids[category_id]
                            typed = annotation_from_coco(remapped)
                            class_counts[annotation_count_key(typed)] += 1
                            encoded.append(
                                orjson.dumps(annotation_to_json(typed)) + b"\n"
                            )
                        batch.write(record, source, b"".join(encoded))
                        index.replace_media_class_counts(record.id, class_counts)
                        index.set_annotation_state(
                            record.id, status="done" if encoded else "unstarted"
                        )
                        if self._is_canceled():
                            raise InterruptedError(
                                "Import canceled; no images were imported."
                            )
                counts = index.counts_by_status()
                total_media = index.total_media()
                classes = [record.to_dict() for record in index.list_classes()]
            finally:
                index.close()

            self._complete_import(
                project,
                {
                    "kind": "coco",
                    "canceled": False,
                    "imported_count": len(jobs),
                    "copied_count": len(jobs) if self._copy_media else 0,
                    "missing_count": missing_count,
                    "total_media": total_media,
                    "counts": counts,
                    "classes": classes,
                    "oxen_paths": batch.oxen_paths(),
                },
            )
        except InterruptedError:
            self.finished.emit(
                {
                    "kind": "coco",
                    "canceled": True,
                    "project_path": str(self.project.path),
                }
            )
        except Exception as exc:
            _logger.exception("COCO import failed", extra={"fields": self.log_fields})
            self.failed.emit(f"COCO import failed:\n{exc}")
