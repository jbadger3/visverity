from __future__ import annotations
import logging

import shutil
from pathlib import Path
from typing import Any

from PySide6.QtCore import Slot

from visverity.importers.base import IMAGE_EXTENSIONS, ImportWorkerBase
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


def _top_level_dirs(dirs: set[Path]) -> list[Path]:
    """Drop directories already covered by an ancestor, since adding a directory is recursive."""
    return sorted(d for d in dirs if not any(parent in dirs for parent in d.parents))


def _collect_image_paths(images_root: Path) -> list[Path]:
    paths = [
        path
        for path in images_root.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    ]
    return sorted(paths)


class RawImportWorker(ImportWorkerBase):
    def __init__(self, project_path: Path, source_root: Path) -> None:
        super().__init__()
        self._project_path = Path(project_path)
        self._source_root = Path(source_root)

    @Slot()
    def run(self) -> None:
        try:
            project = Project.open(self._project_path)
            image_paths = _collect_image_paths(self._source_root)
            if not image_paths:
                self.failed.emit("No supported image files were found.")
                return

            copied_count = 0
            imported_count = 0
            canceled = False
            touched_dirs: set[Path] = set()

            index = project.get_index()
            # Nest copies under the selected source folder's own name so imports
            # from different batches don't collide and stay easy to trace.
            import_root = project.media_dir / self._source_root.name
            import_root.mkdir(parents=True, exist_ok=True)

            try:
                with index.transaction():
                    total = len(image_paths)
                    for offset, image_path in enumerate(image_paths, start=1):
                        if self._is_canceled():
                            canceled = True
                            break

                        self.progress.emit(
                            offset, total, f"Importing image {offset}/{total}"
                        )

                        relative_from_source = image_path.relative_to(self._source_root)
                        destination = import_root / relative_from_source
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        if not destination.exists():
                            shutil.copy2(image_path, destination)
                        rel_path = str(destination.relative_to(project.path).as_posix())
                        copied_count += 1

                        annotation_path = project.annotation_path_for_image(destination)
                        annotation_path.parent.mkdir(parents=True, exist_ok=True)
                        annotation_path.touch(exist_ok=True)
                        touched_dirs.add(destination.parent)
                        touched_dirs.add(annotation_path.parent)

                        media_id = index.upsert_media(rel_path=rel_path)
                        index.set_annotation_state(
                            media_id,
                            status="unstarted",
                            has_annotations=False,
                            object_count=0,
                        )
                        imported_count += 1

                counts = index.counts_by_status()
                total_media = index.total_media()
            finally:
                index.close()

            self._complete_import(
                project,
                _raw_import_result_payload(
                    canceled=canceled,
                    imported_count=imported_count,
                    copied_count=copied_count,
                    total_media=total_media,
                    counts=counts,
                    oxen_paths=[str(path) for path in _top_level_dirs(touched_dirs)],
                ),
            )
        except Exception as exc:
            _logger.exception(
                "Raw image import failed", extra={"fields": self.log_fields}
            )
            self.failed.emit(f"Raw image import failed:\n{exc}")
