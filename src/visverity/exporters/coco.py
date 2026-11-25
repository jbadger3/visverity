from __future__ import annotations
import logging

import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import orjson
from PySide6.QtCore import Slot

from visverity.annotation.codecs import annotation_from_json
from visverity.exporters.base import ExportWorkerBase
from visverity.exporters.coco_annotations import annotation_to_coco
from visverity.dataset.domain import DatasetQuery
from visverity.projects.project import Project

_logger = logging.getLogger(__name__)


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


def _normalize_classes(raw_classes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    next_id = 1

    for class_def in raw_classes:
        if not isinstance(class_def, dict):
            continue

        class_id = _coerce_int(class_def.get("id"))
        if class_id is None or class_id in seen_ids:
            while next_id in seen_ids:
                next_id += 1
            class_id = next_id

        seen_ids.add(class_id)
        if class_id >= next_id:
            next_id = class_id + 1

        normalized_class = dict(class_def)
        normalized_class["id"] = class_id
        raw_name = normalized_class.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            normalized_class["name"] = f"Class {class_id}"
        normalized.append(normalized_class)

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
        self._annotations_file_name = (
            annotations_file_name.strip() or "annotations.json"
        )
        self._include_images = include_images

    def _dataset_path(self) -> Path:
        return self._export_root / self._dataset_folder_name

    def _output_json_path(self) -> Path:
        annotations_name = self._annotations_file_name
        if not annotations_name.lower().endswith(".json"):
            annotations_name = f"{annotations_name}.json"
        return self._dataset_path() / annotations_name

    @staticmethod
    def _unique_image_relative_path(
        candidate_file_name: str, used_paths: set[str], image_id: int
    ) -> str:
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
            unique_path = (
                (parent / unique_name).as_posix() if str(parent) != "." else unique_name
            )
            if unique_path not in used_paths:
                used_paths.add(unique_path)
                return unique_path
            counter += 1

    @Slot()
    def run(self) -> None:
        try:
            project = Project.open(self._project_path)
            categories = _normalize_classes(
                [item for item in project.classes if isinstance(item, dict)]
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
                    media_records = index.query_media(
                        DatasetQuery(), limit=page_size, offset=offset
                    )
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
                                "width": int(media.width or 0),
                                "height": int(media.height or 0),
                            }
                        )

                        annotation_path = project.annotation_path_for_image(image_path)
                        if not annotation_path.exists():
                            continue

                        annotation_payload: list[dict[str, Any]] = []
                        with open(annotation_path, "r", encoding="utf-8") as handle:
                            for line in handle:
                                stripped = line.strip()
                                if not stripped:
                                    continue
                                entry = orjson.loads(stripped)
                                if isinstance(entry, dict):
                                    annotation_payload.append(entry)

                        for annotation in annotation_payload:
                            if not isinstance(annotation, dict):
                                continue
                            typed_annotation = annotation_from_json(annotation)
                            typed_annotation = replace(
                                typed_annotation,
                                id=next_annotation_id,
                                image_id=image_id,
                            )
                            annotations.append(annotation_to_coco(typed_annotation))
                            next_annotation_id += 1

                    if canceled:
                        break
            finally:
                index.close()

            if not canceled:
                coco_payload = {
                    "info": {
                        "description": project.name,
                    },
                    "images": images,
                    "annotations": annotations,
                    "categories": categories,
                }
                output_json_path.parent.mkdir(parents=True, exist_ok=True)
                with open(output_json_path, "w", encoding="utf-8") as handle:
                    handle.write(
                        orjson.dumps(coco_payload, option=orjson.OPT_INDENT_2).decode(
                            "utf-8"
                        )
                    )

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
            _logger.exception("COCO export failed", extra={"fields": self.log_fields})
            self.failed.emit(f"COCO export failed:\n{exc}")
