from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from PySide6.QtCore import Slot

from visverity.importers.base import IMAGE_EXTENSIONS, ImportWorkerBase
from visverity.projects.project import Project


def _raw_import_result_payload(
    *,
    canceled: bool,
    imported_count: int,
    copied_count: int,
    referenced_count: int,
    total_assets: int,
    counts: dict[str, int],
) -> dict[str, Any]:
    return {
        "kind": "raw_images",
        "canceled": canceled,
        "imported_count": imported_count,
        "copied_count": copied_count,
        "referenced_count": referenced_count,
        "total_assets": total_assets,
        "counts": counts,
    }


def _collect_image_paths(images_root: Path) -> list[Path]:
    paths = [
        path
        for path in images_root.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    ]
    return sorted(paths)


class RawImportWorker(ImportWorkerBase):
    def __init__(self, project_path: Path, source_root: Path, copy_images: bool) -> None:
        super().__init__()
        self._project_path = Path(project_path)
        self._source_root = Path(source_root)
        self._copy_images = copy_images

    @Slot()
    def run(self) -> None:
        try:
            project = Project.open(self._project_path)
            image_paths = _collect_image_paths(self._source_root)
            if not image_paths:
                self.failed.emit("No supported image files were found.")
                return

            copied_count = 0
            referenced_count = 0
            imported_count = 0
            canceled = False

            index = project.get_index()
            target_root = project.path / "images"
            if self._copy_images:
                target_root.mkdir(exist_ok=True)

            try:
                with index.transaction():
                    total = len(image_paths)
                    for offset, image_path in enumerate(image_paths, start=1):
                        if self._is_canceled():
                            canceled = True
                            break

                        self.progress.emit(offset, total, f"Importing image {offset}/{total}")

                        if self._copy_images:
                            relative_from_source = image_path.relative_to(self._source_root)
                            destination = target_root / relative_from_source
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            if not destination.exists():
                                shutil.copy2(image_path, destination)
                            rel_path = str(destination.relative_to(project.path).as_posix())
                            source_path = str(image_path.resolve())
                            storage_mode = "copied"
                            copied_count += 1
                        else:
                            rel_path = None
                            source_path = str(image_path.resolve())
                            storage_mode = "reference"
                            referenced_count += 1

                        asset_id = index.upsert_asset(
                            storage_mode=storage_mode,
                            rel_path=rel_path,
                            source_path=source_path,
                        )
                        index.set_annotation_state(
                            asset_id,
                            status="unstarted",
                            has_annotations=False,
                            object_count=0,
                        )
                        imported_count += 1

                counts = index.counts_by_status()
                total_assets = index.total_assets()
            finally:
                index.close()

            self.finished.emit(
                _raw_import_result_payload(
                    canceled=canceled,
                    imported_count=imported_count,
                    copied_count=copied_count,
                    referenced_count=referenced_count,
                    total_assets=total_assets,
                    counts=counts,
                )
            )
        except Exception as exc:
            self.failed.emit(f"Raw image import failed:\n{exc}")
