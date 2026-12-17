from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from itertools import islice
from pathlib import Path, PureWindowsPath
import shutil
from threading import Event
from typing import Any, Callable, Iterable, Iterator, Literal, TypeVar
from uuid import UUID

from visverity.projects.project import Project
from visverity.projects.index_models import MediaRecord
from visverity.projects.media_roots import MediaRoots, find_duplicate_sources
from visverity.projects.media_paths import media_relative_path
from visverity.projects.project_index import ProjectIndex
from visverity.services.runtime_jobs import BaseWorker
from PySide6.QtCore import Signal

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
DatasetSplit = Literal["train", "val", "test"]
_Item = TypeVar("_Item")
_Result = TypeVar("_Result")


def portable_import_path(value: str) -> str:
    """Validate a relative path that can be used on supported platforms."""
    path = media_relative_path(value)
    for part in path.parts:
        if (
            PureWindowsPath(part).is_reserved()
            or part.endswith((" ", "."))
            or any(ord(char) < 32 or char in '<>:"|?*' for char in part)
        ):
            raise ValueError(f"Image path is not portable across platforms: {value!r}")
    return path.as_posix()


class ImportBatch:
    """Own new project paths created by one import operation."""

    def __init__(self, project: Project, import_id: UUID, *, is_linked: bool) -> None:
        self.project = project
        self.import_id = import_id
        self.is_linked = is_linked
        self._created: list[Path] = []
        self.annotation_dir = (
            project.annotations_dir
            / ("linked" if is_linked else "imports")
            / str(import_id)
        )
        self.media_dir = project.media_dir / "imports" / str(import_id)

    def prepare(self) -> None:
        """Create isolated directories; never reuse an existing import directory."""
        for directory in (
            [self.annotation_dir]
            if self.is_linked
            else [self.annotation_dir, self.media_dir]
        ):
            base = (
                self.project.annotations_dir
                if directory == self.annotation_dir
                else self.project.media_dir
            )
            parent = directory.parent
            if not base.resolve().is_relative_to(
                self.project.path.resolve()
            ) or not parent.resolve().is_relative_to(base.resolve()):
                raise ValueError(f"Import directory escapes the project: {parent}")
            parent.mkdir(parents=True, exist_ok=True)
            directory.mkdir()
            self._created.append(directory)

    def write(self, record: MediaRecord, source: Path, annotations: bytes) -> None:
        """Write project-owned annotation data and optionally copy the image."""
        if not self.is_linked:
            destination = self.project.resolve_media_path(record)
            if destination is None:
                raise ValueError(f"Copied media has no destination: {record.id}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as source_file, destination.open("xb") as target:
                shutil.copyfileobj(source_file, target)
            shutil.copystat(source, destination)
        annotation_path = self.project.annotation_path_for_media(record)
        annotation_path.parent.mkdir(parents=True, exist_ok=True)
        with annotation_path.open("xb") as target:
            target.write(annotations)

    def cleanup(self) -> None:
        """Remove only directories created by this import."""
        failures: list[str] = []
        for directory in reversed(self._created):
            try:
                if directory.is_symlink():
                    raise ValueError(f"Import directory became a symlink: {directory}")
                shutil.rmtree(directory)
            except (OSError, ValueError) as exc:
                failures.append(f"{directory}: {exc}")
        if failures:
            raise RuntimeError("; ".join(failures))

    def oxen_paths(self) -> list[str]:
        """Return the project-owned directories created by this import."""
        return [str(path) for path in self._created]


@contextmanager
def importing_batch(
    project: Project,
    index: ProjectIndex,
    import_id: UUID,
    *,
    source_root: Path,
    is_linked: bool,
    source_paths: list[str],
    confirmed_duplicates: set[Path],
) -> Iterator[ImportBatch]:
    """Reserve the index and roll back owned files when an import fails."""
    batch = ImportBatch(project, import_id, is_linked=is_linked)
    roots = MediaRoots(project.uuid)
    existing_roots: dict[UUID, Path] | None = None
    mapping_written = False
    try:
        with index.transaction():
            index.reserve_transaction_write()
            existing_roots = roots.load()
            duplicates = find_duplicate_sources(
                index, existing_roots, source_root, source_paths
            )
            if not duplicates.issubset(confirmed_duplicates):
                raise ValueError("Image sources changed during import. Try again.")
            batch.prepare()
            yield batch
            roots.add(import_id, source_root, expected_roots=existing_roots)
            mapping_written = True
    except Exception as exc:
        cleanup_errors: list[str] = []
        if mapping_written:
            try:
                roots.remove(import_id, expected_root=source_root)
            except (OSError, RuntimeError, ValueError) as cleanup_exc:
                cleanup_errors.append(f"source mapping: {cleanup_exc}")
        try:
            batch.cleanup()
        except (OSError, RuntimeError, ValueError) as cleanup_exc:
            cleanup_errors.append(f"project files: {cleanup_exc}")
        if cleanup_errors:
            raise RuntimeError(
                f"{exc}\nImport cleanup failed: {'; '.join(cleanup_errors)}"
            ) from exc
        raise


def parallel_import_map(
    function: Callable[[_Item], _Result], items: Iterable[_Item], *, workers: int = 4
) -> Iterator[_Result]:
    iterator = iter(items)
    with ThreadPoolExecutor(
        max_workers=workers, thread_name_prefix="import-io"
    ) as pool:
        pending = deque(
            pool.submit(function, item) for item in islice(iterator, workers * 2)
        )
        while pending:
            result = pending.popleft().result()
            try:
                item = next(iterator)
            except StopIteration:
                pass
            else:
                pending.append(pool.submit(function, item))
            yield result


class ImportWorkerBase(BaseWorker):
    duplicateSourcesFound = Signal(object)

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project
        self.stage_with_oxen = False
        self.duplicate_confirmation_enabled = False
        self._confirmation_event = Event()
        self._duplicates_accepted = False

    def respond_to_duplicates(self, accepted: bool) -> None:
        """Release a worker waiting for the GUI's duplicate-source decision."""
        self._duplicates_accepted = accepted
        self._confirmation_event.set()

    def confirm_duplicate_sources(
        self, index: ProjectIndex, source_root: Path, source_paths: list[str]
    ) -> set[Path]:
        """Ask before importing repeated active source paths, outside a write transaction."""
        roots = MediaRoots(self.project.uuid).load()
        duplicates = find_duplicate_sources(index, roots, source_root, source_paths)
        if not duplicates:
            return duplicates
        if not self.duplicate_confirmation_enabled:
            raise ValueError("Duplicate image sources require confirmation.")
        self._confirmation_event.clear()
        self.duplicateSourcesFound.emit(sorted(str(path) for path in duplicates))
        self._confirmation_event.wait()
        if not self._duplicates_accepted:
            raise InterruptedError("Import canceled; no images were imported.")
        return duplicates

    def _is_canceled(self) -> bool:
        return bool(self._is_cancelled)

    def _complete_import(self, project: Project, payload: dict[str, Any]) -> None:
        payload["project_path"] = str(project.path)
        if self.stage_with_oxen:
            self.progress.emit(0, 0, "Exporting project index...")
            try:
                project.archive_project_index(progress=self.progress.emit)
            except Exception as exc:
                raise RuntimeError(
                    f"Files were imported, but the project index could not be archived: {exc}"
                ) from exc
            paths = payload.get("oxen_paths")
            targets = (
                [project.path / path for path in paths]
                if paths
                else [project.media_dir, project.annotations_dir]
            )
            payload["oxen_stage_paths"] = [
                str(target)
                for target in [
                    *targets,
                    project.project_descriptor_path,
                    project.oxenignore_path,
                    project.metadata_dir,
                ]
            ]
        self.finished.emit(payload)
