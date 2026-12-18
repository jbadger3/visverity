from __future__ import annotations

from collections import Counter, deque
from collections.abc import Hashable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
import logging
from pathlib import Path, PureWindowsPath
import shutil
from threading import Event
from typing import Any, Callable, Iterable, Iterator, Literal, Sequence, TypeVar
from uuid import UUID, uuid4

import orjson
from PySide6.QtCore import Signal

from visverity.annotation.codecs import annotation_to_json
from visverity.annotation.types import (
    Annotation,
    AnnotationType,
    KeypointsAnnotation,
    annotation_count_key,
)
from visverity.importers.source import ImportClass, ImportImage, ImportSource
from visverity.projects.index_models import MediaRecord
from visverity.projects.media_paths import media_relative_path
from visverity.projects.media_roots import (
    MediaRoots,
    find_duplicate_sources,
    find_matching_imported_sources,
)
from visverity.projects.project import Project, ProjectAccessMode
from visverity.projects.project_index import ImportedClassCountBatch, ProjectIndex
from visverity.services.runtime_jobs import BaseWorker

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
DatasetSplit = Literal["train", "val", "test"]
DeletedSourceAction = Literal["skip", "reimport", "cancel"]
DeletedSourceMatches = dict[Path, list[MediaRecord]]
_Item = TypeVar("_Item")
_Result = TypeVar("_Result")
_COPY_WORKERS = 4
_ANNOTATION_WRITE_WORKERS = 2
_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ImportExecution:
    """Shared result data from importing a sequence of image work items."""

    imported_count: int
    copied_count: int
    reimported_count: int
    skipped_deleted_count: int
    total_media: int
    counts: dict[str, int]
    classes: list[dict[str, Any]]
    oxen_paths: list[str]


def _keypoint_definition(
    metadata: Mapping[str, Any], name: str
) -> tuple[tuple[str, ...], frozenset[tuple[int, int]] | None] | None:
    names = metadata.get("keypoints")
    if names is None or names == []:
        if metadata.get("skeleton") in (None, []):
            return None
        raise ValueError(f"Keypoint skeleton for class {name!r} has no names.")
    if (
        not isinstance(names, list)
        or not names
        or any(not isinstance(point, str) or not point.strip() for point in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError(f"Invalid keypoint names for class {name!r}.")
    if metadata.get("skeleton") is None:
        return tuple(names), None
    skeleton = metadata["skeleton"]
    if not isinstance(skeleton, list):
        raise ValueError(f"Invalid keypoint skeleton for class {name!r}.")
    edges: set[tuple[int, int]] = set()
    for edge in skeleton:
        if (
            not isinstance(edge, (list, tuple))
            or len(edge) != 2
            or any(
                isinstance(point, bool)
                or not isinstance(point, int)
                or not 1 <= point <= len(names)
                for point in edge
            )
            or edge[0] == edge[1]
        ):
            raise ValueError(f"Invalid keypoint skeleton for class {name!r}.")
        pair = (min(edge), max(edge))
        if pair in edges:
            raise ValueError(f"Duplicate keypoint skeleton edge for class {name!r}.")
        edges.add(pair)
    return tuple(names), frozenset(edges)


def _merge_import_classes(
    index: ProjectIndex, classes: Sequence[ImportClass]
) -> tuple[dict[int, int], dict[int, int | None]]:
    existing = index.list_classes()
    by_name = {record.name: record for record in existing}
    if len(by_name) != len(existing):
        raise ValueError("Project contains ambiguous duplicate class names.")
    used_ids = {record.id for record in existing}
    mapping: dict[int, int] = {}
    keypoint_limits: dict[int, int | None] = {}
    seen_names: set[str] = set()
    for source_class in classes:
        source_id = source_class.source_id
        name = source_class.name
        if isinstance(source_id, bool) or not isinstance(source_id, int):
            raise ValueError("Each imported class must have an integer source ID.")
        if not isinstance(name, str) or not name:
            raise ValueError(f"Imported class {source_id} must have a name.")
        if source_id in mapping or name in seen_names:
            raise ValueError(f"Duplicate imported class ID or name: {name}")
        seen_names.add(name)
        definition = _keypoint_definition(source_class.metadata, name)
        match = by_name.get(name)
        if match is not None:
            if match.is_archived:
                raise ValueError(f"Imported class matches an archived class: {name}")
            has_keypoints = index.class_has_annotations(
                match.id, AnnotationType.KEYPOINTS
            )
            if definition is None:
                if has_keypoints or any(
                    match.metadata.get(key) not in (None, [])
                    for key in ("keypoints", "skeleton")
                ):
                    keypoint_limits[match.id] = None
            else:
                existing_definition = _keypoint_definition(match.metadata, name)
                if existing_definition is None:
                    if has_keypoints:
                        raise ValueError(
                            f"Cannot assign a keypoint definition to class {name!r}: "
                            "existing keypoints have no verified definition."
                        )
                    additions = {
                        key: source_class.metadata[key]
                        for key in ("keypoints", "skeleton")
                        if source_class.metadata.get(key) is not None
                    }
                    index.add_imported_class_metadata(match.id, additions)
                else:
                    old_names, old_edges = existing_definition
                    new_names, new_edges = definition
                    if old_names != new_names or (
                        old_edges is not None
                        and new_edges is not None
                        and old_edges != new_edges
                    ):
                        raise ValueError(
                            f"Conflicting keypoint definition for class {name!r}."
                        )
                    if old_edges is None and new_edges is not None:
                        if has_keypoints:
                            raise ValueError(
                                f"Cannot add a keypoint skeleton to class {name!r}: "
                                "existing keypoints have no verified skeleton."
                            )
                        index.add_imported_class_metadata(
                            match.id, {"skeleton": source_class.metadata["skeleton"]}
                        )
                keypoint_limits[match.id] = len(definition[0])
            mapping[source_id] = match.id
            continue
        class_id = source_id
        if class_id in used_ids:
            class_id = max(used_ids, default=0) + 1
        color = source_class.color
        if color is not None and not isinstance(color, str):
            raise ValueError(f"Invalid color for imported class: {name}")
        index.insert_imported_class(
            class_id=class_id,
            name=name,
            color=color,
            metadata=dict(source_class.metadata),
        )
        used_ids.add(class_id)
        mapping[source_id] = class_id
        if definition is not None:
            keypoint_limits[class_id] = len(definition[0])
    return mapping, keypoint_limits


def _validate_imported_keypoints(
    annotation: Annotation, keypoint_limits: Mapping[int, int | None]
) -> None:
    if not isinstance(annotation, KeypointsAnnotation):
        return
    if annotation.class_id not in keypoint_limits:
        return
    count = keypoint_limits[annotation.class_id]
    if count is None:
        raise ValueError(
            f"Cannot import keypoints for class {annotation.class_id}: "
            "the incoming keypoint definition is missing."
        )
    if len(annotation.keypoints) != count:
        raise ValueError(
            f"Keypoint count for class {annotation.class_id} does not match "
            "its imported definition."
        )


def _copy_import_media(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as source_file, destination.open("xb") as target:
        shutil.copyfileobj(source_file, target)
    shutil.copystat(source, destination)


def _write_import_annotations(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as target:
        target.write(payload)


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


def _validate_import_images(
    source_root: Path, images: Sequence[ImportImage], *, copy_media: bool
) -> None:
    if not source_root.is_absolute() or not source_root.is_dir():
        raise ValueError(
            f"Import source root must be an absolute directory: {source_root}"
        )
    resolved_root = source_root.resolve()
    for image in images:
        relative = media_relative_path(portable_import_path(image.source_relative_path))
        logical = media_relative_path(portable_import_path(image.logical_path))
        if not image.source_path.is_absolute() or not image.source_path.is_file():
            raise ValueError(
                f"Import image is not an absolute file: {image.source_path}"
            )
        source = image.source_path.resolve()
        if not source.is_relative_to(resolved_root):
            raise ValueError(
                f"Import image is outside the source root: {image.source_path}"
            )
        candidate = source_root / relative
        if candidate != image.source_path and candidate.resolve() != source:
            raise ValueError(
                f"Import source path does not match its relative path: "
                f"{image.source_path}, {image.source_relative_path!r}"
            )
        if copy_media and (
            len(logical.parts) < 2 or Path(*logical.parts[1:]) != relative
        ):
            raise ValueError(
                f"Copied import logical path does not match its source path: "
                f"{image.logical_path!r}, {image.source_relative_path!r}"
            )


class ImportBatch:
    """Own new project paths created by one import operation."""

    def __init__(self, project: Project, import_id: UUID, *, is_linked: bool) -> None:
        self.project = project
        self.import_id = import_id
        self.is_linked = is_linked
        self._created: list[Path] = []
        self._namespace_ids: set[UUID] = set()
        self._retire_after_commit: set[Path] = set()
        self._copy_pool: ThreadPoolExecutor | None = None
        self._pending_copies: deque[Future[None]] = deque()
        self._annotation_pool: ThreadPoolExecutor | None = None
        self._pending_annotations: deque[Future[None]] = deque()

    def prepare(self, *, create_default_namespace: bool = True) -> None:
        """Create isolated directories; never reuse an existing import directory."""
        if create_default_namespace:
            self.prepare_namespace(self.import_id, is_linked=self.is_linked)
        if not self.is_linked:
            self._copy_pool = ThreadPoolExecutor(
                max_workers=_COPY_WORKERS, thread_name_prefix="import-copy"
            )
        self._annotation_pool = ThreadPoolExecutor(
            max_workers=_ANNOTATION_WRITE_WORKERS, thread_name_prefix="import-jsonl"
        )

    def prepare_namespace(self, import_id: UUID, *, is_linked: bool) -> None:
        """Create isolated storage directories for one imported media namespace."""
        annotation_dir = (
            self.project.annotations_dir
            / ("linked" if is_linked else "imports")
            / str(import_id)
        )
        media_dir = self.project.media_dir / "imports" / str(import_id)
        for directory in [annotation_dir] if is_linked else [annotation_dir, media_dir]:
            base = (
                self.project.annotations_dir
                if directory == annotation_dir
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
        self._namespace_ids.add(import_id)

    def retire_after_commit(self, path: Path | None) -> None:
        if path is not None:
            self._retire_after_commit.add(path)

    def retire_old_files(self) -> None:
        """Remove replaced project-owned files only after the index commits."""
        project_root = self.project.path.resolve()
        for path in self._retire_after_commit:
            if path.is_symlink():
                raise ValueError(f"Refusing to remove unsafe import path: {path}")
            if not path.exists():
                continue
            if not path.resolve().is_relative_to(project_root):
                raise ValueError(f"Refusing to remove unsafe import path: {path}")
            path.unlink()

    def write(
        self, record: MediaRecord, source: Path, annotations: bytes | Iterable[bytes]
    ) -> None:
        """Write project-owned annotation data and optionally copy the image."""
        if not self.is_linked:
            destination = self.project.resolve_media_path(record)
            if destination is None:
                raise ValueError(f"Copied media has no destination: {record.id}")
            if self._copy_pool is None:
                raise RuntimeError("Import copy pool is not running")
            if len(self._pending_copies) >= _COPY_WORKERS * 2:
                self._pending_copies.popleft().result()
            self._pending_copies.append(
                self._copy_pool.submit(_copy_import_media, source, destination)
            )
        annotation_path = self.project.annotation_path_for_media(record)
        if self._annotation_pool is None:
            raise RuntimeError("Import annotation pool is not running")
        if len(self._pending_annotations) >= _ANNOTATION_WRITE_WORKERS * 2:
            self._pending_annotations.popleft().result()
        payload = (
            annotations if isinstance(annotations, bytes) else b"".join(annotations)
        )
        self._pending_annotations.append(
            self._annotation_pool.submit(
                _write_import_annotations, annotation_path, payload
            )
        )

    def write_source_annotations(
        self,
        index: ProjectIndex,
        record: MediaRecord,
        source_path: Path,
        source: ImportSource,
        source_image_id: Hashable,
        category_ids: dict[int, int],
        imported_counts: ImportedClassCountBatch,
        keypoint_limits: Mapping[int, int | None],
    ) -> None:
        """Translate and write one image's annotations while updating its counts."""
        counts: Counter[tuple[str, int]] = Counter()
        has_annotations = False

        def encoded_annotations() -> Iterator[bytes]:
            nonlocal has_annotations
            for annotation in source.annotations_for_image(
                source_image_id, record.id, category_ids
            ):
                _validate_imported_keypoints(annotation, keypoint_limits)
                has_annotations = True
                counts[annotation_count_key(annotation)] += 1
                yield orjson.dumps(annotation_to_json(annotation)) + b"\n"

        self.write(record, source_path, encoded_annotations())
        imported_counts.add(record.id, counts)
        index.set_annotation_state(
            record.id, status="done" if has_annotations else "unstarted"
        )

    def write_reimported_source_annotations(
        self,
        index: ProjectIndex,
        record: MediaRecord,
        source_path: Path,
        source: ImportSource,
        source_image_id: Hashable,
        category_ids: dict[int, int],
        keypoint_limits: Mapping[int, int | None],
    ) -> None:
        """Replace one restored image's annotation file and index counts."""
        counts: Counter[tuple[str, int]] = Counter()
        has_annotations = False

        def encoded_annotations() -> Iterator[bytes]:
            nonlocal has_annotations
            for annotation in source.annotations_for_image(
                source_image_id, record.id, category_ids
            ):
                _validate_imported_keypoints(annotation, keypoint_limits)
                has_annotations = True
                counts[annotation_count_key(annotation)] += 1
                yield orjson.dumps(annotation_to_json(annotation)) + b"\n"

        self.write(record, source_path, encoded_annotations())
        index.replace_media_class_counts(record.id, counts)
        index.set_annotation_state(
            record.id, status="done" if has_annotations else "unstarted"
        )

    def finish_writes(self) -> None:
        """Wait for annotation writes and image copies before commit."""
        while self._pending_annotations:
            self._pending_annotations.popleft().result()
        while self._pending_copies:
            self._pending_copies.popleft().result()
        if self._annotation_pool is not None:
            self._annotation_pool.shutdown(wait=True)
            self._annotation_pool = None
        if self._copy_pool is not None:
            self._copy_pool.shutdown(wait=True)
            self._copy_pool = None

    def _abort_writes(self) -> None:
        for futures in (self._pending_annotations, self._pending_copies):
            for future in futures:
                future.cancel()
        for pool in (self._annotation_pool, self._copy_pool):
            if pool is not None:
                pool.shutdown(wait=True, cancel_futures=True)
        self._annotation_pool = None
        self._copy_pool = None
        for kind, futures in (
            ("annotation write", self._pending_annotations),
            ("copy", self._pending_copies),
        ):
            while futures:
                future = futures.popleft()
                if not future.cancelled() and (error := future.exception()) is not None:
                    _logger.error(
                        "Additional import %s failed while aborting",
                        kind,
                        exc_info=(type(error), error, error.__traceback__),
                    )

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
    duplicate_source_paths: list[str],
    confirmed_duplicates: set[Path],
    confirmed_deleted_matches: DeletedSourceMatches,
    create_default_namespace: bool,
) -> Iterator[ImportBatch]:
    """Reserve the index and roll back owned files when an import fails."""
    batch = ImportBatch(project, import_id, is_linked=is_linked)
    roots = MediaRoots(project.uuid)
    existing_roots: dict[UUID, Path] | None = None
    written_mappings: list[UUID] = []
    try:
        with index.transaction():
            index.reserve_transaction_write()
            existing_roots = roots.load()
            candidates = {
                (source_root / media_relative_path(path)).resolve()
                for path in source_paths
            }
            deleted_matches = find_matching_imported_sources(
                index, existing_roots, candidates, deleted=True
            )
            expected_matches = {
                path: tuple(sorted(record.id for record in records))
                for path, records in confirmed_deleted_matches.items()
            }
            current_matches = {
                path: tuple(sorted(record.id for record in records))
                for path, records in deleted_matches.items()
            }
            if current_matches != expected_matches:
                raise ValueError("Deleted media changed during import. Try again.")
            duplicates = find_duplicate_sources(
                index,
                existing_roots,
                source_root,
                duplicate_source_paths,
            )
            if not duplicates.issubset(confirmed_duplicates):
                raise ValueError("Image sources changed during import. Try again.")
            batch.prepare(create_default_namespace=create_default_namespace)
            yield batch
            batch.finish_writes()
            expected_roots = existing_roots
            for namespace_id in sorted(batch._namespace_ids, key=str):
                roots.add(namespace_id, source_root, expected_roots=expected_roots)
                written_mappings.append(namespace_id)
                expected_roots = dict(expected_roots)
                expected_roots[namespace_id] = source_root
        try:
            batch.retire_old_files()
        except Exception as exc:
            project.set_access_mode(
                ProjectAccessMode.BLOCKED,
                reason=(
                    f"Reimport committed but old media files could not be retired: "
                    f"{exc}. Reopen the project after resolving the files."
                ),
            )
            raise RuntimeError(
                f"Import committed, but replaced files could not be removed: {exc}"
            ) from exc
    except Exception as exc:
        batch._abort_writes()
        if project.write_block_reason is not None:
            raise
        cleanup_errors: list[str] = []
        for namespace_id in reversed(written_mappings):
            try:
                roots.remove(namespace_id, expected_root=source_root)
            except (OSError, RuntimeError, ValueError) as cleanup_exc:
                cleanup_errors.append(f"source mapping {namespace_id}: {cleanup_exc}")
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
    deletedSourcesFound = Signal(object, bool)

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project
        self.stage_with_oxen = False
        self.duplicate_confirmation_enabled = False
        self._confirmation_event = Event()
        self._duplicates_accepted = False
        self._deleted_source_action: DeletedSourceAction = "cancel"
        self.reimport_overwrites_annotations = False

    def respond_to_duplicates(self, accepted: bool) -> None:
        """Release a worker waiting for the GUI's duplicate-source decision."""
        self._duplicates_accepted = accepted
        self._confirmation_event.set()

    def respond_to_deleted_sources(self, action: DeletedSourceAction) -> None:
        """Release a worker waiting for the deleted-media import decision."""
        self._deleted_source_action = action
        self._confirmation_event.set()

    def confirm_deleted_source_matches(
        self, index: ProjectIndex, source_root: Path, source_paths: list[str]
    ) -> tuple[DeletedSourceAction | None, DeletedSourceMatches]:
        """Ask how to handle imported sources matching deleted project media."""
        roots = MediaRoots(self.project.uuid).load()
        candidates = {
            (source_root / media_relative_path(path)).resolve() for path in source_paths
        }
        matches = find_matching_imported_sources(index, roots, candidates, deleted=True)
        if not matches:
            return None, {}
        if not self.duplicate_confirmation_enabled:
            raise ValueError("Deleted media matches require an import decision.")
        self._confirmation_event.clear()
        self.deletedSourcesFound.emit(
            sorted(str(path) for path in matches),
            self.reimport_overwrites_annotations,
        )
        self._confirmation_event.wait()
        action = self._deleted_source_action
        if action == "cancel":
            raise InterruptedError("Import canceled; no images were imported.")
        return action, matches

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

    def import_media_and_annotations(
        self,
        *,
        source_root: Path,
        images: Sequence[ImportImage],
        source: ImportSource | None,
        copy_media: bool,
        split: DatasetSplit | None,
        progress_label: str,
    ) -> ImportExecution:
        """Run shared duplicate handling, indexing, persistence, and cleanup."""
        _validate_import_images(source_root, images, copy_media=copy_media)
        import_id = uuid4()
        source_paths = [image.source_relative_path for image in images]
        index = self.project.get_index()
        try:
            deleted_action, deleted_matches = self.confirm_deleted_source_matches(
                index, source_root, source_paths
            )
            skipped_sources = (
                set(deleted_matches) if deleted_action == "skip" else set()
            )
            duplicate_source_paths = [
                source_path
                for source_path in source_paths
                if (source_root / source_path).resolve() not in skipped_sources
            ]
            duplicates = self.confirm_duplicate_sources(
                index, source_root, duplicate_source_paths
            )
            create_default_namespace = any(
                (source_root / source_path).resolve() not in skipped_sources
                and not (
                    deleted_action == "reimport"
                    and (source_root / source_path).resolve() in deleted_matches
                )
                for source_path in source_paths
            )
            reimported_count = 0
            imported_count = 0
            skipped_deleted_count = 0
            copied_count = 0
            reimported_sources: set[Path] = set()
            with importing_batch(
                self.project,
                index,
                import_id,
                source_root=source_root,
                is_linked=not copy_media,
                source_paths=source_paths,
                duplicate_source_paths=duplicate_source_paths,
                confirmed_duplicates=duplicates,
                confirmed_deleted_matches=deleted_matches,
                create_default_namespace=create_default_namespace,
            ) as batch:
                with index.import_class_counts(import_id) as imported_counts:
                    class_ids, keypoint_limits = _merge_import_classes(
                        index, source.classes if source is not None else ()
                    )
                    total = len(images)
                    for offset, image in enumerate(images, start=1):
                        if self._is_canceled():
                            raise InterruptedError(
                                "Import canceled; no images were imported."
                            )
                        self.progress.emit(
                            offset, total, f"{progress_label} {offset}/{total}"
                        )
                        source_key = image.source_path.resolve()
                        if source_key in skipped_sources:
                            skipped_deleted_count += 1
                            continue
                        existing_matches = (
                            deleted_matches.get(source_key, [])
                            if deleted_action == "reimport"
                            else []
                        )
                        if existing_matches:
                            if source_key in reimported_sources:
                                skipped_deleted_count += 1
                                continue
                            for old_record in existing_matches:
                                new_import_id = uuid4()
                                batch.prepare_namespace(
                                    new_import_id, is_linked=not copy_media
                                )
                                old_annotation = self.project.annotation_path_for_media(
                                    old_record
                                )
                                old_media = (
                                    self.project.resolve_media_path(old_record)
                                    if not old_record.is_linked
                                    else None
                                )
                                record = index.reimport_deleted_media(
                                    old_record.id,
                                    import_id=new_import_id,
                                    logical_path=image.logical_path,
                                    is_linked=not copy_media,
                                    source_relative_path=image.source_relative_path,
                                    width=image.width,
                                    height=image.height,
                                    split=split,
                                )
                                if source is None:
                                    batch.write(record, image.source_path, b"")
                                else:
                                    if image.annotation_key is None:
                                        raise ValueError(
                                            "Annotated import item has no source key."
                                        )
                                    batch.write_reimported_source_annotations(
                                        index,
                                        record,
                                        image.source_path,
                                        source,
                                        image.annotation_key,
                                        class_ids,
                                        keypoint_limits,
                                    )
                                batch.retire_after_commit(old_annotation)
                                batch.retire_after_commit(old_media)
                                reimported_count += 1
                                copied_count += int(copy_media)
                            reimported_sources.add(source_key)
                            continue

                        record = index.insert_imported_media(
                            import_id=import_id,
                            logical_path=image.logical_path,
                            is_linked=not copy_media,
                            source_relative_path=image.source_relative_path,
                            width=image.width,
                            height=image.height,
                        )
                        if split is not None:
                            index.assign_media_split(record.id, split)
                        if source is None:
                            batch.write(record, image.source_path, b"")
                            index.set_annotation_state(record.id, status="unstarted")
                        else:
                            if image.annotation_key is None:
                                raise ValueError(
                                    "Annotated import item has no source key."
                                )
                            batch.write_source_annotations(
                                index,
                                record,
                                image.source_path,
                                source,
                                image.annotation_key,
                                class_ids,
                                imported_counts,
                                keypoint_limits,
                            )
                        copied_count += int(copy_media)
                        imported_count += 1
                        if self._is_canceled():
                            raise InterruptedError(
                                "Import canceled; no images were imported."
                            )
                batch.finish_writes()
                if self._is_canceled():
                    raise InterruptedError("Import canceled; no images were imported.")
            return ImportExecution(
                imported_count=imported_count + reimported_count,
                copied_count=copied_count,
                reimported_count=reimported_count,
                skipped_deleted_count=skipped_deleted_count,
                total_media=index.summary_stats().total_active_media,
                counts=index.counts_by_status(),
                classes=[record.to_dict() for record in index.list_classes()],
                oxen_paths=batch.oxen_paths(),
            )
        finally:
            index.close()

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
