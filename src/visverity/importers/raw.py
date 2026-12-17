from __future__ import annotations
import logging
import os

from pathlib import Path
from typing import Any
from uuid import uuid4

from PySide6.QtCore import Slot

from visverity.importers.base import (
    IMAGE_EXTENSIONS,
    DatasetSplit,
    ImportWorkerBase,
    importing_batch,
    portable_import_path,
)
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
) -> dict[str, Any]:
    return {
        "kind": "raw_images",
        "canceled": canceled,
        "imported_count": imported_count,
        "copied_count": copied_count,
        "total_media": total_media,
        "counts": counts,
        "oxen_paths": oxen_paths,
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
        self._split = split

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

            jobs: list[tuple[Path, str]] = []
            for image_path in image_paths:
                if not image_path.resolve().is_relative_to(resolved_source_root):
                    raise ValueError(
                        f"Image is outside the selected folder: {image_path}"
                    )
                logical_path = (
                    Path(self._split if self._split is not None else source_root.name)
                    / image_path.relative_to(source_root)
                ).as_posix()
                jobs.append((image_path, portable_import_path(logical_path)))
            import_id = uuid4()
            source_paths = [
                image.relative_to(source_root).as_posix() for image, _ in jobs
            ]
            index = project.get_index()
            try:
                duplicates = self.confirm_duplicate_sources(
                    index, source_root, source_paths
                )
                with importing_batch(
                    project,
                    index,
                    import_id,
                    source_root=source_root,
                    is_linked=not self._copy_media,
                    source_paths=source_paths,
                    confirmed_duplicates=duplicates,
                ) as batch:
                    total = len(jobs)
                    for offset, (image_path, logical_path) in enumerate(jobs, start=1):
                        if self._is_canceled():
                            raise InterruptedError(
                                "Import canceled; no images were imported."
                            )

                        self.progress.emit(
                            offset, total, f"Importing image {offset}/{total}"
                        )

                        record = index.insert_imported_media(
                            import_id=import_id,
                            logical_path=logical_path,
                            is_linked=not self._copy_media,
                            sample_source_path=source_paths[offset - 1],
                        )
                        if self._split is not None:
                            index.assign_media_split(record.id, self._split)
                        batch.write(record, image_path, b"")
                        index.set_annotation_state(record.id, status="unstarted")
                        if self._is_canceled():
                            raise InterruptedError(
                                "Import canceled; no images were imported."
                            )

                counts = index.counts_by_status()
                total_media = index.total_media()
            finally:
                index.close()

            self._complete_import(
                project,
                _raw_import_result_payload(
                    canceled=False,
                    imported_count=len(jobs),
                    copied_count=len(jobs) if self._copy_media else 0,
                    total_media=total_media,
                    counts=counts,
                    oxen_paths=batch.oxen_paths(),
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
