from __future__ import annotations

import json
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any

from PySide6.QtCore import Slot

from visverity.annotation.shared.annotation_modalities import get_annotation_modalities
from visverity.importers.base import IMAGE_EXTENSIONS, ImportWorkerBase
from visverity.projects.project import Project


def _coco_import_result_payload(
    *,
    canceled: bool,
    imported_count: int,
    copied_count: int,
    referenced_count: int,
    missing_count: int,
    total_assets: int,
    counts: dict[str, int],
    categories: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "kind": "coco",
        "canceled": canceled,
        "imported_count": imported_count,
        "copied_count": copied_count,
        "referenced_count": referenced_count,
        "missing_count": missing_count,
        "total_assets": total_assets,
        "counts": counts,
        "categories": categories,
    }


class CocoImportWorker(ImportWorkerBase):
    def __init__(
        self,
        project_path: Path,
        coco_json_path: Path,
        images_root: Path,
        copy_images: bool,
    ) -> None:
        super().__init__()
        self._project_path = Path(project_path)
        self._coco_json_path = Path(coco_json_path)
        self._images_root = Path(images_root)
        self._copy_images = copy_images

    @Slot()
    def run(self) -> None:
        try:
            with open(self._coco_json_path, "r", encoding="utf-8") as handle:
                coco_data = json.load(handle)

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
            referenced_count = 0
            imported_count = 0
            missing_count = 0
            canceled = False

            annotation_counts_by_image: dict[int, int] = defaultdict(int)
            for annotation in annotations:
                if isinstance(annotation, dict):
                    image_id = annotation.get("image_id")
                    if isinstance(image_id, int):
                        annotation_counts_by_image[image_id] += 1

            index = project.get_index()
            target_root = project.path / "images"
            resolved_target_root = target_root.resolve()
            if self._copy_images:
                target_root.mkdir(exist_ok=True)

            annotation_file_by_image_id: dict[int, Path] = {}

            try:
                with index.transaction():
                    total = len(images)
                    for offset, image in enumerate(images, start=1):
                        if self._is_canceled():
                            canceled = True
                            break

                        self.progress.emit(offset, total, f"Processing COCO image {offset}/{total}")

                        if not isinstance(image, dict):
                            continue

                        image_id = image.get("id")
                        file_name = image.get("file_name")
                        if not isinstance(image_id, int) or not isinstance(file_name, str) or not file_name:
                            continue

                        normalized_file_name = Path(file_name)
                        if normalized_file_name.suffix.lower() not in IMAGE_EXTENSIONS:
                            continue

                        source_candidate = normalized_file_name
                        if not source_candidate.is_absolute():
                            source_candidate = self._images_root / source_candidate

                        source_candidate = source_candidate.resolve()
                        if not source_candidate.exists() or not source_candidate.is_file():
                            missing_count += 1
                            continue

                        width = image.get("width")
                        height = image.get("height")
                        width_value = (
                            int(width)
                            if isinstance(width, (int, float)) and not isinstance(width, bool)
                            else None
                        )
                        height_value = (
                            int(height)
                            if isinstance(height, (int, float)) and not isinstance(height, bool)
                            else None
                        )

                        if self._copy_images:
                            destination = (target_root / normalized_file_name).resolve()
                            if not destination.is_relative_to(resolved_target_root):
                                continue
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            if not destination.exists():
                                shutil.copy2(source_candidate, destination)
                            rel_path = str(destination.relative_to(project.path).as_posix())
                            source_path = str(source_candidate)
                            storage_mode = "copied"
                            indexed_image_path = str(destination)
                            copied_count += 1
                        else:
                            rel_path = None
                            source_path = str(source_candidate)
                            storage_mode = "reference"
                            indexed_image_path = str(source_candidate)
                            referenced_count += 1

                        object_count = annotation_counts_by_image.get(image_id, 0)
                        status = "done" if object_count > 0 else "unstarted"

                        asset_id = index.upsert_asset(
                            storage_mode=storage_mode,
                            rel_path=rel_path,
                            source_path=source_path,
                            width=width_value,
                            height=height_value,
                        )
                        index.set_annotation_state(
                            asset_id,
                            status=status,
                            has_annotations=object_count > 0,
                            object_count=object_count,
                        )
                        annotation_file_by_image_id[image_id] = (
                            project.annotations_dir / f"{Path(indexed_image_path).name}.json"
                        )
                        imported_count += 1

                normalized_categories = [
                    category for category in categories if isinstance(category, dict)
                ]
                project.categories = normalized_categories
                project.save_metadata()

                annotations_by_image_id: dict[int, list[dict[str, Any]]] = defaultdict(list)
                all_modalities: set[str] = set()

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

                    modalities = get_annotation_modalities(annotation)
                    all_modalities.update(modalities)

                project.annotations_dir.mkdir(exist_ok=True)
                write_total = len(annotation_file_by_image_id)
                for offset, (image_id, annotation_file_path) in enumerate(
                    annotation_file_by_image_id.items(), start=1
                ):
                    if self._is_canceled():
                        canceled = True
                        break
                    self.progress.emit(
                        offset,
                        write_total,
                        f"Writing annotations {offset}/{write_total}",
                    )
                    image_annotations = annotations_by_image_id.get(image_id, [])
                    reassigned = [
                        {**ann, "id": new_id}
                        for new_id, ann in enumerate(image_annotations, start=1)
                    ]
                    with open(annotation_file_path, "w", encoding="utf-8") as handle:
                        json.dump(reassigned, handle, indent=2)

                project.modalities = sorted(list(all_modalities))
                project.save_metadata()

                counts = index.counts_by_status()
                total_assets = index.total_assets()
            finally:
                index.close()

            self.finished.emit(
                _coco_import_result_payload(
                    canceled=canceled,
                    imported_count=imported_count,
                    copied_count=copied_count,
                    referenced_count=referenced_count,
                    missing_count=missing_count,
                    total_assets=total_assets,
                    counts=counts,
                    categories=normalized_categories,
                )
            )
        except Exception as exc:
            self.failed.emit(f"COCO import failed:\n{exc}")
