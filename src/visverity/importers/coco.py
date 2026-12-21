from __future__ import annotations

import logging
import os
from collections import defaultdict
from pathlib import Path

from PySide6.QtCore import Signal, Slot

from visverity.importers.base import (
    IMAGE_EXTENSIONS,
    DatasetSplit,
    ImportWorkerBase,
    portable_import_path,
)
from visverity.importers.coco_source import CocoSource
from visverity.importers.source import ImportImage
from visverity.projects.media_paths import media_relative_path
from visverity.projects.project import Project

_logger = logging.getLogger(__name__)


def _optional_dimension(image: dict[str, object], name: str) -> int | None:
    value = image.get(name)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    return None


class CocoImportWorker(ImportWorkerBase):
    skippedImagesFound = Signal(str)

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
        self._split: DatasetSplit | None = split

    @Slot()
    def run(self) -> None:
        skipped_images: list[str] = []
        report_emitted = False

        def report_skipped_images() -> None:
            nonlocal report_emitted
            if skipped_images and not report_emitted:
                report_emitted = True
                self.skippedImagesFound.emit(
                    f"COCO JSON: {self._coco_json_path.absolute()}\n"
                    f"Image folder: {self._images_root.absolute()}\n\n"
                    f"Skipped image records: {len(skipped_images)}\n\n"
                    + "\n\n".join(skipped_images)
                )

        try:
            project = self.project
            project.require_editable()
            self.progress.emit(0, 0, "Reading and parsing COCO JSON...")
            data = CocoSource(self._coco_json_path)
            images = data.images
            if not images:
                raise ValueError("COCO JSON must include a non-empty images list.")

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

            self.progress.emit(0, 0, "Scanning image folders...")
            candidates_by_name: dict[str, list[Path]] = defaultdict(list)
            for candidate in images_root.rglob("*"):
                if candidate.suffix.lower() in IMAGE_EXTENSIONS and candidate.is_file():
                    candidates_by_name[candidate.name].append(candidate)

            jobs: list[ImportImage] = []
            image_ids: set[int] = set()
            logical_paths: set[str] = set()
            missing_count = 0
            image_total = len(images)
            progress_interval = max(1, (image_total + 99) // 100)
            for image_index, image in enumerate(images):
                if (
                    image_index % progress_interval == 0
                    or image_index + 1 == image_total
                ):
                    self.progress.emit(
                        image_index + 1,
                        image_total,
                        f"Matching COCO image {image_index + 1}/{image_total}",
                    )
                if not isinstance(image, dict):
                    skipped_images.append(
                        f"images[{image_index}]: expected an object; "
                        "file_name unavailable"
                    )
                    continue
                image_id = image.get("id")
                file_name = image.get("file_name")
                if (
                    isinstance(image_id, bool)
                    or not isinstance(image_id, int)
                    or not isinstance(file_name, str)
                    or not file_name
                ):
                    reasons: list[str] = []
                    if isinstance(image_id, bool) or not isinstance(image_id, int):
                        reasons.append("id must be an integer")
                    if not isinstance(file_name, str) or not file_name:
                        reasons.append("file_name must be a non-empty string")
                    entry = f"images[{image_index}]: {'; '.join(reasons)}"
                    if isinstance(file_name, str) and file_name:
                        entry += f"\n  file_name: {file_name}"
                    skipped_images.append(entry)
                    continue
                name = media_relative_path(file_name)
                if name.suffix.lower() not in IMAGE_EXTENSIONS:
                    skipped_images.append(
                        f"images[{image_index}]: unsupported image type\n"
                        f"  file_name: {file_name}"
                    )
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
                logical_path = portable_import_path(logical_path)
                if logical_path in logical_paths:
                    raise ValueError(f"Duplicate COCO image path: {file_name}")
                logical_paths.add(logical_path)
                jobs.append(
                    ImportImage(
                        source_path=source,
                        logical_path=logical_path,
                        source_relative_path=source.relative_to(images_root).as_posix(),
                        annotation_key=image_id,
                        width=_optional_dimension(image, "width"),
                        height=_optional_dimension(image, "height"),
                    )
                )

            self.progress.emit(0, 0, "Grouping annotations by image...")
            data.prepare_annotations(image_ids)
            if not jobs:
                raise ValueError(
                    f"No available supported COCO images were found ({missing_count} missing)."
                )

            result = self.import_media_and_annotations(
                source_root=images_root,
                images=jobs,
                source=data,
                copy_media=self._copy_media,
                split=self._split,
                progress_label=(
                    "Importing annotations and copying images"
                    if self._copy_media
                    else "Importing annotations"
                ),
            )

            report_skipped_images()
            self._complete_import(
                project,
                {
                    "kind": "coco",
                    "canceled": False,
                    "imported_count": result.imported_count,
                    "copied_count": result.copied_count,
                    "missing_count": missing_count,
                    "total_media": result.total_media,
                    "counts": result.counts,
                    "classes": result.classes,
                    "oxen_paths": result.oxen_paths,
                },
            )
        except InterruptedError:
            report_skipped_images()
            self.finished.emit(
                {
                    "kind": "coco",
                    "canceled": True,
                    "project_path": str(self.project.path),
                }
            )
        except Exception as exc:
            report_skipped_images()
            _logger.exception("COCO import failed", extra={"fields": self.log_fields})
            self.failed.emit(f"COCO import failed:\n{exc}")
