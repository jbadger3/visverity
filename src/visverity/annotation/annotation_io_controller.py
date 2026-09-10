from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtGui import QPixmap

from visverity.projects.project import Project


@dataclass(slots=True)
class AnnotationLoadResult:
    annotation_path: Path
    annotations: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass(slots=True)
class SaveResult:
    annotation_path: Path
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass(slots=True)
class ImageInfoResult:
    payload: dict[str, Any] | None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass(slots=True)
class ImageLoadResult:
    image_path: Path | None
    pixmap: QPixmap | None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


class AnnotationIOController:
    """IO/serialization boundary for annotation payloads and image metadata lookup."""

    def load_image(self, image_path: Path | None) -> ImageLoadResult:
        if image_path is None:
            return ImageLoadResult(image_path=None, pixmap=None)

        pixmap = QPixmap(str(image_path))
        if pixmap.isNull():
            return ImageLoadResult(
                image_path=image_path,
                pixmap=None,
                error=f"Unable to load image: {image_path}",
            )

        return ImageLoadResult(image_path=image_path, pixmap=pixmap)

    def annotation_path_for_image(self, project: Project, image_path: Path) -> Path:
        return project.annotations_dir / f"{image_path.name}.jsonl"

    def load_annotations_for_image(self, project: Project, image_path: Path) -> AnnotationLoadResult:
        annotation_path = self.annotation_path_for_image(project, image_path)
        if not annotation_path.exists():
            return AnnotationLoadResult(annotation_path=annotation_path, annotations=[])

        try:
            annotations: list[dict[str, Any]] = []
            with open(annotation_path, "r", encoding="utf-8") as handle:
                for line in handle:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    entry = json.loads(stripped)
                    if isinstance(entry, dict):
                        annotations.append(entry)
        except Exception as exc:
            return AnnotationLoadResult(
                annotation_path=annotation_path,
                annotations=[],
                error=f"Unable to load annotations: {annotation_path} ({exc})",
            )

        return AnnotationLoadResult(annotation_path=annotation_path, annotations=annotations)

    def save_annotations(self, annotation_path: Path, annotations: list[dict[str, Any]]) -> SaveResult:
        try:
            annotation_path.parent.mkdir(parents=True, exist_ok=True)
            with open(annotation_path, "w", encoding="utf-8") as handle:
                for annotation in annotations:
                    handle.write(json.dumps(annotation))
                    handle.write("\n")
        except OSError as exc:
            return SaveResult(
                annotation_path=annotation_path,
                error=f"Unable to save annotations: {annotation_path} ({exc})",
            )
        return SaveResult(annotation_path=annotation_path)

    def load_image_info_for_image(self, project: Project, image_path: Path) -> ImageInfoResult:
        index = project.get_index()
        try:
            record = None
            try:
                rel_path = image_path.resolve().relative_to(project.path.resolve())
                record = index.find_media_by_rel_path(rel_path.as_posix())
            except ValueError:
                record = index.find_media_by_source_path(str(image_path.resolve()))

            if record is not None:
                return ImageInfoResult(
                    payload={
                        "media_id": record.id,
                        "storage_mode": record.storage_mode,
                        "rel_path": record.rel_path,
                        "source_path": record.source_path,
                        "width": record.width,
                        "height": record.height,
                    }
                )

            return ImageInfoResult(
                payload={
                    "media_id": None,
                    "storage_mode": None,
                    "rel_path": None,
                    "source_path": str(image_path),
                    "width": None,
                    "height": None,
                }
            )
        except Exception as exc:
            return ImageInfoResult(
                payload=None,
                error=f"Unable to resolve image info for {image_path} ({exc})",
            )
        finally:
            index.close()
