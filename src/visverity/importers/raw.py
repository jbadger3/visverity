from __future__ import annotations
import logging
import os

from pathlib import Path
from typing import Any

from PySide6.QtCore import Slot

from visverity.importers.base import (
    IMAGE_EXTENSIONS,
    DatasetSplit,
    ImportWorkerBase,
    portable_import_path,
)
from visverity.importers.source import ImportImage
from visverity.projects.project import Project

_logger = logging.getLogger(__name__)


def _raw_import_result_payload(
    *,
    canceled: bool,
    imported_count: int,
    copied_count: int,
    total_media: int,
    counts: dict[str, int],
    oxen_paths: list[str],
    reimported_count: int = 0,
    skipped_deleted_count: int = 0,
) -> dict[str, Any]:
    return {
        "kind": "raw_images",
        "canceled": canceled,
        "imported_count": imported_count,
        "copied_count": copied_count,
        "total_media": total_media,
        "counts": counts,
        "oxen_paths": oxen_paths,
        "reimported_count": reimported_count,
        "skipped_deleted_count": skipped_deleted_count,
    }


def _collect_image_paths(images_root: Path) -> list[Path]:
    paths = [
        path
        for path in images_root.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    ]
    return sorted(paths)


class RawImportWorker(ImportWorkerBase):
    def __init__(
        self,
        project: Project,
        source_root: Path,
        *,
        copy_media: bool = False,
        split: DatasetSplit | None = None,
    ) -> None:
        super().__init__(project)
        self._source_root = Path(source_root)
        self._copy_media = copy_media
        self._split: DatasetSplit | None = split
        self.reimport_overwrites_annotations = True

    @Slot()
    def run(self) -> None:
        try:
            project = self.project
            project.require_editable()
            source_root = Path(os.path.abspath(self._source_root))
            if not source_root.is_dir() or not source_root.name:
                raise ValueError(f"Select an image folder: {self._source_root}")
            resolved_source_root = source_root.resolve(strict=True)
            image_paths = _collect_image_paths(source_root)
            if not image_paths:
                self.failed.emit("No supported image files were found.")
                return

            jobs: list[ImportImage] = []
            for image_path in image_paths:
                if not image_path.resolve().is_relative_to(resolved_source_root):
                    raise ValueError(
                        f"Image is outside the selected folder: {image_path}"
                    )
                logical_path = (
                    Path(self._split if self._split is not None else source_root.name)
                    / image_path.relative_to(source_root)
                ).as_posix()
                jobs.append(
                    ImportImage(
                        source_path=image_path,
                        logical_path=portable_import_path(logical_path),
                        source_relative_path=image_path.relative_to(
                            source_root
                        ).as_posix(),
                    )
                )
            result = self.import_media_and_annotations(
                source_root=source_root,
                images=jobs,
                source=None,
                copy_media=self._copy_media,
                split=self._split,
                progress_label="Importing image",
            )

            self._complete_import(
                project,
                _raw_import_result_payload(
                    canceled=False,
                    imported_count=result.imported_count,
                    copied_count=result.copied_count,
                    total_media=result.total_media,
                    counts=result.counts,
                    oxen_paths=result.oxen_paths,
                    reimported_count=result.reimported_count,
                    skipped_deleted_count=result.skipped_deleted_count,
                ),
            )
        except InterruptedError:
            payload = _raw_import_result_payload(
                canceled=True,
                imported_count=0,
                copied_count=0,
                total_media=0,
                counts={},
                oxen_paths=[],
            )
            payload["project_path"] = str(self.project.path)
            self.finished.emit(payload)
        except Exception as exc:
            _logger.exception(
                "Raw image import failed", extra={"fields": self.log_fields}
            )
            self.failed.emit(f"Raw image import failed:\n{exc}")
