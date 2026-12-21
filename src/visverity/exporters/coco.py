from __future__ import annotations
import logging

import shutil
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

import orjson
from PySide6.QtCore import Slot

from visverity.annotation.codecs import annotation_from_json
from visverity.annotation.types import (
    AnnotationType,
    BBoxAnnotation,
    CaptionAnnotation,
    MaskAnnotation,
    PolygonAnnotation,
    annotation_count_key,
)
from visverity.exporters.base import ExportWorkerBase
from visverity.exporters.coco_annotations import (
    annotation_to_coco,
    annotation_to_coco_box,
)
from visverity.dataset.domain import DatasetQuery
from visverity.projects.media_paths import media_relative_path
from visverity.projects.media_roots import MediaRoots, SourceRoots
from visverity.projects.project import Project

_logger = logging.getLogger(__name__)


class CocoExportTask(StrEnum):
    BOXES = "boxes"
    SEGMENTATION = "segmentation"
    KEYPOINTS = "keypoints"
    CAPTIONS = "captions"


_TASK_TYPES: dict[CocoExportTask, frozenset[AnnotationType]] = {
    CocoExportTask.BOXES: frozenset(
        {AnnotationType.BBOX, AnnotationType.MASK, AnnotationType.POLYGON}
    ),
    CocoExportTask.SEGMENTATION: frozenset(
        {AnnotationType.MASK, AnnotationType.POLYGON}
    ),
    CocoExportTask.KEYPOINTS: frozenset({AnnotationType.KEYPOINTS}),
    CocoExportTask.CAPTIONS: frozenset({AnnotationType.CAPTION}),
}


@dataclass(slots=True)
class _CocoExportData:
    """Prepared export data and image counts."""

    images: list[dict[str, Any]]
    annotations: list[dict[str, Any]]
    categories: list[dict[str, Any]]
    copies: list[tuple[Path, Path]]
    annotated_images: int
    linked_sources: set[Path] = field(default_factory=set)


class CocoExportTaskDiscoveryWorker(ExportWorkerBase):
    """Find export tasks with annotations on active media."""

    def __init__(self, project: Project, query: DatasetQuery | None = None) -> None:
        super().__init__()
        self._project = project
        self._query = query

    @Slot()
    def run(self) -> None:
        try:
            if self._is_canceled():
                self.finished.emit({"canceled": True})
                return
            index = self._project.get_index()
            try:
                available = index.available_annotation_types()
                all_count = index.summary_stats().total_active_media
                view_count = (
                    index.count_media(self._query, active_only=True)
                    if self._query is not None
                    else None
                )
                view_available = (
                    index.available_annotation_types(self._query)
                    if self._query is not None
                    else set()
                )
            finally:
                index.close()
            self.finished.emit(
                {
                    "canceled": self._is_canceled(),
                    "tasks": [
                        task.value
                        for task, types in _TASK_TYPES.items()
                        if types.intersection(available)
                    ],
                    "all_count": all_count,
                    "view_count": view_count,
                    "view_tasks": [
                        task.value
                        for task, types in _TASK_TYPES.items()
                        if types.intersection(view_available)
                    ],
                }
            )
        except Exception as exc:
            _logger.exception(
                "COCO export task discovery failed", extra={"fields": self.log_fields}
            )
            self.failed.emit(f"COCO export failed:\n{exc}")


def _export_result_payload(
    *,
    canceled: bool,
    output_path: Path,
    dataset_path: Path,
    include_images: bool,
    exported_images: int,
    annotated_images: int,
    exported_annotations: int,
    copied_images: int,
    output_started: bool,
    json_written: bool,
) -> dict[str, Any]:
    return {
        "kind": "coco",
        "canceled": canceled,
        "output_path": str(output_path),
        "dataset_path": str(dataset_path),
        "include_images": include_images,
        "exported_images": exported_images,
        "annotated_images": annotated_images,
        "exported_annotations": exported_annotations,
        "copied_images": copied_images,
        "output_started": output_started,
        "json_written": json_written,
    }


class CocoExportWorker(ExportWorkerBase):
    def __init__(
        self,
        project: Project,
        export_root: Path,
        dataset_folder_name: str,
        annotations_file_name: str,
        include_images: bool,
        *,
        task: CocoExportTask,
        exclude_empty: bool = False,
        query: DatasetQuery | None = None,
    ) -> None:
        super().__init__()
        self._project = project
        self._export_root = Path(export_root)
        self._dataset_folder_name = dataset_folder_name.strip() or "coco_export"
        self._annotations_file_name = (
            annotations_file_name.strip() or "annotations.json"
        )
        self._include_images = include_images
        self._task = task
        self._exclude_empty = exclude_empty
        self._query = query if query is not None else DatasetQuery()

    def _dataset_path(self) -> Path:
        return self._export_root / self._dataset_folder_name

    def _output_json_path(self) -> Path:
        annotations_name = self._annotations_file_name
        if not annotations_name.lower().endswith(".json"):
            annotations_name = f"{annotations_name}.json"
        return self._dataset_path() / annotations_name

    @staticmethod
    def _ensure_outside_project(path: Path, project_root: Path) -> None:
        resolved = path.resolve()
        if resolved.is_relative_to(project_root):
            raise ValueError("Choose an export location outside the project.")
        if resolved.is_file() and resolved.stat().st_nlink > 1:
            raise ValueError("Cannot overwrite a hard-linked file during export.")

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

    def _ensure_sources_safe(self, data: _CocoExportData) -> None:
        sources = {path.resolve() for path in data.linked_sources}
        destinations = [destination for _, destination in data.copies]
        destinations.append(self._output_json_path())
        for destination in destinations:
            if destination.resolve() in sources:
                raise ValueError(
                    f"Export would overwrite a linked source: {destination}"
                )

    def _prepare(self) -> _CocoExportData | None:
        if self._is_canceled():
            return None
        project = self._project
        dataset_path = self._dataset_path()
        images_output_root = dataset_path / "images"
        project_root = project.path.resolve()
        self._ensure_outside_project(dataset_path, project_root)
        self._ensure_outside_project(self._output_json_path(), project_root)
        self._ensure_outside_project(images_output_root, project_root)
        images: list[dict[str, Any]] = []
        annotations: list[dict[str, Any]] = []
        copies: list[tuple[Path, Path]] = []
        used_image_paths: set[str] = set()
        linked_sources: set[Path] = set()
        roots: SourceRoots | None = None
        annotated_images = 0
        offset = 0
        processed_media = 0
        page_size = 200
        index = project.get_index()
        try:
            total_media = index.count_media(self._query, active_only=True)
            classes = index.list_classes()
            archived_ids = {record.id for record in classes if record.is_archived}
            active_ids = {record.id for record in classes if not record.is_archived}
            categories = []
            for record in classes:
                if record.is_archived:
                    continue
                category = {"id": record.id, "name": record.name}
                for key in ("supercategory", "keypoints", "skeleton"):
                    if key in record.metadata:
                        category[key] = record.metadata[key]
                categories.append(category)
            while True:
                if self._is_canceled():
                    return None
                media_records = index.query_media(
                    self._query, limit=page_size, offset=offset, active_only=True
                )
                if not media_records:
                    break
                offset += len(media_records)
                for media in media_records:
                    if self._is_canceled():
                        return None
                    processed_media += 1
                    self.progress.emit(
                        processed_media,
                        total_media,
                        f"Processing image {processed_media}/{total_media}",
                    )
                    file_name = media_relative_path(
                        media.logical_path if media.is_linked else media.rel_path
                    ).as_posix()
                    image_path: Path | None = None
                    if self._include_images and media.is_linked:
                        if roots is None:
                            roots = MediaRoots(project.uuid).load()
                        image_path = project.resolve_media_path(media, roots=roots)
                        if image_path is not None:
                            linked_sources.add(image_path)
                    image_id = len(images) + 1
                    annotation_path = project.annotation_path_for_media(media)
                    try:
                        handle = annotation_path.open("rb")
                    except FileNotFoundError:
                        handle = None
                    image_annotations: list[dict[str, Any]] = []
                    if handle is not None:
                        with handle:
                            for line in handle:
                                if self._is_canceled():
                                    return None
                                if not line.strip():
                                    continue
                                entry = orjson.loads(line)
                                if not isinstance(entry, dict):
                                    raise ValueError(
                                        f"Invalid annotation in {annotation_path}: expected an object."
                                    )
                                raw_type = entry.get("annotation_type")
                                if not isinstance(raw_type, str):
                                    raise ValueError(
                                        f"Invalid annotation type in {annotation_path}."
                                    )
                                if raw_type not in _TASK_TYPES[self._task]:
                                    continue
                                annotation = annotation_from_json(entry)
                                if not isinstance(annotation, CaptionAnnotation):
                                    _, class_id = annotation_count_key(annotation)
                                    if class_id in archived_ids:
                                        continue
                                    if class_id not in active_ids:
                                        raise ValueError(
                                            f"Annotation in {annotation_path} references "
                                            f"missing class {class_id}."
                                        )
                                annotation = replace(
                                    annotation,
                                    id=len(annotations) + len(image_annotations) + 1,
                                    image_id=image_id,
                                )
                                if self._task is CocoExportTask.BOXES:
                                    if not isinstance(
                                        annotation,
                                        (
                                            BBoxAnnotation,
                                            MaskAnnotation,
                                            PolygonAnnotation,
                                        ),
                                    ):
                                        raise TypeError(
                                            "Invalid annotation for box export."
                                        )
                                    coco_annotation = annotation_to_coco_box(annotation)
                                else:
                                    coco_annotation = annotation_to_coco(annotation)
                                image_annotations.append(coco_annotation)
                    if not image_annotations and self._exclude_empty:
                        continue
                    file_name = self._unique_image_relative_path(
                        file_name, used_image_paths, image_id
                    )
                    if self._include_images:
                        if not media.is_linked:
                            image_path = project.resolve_media_path(media)
                        if image_path is None:
                            raise ValueError(
                                f"Image source mapping is missing for media {media.id}: "
                                f"{file_name}. Relink the media source before exporting."
                            )
                        if not image_path.is_file():
                            raise ValueError(
                                f"Image is missing or unreadable: {image_path}"
                            )
                        destination = images_output_root / Path(file_name)
                        self._ensure_outside_project(destination, project_root)
                        copies.append((image_path, destination))
                    images.append(
                        {
                            "id": image_id,
                            "file_name": file_name,
                            "width": int(media.width or 0),
                            "height": int(media.height or 0),
                        }
                    )
                    annotations.extend(image_annotations)
                    annotated_images += int(bool(image_annotations))
        finally:
            index.close()
        data = _CocoExportData(
            images,
            annotations,
            categories,
            copies,
            annotated_images,
            linked_sources,
        )
        self._ensure_sources_safe(data)
        return data

    @Slot()
    def run(self) -> None:
        output_started = False
        json_written = False
        copied_images = 0
        try:
            data = self._prepare()
            canceled = data is None or self._is_canceled()
            if data is not None and not canceled:
                self._ensure_sources_safe(data)
                self.progress.emit(0, 0, "Writing COCO annotations...")
                canceled = self._is_canceled()
            if data is not None and not canceled:
                output_json_path = self._output_json_path()
                self._ensure_outside_project(
                    output_json_path, self._project.path.resolve()
                )
                coco_payload = {
                    "info": {"description": self._project.name},
                    "images": data.images,
                    "annotations": data.annotations,
                }
                if self._task is not CocoExportTask.CAPTIONS:
                    coco_payload["categories"] = data.categories
                output_started = True
                output_json_path.parent.mkdir(parents=True, exist_ok=True)
                output_json_path.write_bytes(
                    orjson.dumps(coco_payload, option=orjson.OPT_INDENT_2)
                )
                json_written = True
                canceled = self._is_canceled()
                if self._include_images and not canceled:
                    total_copies = len(data.copies)
                    self.progress.emit(
                        0, total_copies, f"Copying images 0/{total_copies}"
                    )
                    for source, destination in data.copies:
                        if self._is_canceled():
                            canceled = True
                            break
                        self._ensure_outside_project(
                            destination, self._project.path.resolve()
                        )
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(source, destination)
                        copied_images += 1
                        self.progress.emit(
                            copied_images,
                            total_copies,
                            f"Copying images {copied_images}/{total_copies}",
                        )
                    canceled = self._is_canceled()
            self.finished.emit(
                _export_result_payload(
                    canceled=canceled,
                    output_path=self._output_json_path(),
                    dataset_path=self._dataset_path(),
                    include_images=self._include_images,
                    exported_images=len(data.images) if data is not None else 0,
                    annotated_images=data.annotated_images if data is not None else 0,
                    exported_annotations=len(data.annotations)
                    if data is not None
                    else 0,
                    copied_images=copied_images,
                    output_started=output_started,
                    json_written=json_written,
                )
            )
        except Exception as exc:
            _logger.exception("COCO export failed", extra={"fields": self.log_fields})
            partial = (
                f"\n\nPartial output may exist in {self._dataset_path()}."
                if output_started
                else ""
            )
            self.failed.emit(f"COCO export failed:\n{exc}{partial}")
