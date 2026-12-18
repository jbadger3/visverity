"""Machine-local locations for project media sources."""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, Iterator, Mapping
from uuid import UUID

import orjson
from PySide6.QtCore import QLockFile

from visverity.app_support.paths import get_app_data_dir
from visverity.projects.index_archive import write_json
from visverity.projects.media_paths import (
    linked_source_relative_path,
    media_relative_path,
)

if TYPE_CHECKING:
    from visverity.projects.index_models import MediaRecord
    from visverity.projects.project_index import ProjectIndex

_lock = RLock()


class MediaRootMappingUncertain(RuntimeError):
    """A failed mapping update could not be safely rolled back."""


class MediaRootMappingChanged(ValueError):
    """A source mapping changed since it was read."""


class SourceRoots(dict[UUID, Path]):
    """Source roots and optional legacy source prefixes to strip."""

    def __init__(
        self,
        roots: Mapping[UUID, Path] | None = None,
        prefixes: Mapping[UUID, str] | None = None,
    ) -> None:
        super().__init__(roots if roots is not None else {})
        self.prefixes = dict(prefixes if prefixes is not None else {})

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, dict):
            return NotImplemented
        return super().__eq__(other) and (
            not isinstance(other, SourceRoots) or self.prefixes == other.prefixes
        )

    def __ne__(self, other: object) -> bool:
        return not self == other


def mapped_source_relative(
    roots: Mapping[UUID, Path], import_id: UUID, relative: Path
) -> Path:
    """Apply a legacy prefix mapping without changing stored project paths."""
    prefix = roots.prefixes.get(import_id) if isinstance(roots, SourceRoots) else None
    if prefix is None:
        return relative
    if len(relative.parts) < 2 or relative.parts[0] != prefix:
        raise ValueError(
            f"Media source path does not match its saved prefix: {relative}"
        )
    return Path(*relative.parts[1:])


class MediaRoots:
    """Persist local source locations independently of the project index."""

    def __init__(self, project_uuid: UUID) -> None:
        self._path = get_app_data_dir() / "media-roots" / f"{project_uuid}.json"

    def load(self) -> SourceRoots:
        """Return source locations, including locations currently unavailable."""
        with _lock:
            return self._load()

    def set(self, source_uuid: UUID, root: Path) -> None:
        """Set a source location without requiring the source to be online."""
        root = Path(root)
        if not root.is_absolute() or "\0" in str(root):
            raise ValueError(f"Media source root must be an absolute path: {root}")
        with self._write_lock():
            roots = self._load()
            roots[source_uuid] = root
            roots.prefixes.pop(source_uuid, None)
            self._write(roots)

    def add(
        self,
        source_uuid: UUID,
        root: Path,
        *,
        expected_roots: Mapping[UUID, Path] | None = None,
    ) -> None:
        """Publish a new source without replacing an existing mapping."""
        root = Path(root)
        if not root.is_absolute() or "\0" in str(root):
            raise ValueError(f"Media source root must be an absolute path: {root}")
        with self._write_lock():
            roots = self._load()
            if expected_roots is not None and roots != expected_roots:
                raise MediaRootMappingChanged(
                    "Media source mappings changed during import. Try again."
                )
            if source_uuid in roots:
                raise ValueError(f"Media source already exists: {source_uuid}")
            updated = SourceRoots(roots, roots.prefixes)
            updated[source_uuid] = root
            try:
                self._write(updated)
            except OSError as exc:
                try:
                    if self._load().get(source_uuid) == root:
                        self._write(roots)
                except (OSError, ValueError) as cleanup_exc:
                    raise RuntimeError(
                        f"Failed to publish media source: {exc}; "
                        f"failed to restore mappings: {cleanup_exc}"
                    ) from exc
                raise

    def replace_if_unchanged(
        self,
        source_uuid: UUID,
        root: Path,
        *,
        expected_root: Path | None,
        expected_roots: Mapping[UUID, Path] | None = None,
        source_prefix: str | None = None,
    ) -> bool:
        """Replace a source mapping unless another process changed it."""
        root = Path(root)
        if not root.is_absolute() or "\0" in str(root):
            raise ValueError(f"Media source root must be an absolute path: {root}")
        if source_prefix is not None and (
            len(media_relative_path(source_prefix).parts) != 1
        ):
            raise ValueError(f"Invalid source prefix: {source_prefix}")
        with self._write_lock():
            roots = self._load()
            if roots.get(source_uuid) != expected_root or (
                expected_roots is not None and roots != expected_roots
            ):
                raise MediaRootMappingChanged(
                    "The media source mapping changed while relinking. Try again."
                )
            if (
                expected_root == root
                and roots.prefixes.get(source_uuid) == source_prefix
            ):
                return False
            updated = SourceRoots(roots, roots.prefixes)
            updated[source_uuid] = root
            if source_prefix is None:
                updated.prefixes.pop(source_uuid, None)
            else:
                updated.prefixes[source_uuid] = source_prefix
            try:
                self._write(updated)
            except OSError as exc:
                try:
                    if self._load().get(source_uuid) == root:
                        self._write(roots)
                except (OSError, ValueError) as cleanup_exc:
                    raise MediaRootMappingUncertain(
                        f"Failed to relink media source: {exc}; "
                        f"failed to restore mappings: {cleanup_exc}"
                    ) from exc
                raise
            return True

    def remove(self, source_uuid: UUID, *, expected_root: Path) -> None:
        """Remove an import mapping only if it still has the expected root."""
        with self._write_lock():
            roots = self._load()
            if roots.get(source_uuid) != expected_root:
                raise ValueError(f"Media source mapping changed: {source_uuid}")
            del roots[source_uuid]
            roots.prefixes.pop(source_uuid, None)
            self._write(roots)

    @contextmanager
    def _write_lock(self) -> Iterator[None]:
        with _lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            lock = QLockFile(str(self._path.with_suffix(".lock")))
            lock.setStaleLockTime(0)
            if not lock.tryLock(5000):
                raise RuntimeError(f"Media source mappings are locked: {self._path}")
            try:
                yield
            finally:
                lock.unlock()

    def _write(self, roots: SourceRoots) -> None:
        payload = {
            "version": 2 if roots.prefixes else 1,
            "sources": {str(source): str(path) for source, path in roots.items()},
        }
        if roots.prefixes:
            payload["source_prefixes"] = {
                str(source): prefix for source, prefix in roots.prefixes.items()
            }
        write_json(self._path, payload)

    def _load(self) -> SourceRoots:
        try:
            content = self._path.read_bytes()
        except FileNotFoundError:
            return SourceRoots()
        try:
            payload = orjson.loads(content)
            if (
                not isinstance(payload, dict)
                or type(payload.get("version")) is not int
                or payload["version"] not in (1, 2)
                or not isinstance(payload.get("sources"), dict)
            ):
                raise ValueError("unrecognized media roots format")
            roots = SourceRoots()
            for source, value in payload["sources"].items():
                if not isinstance(source, str) or not isinstance(value, str):
                    raise ValueError("source IDs and paths must be strings")
                source_uuid = UUID(source)
                if str(source_uuid) != source:
                    raise ValueError("source ID must be a canonical UUID")
                root = Path(value)
                if not root.is_absolute() or "\0" in value:
                    raise ValueError("source root must be an absolute path")
                roots[source_uuid] = root
            prefixes = payload.get("source_prefixes", {})
            if not isinstance(prefixes, dict):
                raise ValueError("source prefixes must be an object")
            if payload["version"] == 1 and prefixes:
                raise ValueError("source prefixes require media roots version 2")
            for source, prefix in prefixes.items():
                if not isinstance(source, str) or not isinstance(prefix, str):
                    raise ValueError("source prefixes must be strings")
                source_uuid = UUID(source)
                if (
                    str(source_uuid) != source
                    or source_uuid not in roots
                    or len(media_relative_path(prefix).parts) != 1
                ):
                    raise ValueError("invalid source prefix")
                roots.prefixes[source_uuid] = prefix
            return roots
        except (orjson.JSONDecodeError, ValueError) as exc:
            raise ValueError(f"Invalid media roots file {self._path}: {exc}") from exc


def find_duplicate_sources(
    index: "ProjectIndex",
    roots: Mapping[UUID, Path],
    source_root: Path,
    source_paths: list[str],
    *,
    exclude_import_id: UUID | None = None,
    include_repeated: bool = True,
    deleted: bool = False,
) -> set[Path]:
    """Find repeated source files and previously imported samples."""
    incoming = [
        (source_root / media_relative_path(path)).resolve() for path in source_paths
    ]
    duplicates = (
        {path for path, count in Counter(incoming).items() if count > 1}
        if include_repeated
        else set()
    )
    candidates = set(incoming)
    duplicates.update(
        find_matching_imported_sources(
            index,
            roots,
            candidates,
            deleted=deleted,
            exclude_import_id=exclude_import_id,
        ).keys()
    )
    return duplicates


def find_matching_imported_sources(
    index: "ProjectIndex",
    roots: Mapping[UUID, Path],
    candidates: set[Path],
    *,
    deleted: bool,
    exclude_import_id: UUID | None = None,
) -> dict[Path, list[MediaRecord]]:
    """Map resolved source paths to imported records matching their deletion state."""
    matches: dict[Path, list[MediaRecord]] = {}
    for record in index.imported_source_records(deleted=deleted):
        try:
            import_id = UUID(record.import_id or "")
        except ValueError as exc:
            raise ValueError(f"Invalid import ID for media {record.id}") from exc
        if import_id == exclude_import_id:
            continue
        root = roots.get(import_id)
        if root is None:
            continue
        if record.is_linked:
            relative = linked_source_relative_path(record)
        else:
            rel_path = media_relative_path(record.rel_path)
            if rel_path.parts[:3] != (
                "media",
                "imports",
                str(import_id),
            ):
                continue
            logical = media_relative_path(record.logical_path)
            if len(logical.parts) < 2:
                raise ValueError(f"Invalid imported logical path for media {record.id}")
            relative = Path(*logical.parts[1:])
        source = (root / mapped_source_relative(roots, import_id, relative)).resolve()
        if source in candidates:
            matches.setdefault(source, []).append(record)
    return matches
