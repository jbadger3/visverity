from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from PySide6.QtCore import Slot

from visverity.exporters.base import ExportWorkerBase
from visverity.projects.project import Project


def _export_result_payload(
    *,
    canceled: bool,
    output_path: Path,
    dataset_path: Path,
    include_images: bool,
    exported_images: int,
    exported_annotations: int,
    copied_images: int,
) -> dict[str, Any]:
    return {
        "kind": "coco",
        "canceled": canceled,
        "output_path": str(output_path),
        "dataset_path": str(dataset_path),
        "include_images": include_images,
        "exported_images": exported_images,
        "exported_annotations": exported_annotations,
        "copied_images": copied_images,
    }


def _coerce_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            return int(stripped)
    return None


def _normalize_categories(raw_categories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    next_id = 1

    for category in raw_categories:
        if not isinstance(category, dict):
            continue

        category_id = _coerce_int(category.get("id"))
        if category_id is None or category_id in seen_ids:
            while next_id in seen_ids:
                next_id += 1
            category_id = next_id

        seen_ids.add(category_id)
        if category_id >= next_id:
            next_id = category_id + 1

        normalized_category = dict(category)
        normalized_category["id"] = category_id
        raw_name = normalized_category.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            normalized_category["name"] = f"Category {category_id}"
        normalized.append(normalized_category)

    return normalized


class CocoExportWorker(ExportWorkerBase):
    def __init__(
        self,
        project_path: Path,
        export_root: Path,
        dataset_folder_name: str,
        annotations_file_name: str,
        include_images: bool,
    ) -> None:
        super().__init__()
        self._project_path = Path(project_path)
        self._export_root = Path(export_root)
        self._dataset_folder_name = dataset_folder_name.strip() or "coco_export"
        self._annotations_file_name = annotations_file_name.strip() or "annotations.json"
        self._include_images = include_images

    def _dataset_path(self) -> Path:
        return self._export_root / self._dataset_folder_name

    def _output_json_path(self) -> Path:
        annotations_name = self._annotations_file_name
        if not annotations_name.lower().endswith(".json"):
            annotations_name = f"{annotations_name}.json"
        return self._dataset_path() / annotations_name

    @staticmethod
    def _unique_image_relative_path(candidate_file_name: str, used_paths: set[str], image_id: int) -> str:
        candidate = Path(candidate_file_name).as_posix()
        if candidate not in used_paths:
            used_paths.add(candidate)
            return candidate

        base_path = Path(candidate)
        stem = base_path.stem or "image"
        suffix = base_path.suffix
        parent = base_path.parent
        counter = 2
        while True:
            unique_name = f"{stem}_{image_id}_{counter}{suffix}"
            unique_path = (parent / unique_name).as_posix() if str(parent) != "." else unique_name
            if unique_path not in used_paths:
                used_paths.add(unique_path)
                return unique_path
            counter += 1

    @Slot()
    def run(self) -> None:
        try:
            project = Project.open(self._project_path)
            categories = _normalize_categories(
                [item for item in project.categories if isinstance(item, dict)]
            )
            dataset_path = self._dataset_path()
            output_json_path = self._output_json_path()
            images_output_root = dataset_path / "images"

            images: list[dict[str, Any]] = []
            annotations: list[dict[str, Any]] = []
            used_image_paths: set[str] = set()

            index = project.get_index()
            canceled = False
            next_annotation_id = 1
            copied_images = 0
            page_size = 200
            offset = 0
            total_media = index.total_media()
            processed_media = 0

            try:
                while True:
                    media_records = index.list_media(limit=page_size, offset=offset)
                    if not media_records:
                        break

                    offset += len(media_records)
                    for media in media_records:
                        processed_media += 1
                        if self._is_canceled():
                            canceled = True
                            break

                        self.progress.emit(
                            processed_media,
                            total_media,
                            f"Processing image {processed_media}/{total_media}",
                        )

                        image_path = None
                        file_name = None
                        if media.rel_path:
                            file_name = Path(media.rel_path).as_posix()
                            image_path = project.path / media.rel_path
                        elif media.source_path:
                            image_path = Path(media.source_path)
                            file_name = image_path.name

                        if image_path is None or file_name is None:
                            continue

                        image_id = len(images) + 1
                        export_file_name = file_name
                        if self._include_images:
                            export_file_name = self._unique_image_relative_path(
                                file_name,
                                used_image_paths,
                                image_id,
                            )

                            destination = images_output_root / Path(export_file_name)
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            if image_path.exists() and image_path.is_file():
                                shutil.copy2(image_path, destination)
                                copied_images += 1
                            else:
                                continue

                        images.append(
                            {
                                "id": image_id,
                                "file_name": (
                                    f"{Path(export_file_name).as_posix()}"
                                    if self._include_images
                                    else export_file_name
                                ),
                                "width": int(asset.width or 0),
                                "height": int(asset.height or 0),
                            }
                        )

                        annotation_path = project.annotations_dir / f"{image_path.name}.jsonl"
                        if not annotation_path.exists():
                            continue

                        annotation_payload: list[dict[str, Any]] = []
                        with open(annotation_path, "r", encoding="utf-8") as handle:
                            for line in handle:
                                stripped = line.strip()
                                if not stripped:
                                    continue
                                entry = json.loads(stripped)
                                if isinstance(entry, dict):
                                    annotation_payload.append(entry)

                        for annotation in annotation_payload:
                            if not isinstance(annotation, dict):
                                continue
                            exported_annotation = dict(annotation)
                            exported_annotation["id"] = next_annotation_id
                            exported_annotation["image_id"] = image_id
                            next_annotation_id += 1
                            annotations.append(exported_annotation)

                    if canceled:
                        break
            finally:
                index.close()

            if not canceled:
                coco_payload = {
                    "info": {
                        "description": project.description,
                    },
                    "images": images,
                    "annotations": annotations,
                    "categories": categories,
                }
                output_json_path.parent.mkdir(parents=True, exist_ok=True)
                with open(output_json_path, "w", encoding="utf-8") as handle:
                    json.dump(coco_payload, handle, indent=2)

            self.finished.emit(
                _export_result_payload(
                    canceled=canceled,
                    output_path=output_json_path,
                    dataset_path=dataset_path,
                    include_images=self._include_images,
                    exported_images=len(images),
                    exported_annotations=len(annotations),
                    copied_images=copied_images,
                )
            )
        except Exception as exc:
            self.failed.emit(f"COCO export failed:\n{exc}")
