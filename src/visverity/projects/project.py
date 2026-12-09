"""VisVerity project structure and management."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass, field
import hashlib
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
from threading import RLock

import orjson
from typing import Any, Callable, Iterator
from visverity.annotation.codecs import annotation_from_json, annotation_to_json
from visverity.annotation.types import Annotation
from visverity.projects.format_versions import (
    INDEX_SCHEMA_VERSION,
    PROJECT_FORMATS,
    PROJECT_FORMAT_VERSION,
)
from visverity.projects.project_index import (
    DISCARD_DELETED_ABSENT,
    DISCARD_DELETED_MEDIA,
    DISCARD_DELETED_MEDIA_ABSENT,
    DISCARD_UNCOMMITTED_MEDIA,
    ProjectIndex,
)
from visverity.projects.external_mutation import (
    PROJECT_LOCK_FILENAME,
    acquire_project_lock,
    check_external_mutation,
    release_project_lock,
)
from visverity.projects.index_version import read_index_version
from visverity.projects.migrations.project import (
    check_project_migration_path,
    run_project_migrations,
)
from visverity.projects.migrations.index import check_index_migration_path
from visverity.projects.index_archive import (
    ARCHIVE_FILES,
    ArchiveRecoveryError,
    UnsupportedArchiveVersionError,
    archive_lock,
    recover_archive,
    file_record,
    sync_directory,
    sync_file,
    validate_archive,
    write_json,
)

_logger = logging.getLogger(__name__)
_annotation_locks: dict[Path, RLock] = {}
_annotation_locks_guard = RLock()
_annotation_load_errors: dict[Path, str] = {}
# Identifies a folder as a VisVerity project and stores its format version.
PROJECT_DESCRIPTOR_NAME = ".visverity"
_DELETE_IMAGE_INTENT = "delete-image"


def annotation_entry_missing(path: Path) -> bool:
    """Check absence without treating a dangling ancestor symlink as absence."""
    try:
        path.lstat()
    except FileNotFoundError:
        for parent in path.parents:
            try:
                parent.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(parent.stat().st_mode):
                raise NotADirectoryError(
                    f"Annotation parent is not a directory: {parent}"
                )
        return True
    return False


def _reset_annotation_locks_after_fork() -> None:
    global _annotation_locks, _annotation_locks_guard
    _annotation_locks = {}
    _annotation_locks_guard = RLock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_annotation_locks_after_fork)


class UnsupportedProjectVersionError(ValueError):
    """The project requires a different VisVerity version."""


class ProjectUpgradeRequired(ValueError):
    """An existing project requires explicit upgrade consent before use."""


class ProjectRecoveryRequired(ValueError):
    """A missing or corrupt index requires explicit restoration consent."""


@dataclass(slots=True)
class AnnotationLoadResult:
    annotation_path: Path
    annotations: list[Annotation] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass(slots=True)
class SaveResult:
    annotation_path: Path
    error: str | None = None
    published: bool = False
    load_failed: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass
class Project:
    """Represents a VisVerity project folder.

    A project folder is identified by a versioned .visverity descriptor and the
    required annotations/ and media/ subfolders.

    A project folder contains:
    - .visverity : JSON project descriptor identifying the project format version
    - .oxen/ : optional Oxen version control repository
    - annotations/ : folder containing one JSONL file per media item (one JSON annotation object per line)
    - media/ : root folder for copied source media files
    - metadata/ : folder containing csv files to rehydrate the project index

    Attributes:
        path: Path to the VisVerity project folder.
        classes: List of annotation class definitions.
    """

    path: Path
    classes: list[dict[str, Any]] = field(default_factory=list)
    was_upgraded: bool = field(default=False, init=False)

    @property
    def name(self) -> str:
        """Return the project name, which is the project folder name."""
        return self.path.name

    @property
    def annotations_dir(self) -> Path:
        """Return the annotations subdirectory path."""
        return self.path / "annotations"

    @property
    def media_dir(self) -> Path:
        """Return the media subdirectory path (root for copied source files)."""
        return self.path / "media"

    @property
    def metadata_dir(self) -> Path:
        """Return the metadata subdirectory path."""
        return self.path / "metadata"

    @property
    def index_path(self) -> Path:
        """Return the project_index.sqlite file path."""
        return self.path / "project_index.sqlite"

    @property
    def oxenignore_path(self) -> Path:
        """Return the .oxenignore file path."""
        return self.path / ".oxenignore"

    @property
    def project_descriptor_path(self) -> Path:
        """Return the path to the .visverity JSON project descriptor."""
        return self.path / PROJECT_DESCRIPTOR_NAME

    def validate_project_descriptor(self) -> int:
        """Validate the JSON project descriptor and return its format version.

        Raises:
            ValueError: If the project descriptor is missing or invalid.
            UnsupportedProjectVersionError: If the project format is unsupported.
        """
        try:
            descriptor = orjson.loads(self.project_descriptor_path.read_bytes())
        except (OSError, orjson.JSONDecodeError) as exc:
            raise ValueError(
                f"Invalid VisVerity project descriptor: {self.project_descriptor_path}"
            ) from exc
        if (
            not isinstance(descriptor, dict)
            or type(descriptor.get("version")) is not int
            or descriptor["version"] < 1
        ):
            raise ValueError(
                f"Invalid or unsupported VisVerity project descriptor: {self.project_descriptor_path}"
            )
        if descriptor["version"] not in PROJECT_FORMATS:
            raise UnsupportedProjectVersionError(
                f"Unsupported VisVerity project version {descriptor['version']}: "
                f"{self.project_descriptor_path}. Please update VisVerity to the latest version."
            )
        return descriptor["version"]

    def validate_project_folder(self) -> None:
        """Validate the project descriptor and required project directories.

        Raises:
            ValueError: If the descriptor or required directories are invalid.
        """
        self.validate_project_descriptor()
        if not all(
            directory.is_dir() for directory in (self.annotations_dir, self.media_dir)
        ):
            raise ValueError(
                f"Missing required VisVerity project directories: {self.path}"
            )

    def project_index_valid(self) -> bool:
        """Return whether the existing project index can be opened."""
        try:
            with closing(
                sqlite3.connect(
                    f"{self.index_path.resolve().as_uri()}?mode=ro", uri=True
                )
            ) as connection:
                connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            return True
        except (OSError, sqlite3.Error, ValueError):
            return False

    @property
    def is_project_folder(self) -> bool:
        """Return whether this path is a valid, supported project."""
        try:
            self.validate_project_folder()
        except ValueError:
            return False
        return True

    def initialize(self) -> None:
        if (
            self.project_descriptor_path.exists()
            or self.project_descriptor_path.is_symlink()
        ):
            raise FileExistsError(
                f"Project descriptor already exists: {self.project_descriptor_path}"
            )
        self.path.mkdir(parents=True, exist_ok=True)
        self.annotations_dir.mkdir(exist_ok=True)
        self.media_dir.mkdir(exist_ok=True)
        self.metadata_dir.mkdir(exist_ok=True)
        self.write_oxenignore()
        index = self.get_index()
        index.close()
        self.archive_project_index()
        with self.project_descriptor_path.open("xb") as descriptor_file:
            descriptor_file.write(orjson.dumps({"version": PROJECT_FORMAT_VERSION}))

    def write_oxenignore(self) -> None:
        try:
            contents = self.oxenignore_path.read_bytes()
        except FileNotFoundError:
            contents = b""
        required = (
            self.index_path.name.encode("utf-8"),
            f"{self.index_path.name}-*".encode("utf-8"),
            b"*.sqlite",
            b"*.sqlite-*",
            b".visverity-recovery/",
            PROJECT_LOCK_FILENAME.encode("utf-8"),
            b"*.jsonl.tmp-*",
        )
        existing = set(contents.splitlines())
        missing = [line for line in required if line not in existing]
        if missing:
            with self.oxenignore_path.open("ab") as ignore_file:
                if contents and not contents.endswith((b"\n", b"\r")):
                    ignore_file.write(b"\n")
                ignore_file.write(b"\n".join(missing) + b"\n")

    def get_index(self) -> ProjectIndex:
        """Return an initialized project index instance."""
        with self.annotation_mutation():
            if self.project_descriptor_path.exists():
                if (
                    self.validate_project_descriptor() < PROJECT_FORMAT_VERSION
                    or self.upgrade_pending
                ):
                    raise ProjectUpgradeRequired(
                        f"Upgrade project before editing: {self.path}"
                    )
                recover_archive(self.metadata_dir)
            index = ProjectIndex(self.index_path)
            try:
                index.initialize()
                self._reconcile_pending_annotations(index)
            except Exception:
                index.close()
                raise
            return index

    @contextmanager
    def annotation_mutation(self, media_id: int | None = None) -> Iterator[None]:
        """Serialize annotation and archive operations for a project."""
        del media_id
        key = self.path.resolve()
        check_external_mutation(key)
        with _annotation_locks_guard:
            lock = _annotation_locks.setdefault(key, RLock())
        with lock:
            check_external_mutation(key)
            acquire_project_lock(key)
            try:
                yield
            finally:
                release_project_lock(key)

    def _reconcile_pending_annotations(self, index: ProjectIndex) -> None:
        for media_id in index.pending_annotation_media():
            media = index.get_media(media_id, include_deleted=True)
            if media is None:
                raise ValueError(
                    f"Cannot reconcile pending media {media_id}: not active"
                )
            if not media.rel_path:
                raise ValueError(f"Cannot reconcile pending media {media_id}: no path")
            restore_sha256 = index.pending_restore_sha256(media_id)
            restore_matches = True
            if restore_sha256 == DISCARD_UNCOMMITTED_MEDIA:
                media_path = self.path / media.rel_path
                annotation_path = self.annotation_path_for_image(media_path)
                try:
                    if annotation_entry_missing(media_path):
                        directory = media_path.parent
                        while annotation_entry_missing(directory):
                            directory = directory.parent
                        sync_directory(directory)
                        if not annotation_entry_missing(annotation_path):
                            annotation_path.unlink()
                        directory = annotation_path.parent
                        while annotation_entry_missing(directory):
                            directory = directory.parent
                        sync_directory(directory)
                        with index.transaction():
                            index.purge_media_by_rel_path(media.rel_path)
                    else:
                        if not stat.S_ISREG(media_path.stat().st_mode):
                            raise ValueError("media is not a regular file")
                        if annotation_entry_missing(annotation_path) and (
                            media.object_count
                            or index.has_indexed_annotations(media_id)
                        ):
                            raise ValueError(
                                f"Missing required annotation JSONL: {annotation_path}"
                            )
                        result = self._read_annotations(media_path, None)
                        if not result.ok:
                            raise ValueError(result.error)
                        if not annotation_entry_missing(annotation_path):
                            sync_directory(annotation_path.parent)
                        index.reconcile_annotation_counts(
                            media_id, result.annotations, include_deleted=True
                        )
                except (OSError, ValueError, sqlite3.Error) as exc:
                    raise ValueError(
                        f"Cannot recover uncommitted media discard for {media.rel_path}: {exc}"
                    ) from exc
                continue
            if restore_sha256 == _DELETE_IMAGE_INTENT:
                annotation_path = self.annotation_path_for_image(
                    self.path / media.rel_path
                )
                try:
                    missing = annotation_entry_missing(annotation_path)
                    if not missing:
                        result = self._read_annotations(
                            self.path / media.rel_path, None
                        )
                        if not result.ok:
                            raise ValueError(result.error)
                    else:
                        sync_directory(annotation_path.parent)
                    with index.transaction():
                        if missing and not media.is_deleted:
                            index.delete_media(media_id)
                        index.clear_annotation_pending(media_id)
                except (OSError, ValueError, sqlite3.Error) as exc:
                    raise ValueError(
                        f"Cannot recover image deletion for {annotation_path}: {exc}"
                    ) from exc
                continue
            if restore_sha256 == DISCARD_DELETED_MEDIA_ABSENT:
                media_path = self.path / media.rel_path
                annotation_path = self.annotation_path_for_image(media_path)
                try:
                    if not media.is_deleted:
                        raise ValueError(f"Media {media_id} is not deleted")
                    media_missing = annotation_entry_missing(media_path)
                    annotation_missing = annotation_entry_missing(annotation_path)
                    if media_missing and annotation_missing:
                        index.reconcile_annotation_counts(
                            media_id, [], include_deleted=True
                        )
                        continue
                    if media_missing or annotation_missing:
                        raise ValueError("restored files are not both present")
                    if not stat.S_ISREG(media_path.stat().st_mode):
                        raise ValueError("restored media is not a regular file")
                    with media_path.open("rb") as handle:
                        while handle.read(1024 * 1024):
                            pass
                    result = self._read_annotations(media_path, None)
                    if not result.ok:
                        raise ValueError(result.error)
                    sync_directory(annotation_path.parent)
                    with index.transaction():
                        index.undelete_media(media_id)
                        index.reconcile_annotation_counts(media_id, result.annotations)
                except (OSError, ValueError, sqlite3.Error) as exc:
                    raise ValueError(
                        f"Pending media discard for {media.rel_path} requires explicit "
                        f"reconciliation: {exc}"
                    ) from exc
                continue
            if restore_sha256 == DISCARD_DELETED_MEDIA:
                raise ValueError(
                    f"Pending media discard for {media.rel_path} requires explicit "
                    "reconciliation; media restoration may have been interrupted"
                )
            if restore_sha256 == DISCARD_DELETED_ABSENT:
                if not media.is_deleted:
                    raise ValueError(
                        f"Cannot reconcile deleted discard intent for active media {media_id}"
                    )
                annotation_path = self.annotation_path_for_image(
                    self.path / media.rel_path
                )
                try:
                    missing = annotation_entry_missing(annotation_path)
                except OSError as exc:
                    raise ValueError(
                        f"Cannot inspect pending annotation {annotation_path}: {exc}"
                    ) from exc
                if missing:
                    try:
                        index.reconcile_annotation_counts(
                            media_id, [], include_deleted=True
                        )
                    except Exception as exc:
                        raise ValueError(
                            f"Pending annotation reconciliation failed for {annotation_path}: {exc}"
                        ) from exc
                    continue
            elif restore_sha256 is not None:
                if len(restore_sha256) != 64 or any(
                    char not in "0123456789abcdef" for char in restore_sha256
                ):
                    raise ValueError(
                        f"Unknown pending annotation intent for media {media_id}"
                    )
                if not media.is_deleted:
                    raise ValueError(
                        f"Cannot reconcile restore intent for active media {media_id}"
                    )
                annotation_path = self.annotation_path_for_image(
                    self.path / media.rel_path
                )
                try:
                    payload = annotation_path.read_bytes()
                except FileNotFoundError as exc:
                    try:
                        missing = annotation_entry_missing(annotation_path)
                    except OSError as inspect_exc:
                        raise ValueError(
                            f"Cannot inspect pending restore {annotation_path}: {inspect_exc}"
                        ) from inspect_exc
                    if not missing:
                        raise ValueError(
                            f"Cannot read pending restore {annotation_path}: {exc}"
                        ) from exc
                    try:
                        index.reconcile_annotation_counts(
                            media_id, [], include_deleted=True
                        )
                    except Exception as exc:
                        raise ValueError(
                            f"Pending annotation reconciliation failed for {annotation_path}: {exc}"
                        ) from exc
                    continue
                except OSError as exc:
                    raise ValueError(
                        f"Cannot read pending restore {annotation_path}: {exc}"
                    ) from exc
                restore_matches = hashlib.sha256(payload).hexdigest() == restore_sha256
            result = self._read_annotations(self.path / media.rel_path, index)
            if not result.ok:
                _annotation_load_errors[result.annotation_path.resolve()] = (
                    result.error or ""
                )
                raise ValueError(
                    f"Pending annotation reconciliation failed: {result.error}"
                )
            if media.is_deleted:
                try:
                    result.annotation_path.stat()
                except OSError as exc:
                    raise ValueError(
                        f"Pending annotation reconciliation requires {result.annotation_path}: {exc}"
                    ) from exc
            try:
                if not annotation_entry_missing(result.annotation_path):
                    sync_directory(result.annotation_path.parent)
                with index.transaction():
                    if (
                        restore_sha256 is not None
                        and restore_sha256 != DISCARD_DELETED_ABSENT
                        and restore_matches
                    ):
                        index.restore_media(media)
                    index.reconcile_annotation_counts(
                        media_id, result.annotations, include_deleted=True
                    )
            except Exception as exc:
                raise ValueError(
                    f"Pending annotation reconciliation failed for {result.annotation_path}: {exc}"
                ) from exc

    def pending_media_discard_recoveries(self) -> list[tuple[int, str]]:
        """Discover deleted-media discard intents without modifying the index.

        Missing or historical indexes must be restored or upgraded through
        project opening before local recovery intents can be inspected.
        """
        with self.annotation_mutation():
            if not self.index_path.exists():
                return []
            with closing(
                sqlite3.connect(
                    f"{self.index_path.resolve().as_uri()}?mode=ro", uri=True
                )
            ) as connection:
                if (
                    read_index_version(connection, self.index_path)
                    != INDEX_SCHEMA_VERSION
                ):
                    return []
                return [
                    (int(row[0]), str(row[1]))
                    for row in connection.execute(
                        "SELECT media.id, media.rel_path "
                        "FROM pending_annotation_reconciliation AS pending "
                        "JOIN media ON media.id = pending.media_id "
                        "WHERE pending.restore_sha256 = ? AND media.is_deleted = 1 "
                        "AND media.rel_path IS NOT NULL AND media.rel_path != '' "
                        "ORDER BY media.id",
                        (DISCARD_DELETED_MEDIA,),
                    )
                ]

    def resolve_pending_media_discard(
        self, media_id: int, *, restore_media: bool
    ) -> None:
        """Resolve an interrupted media discard from existing published files.

        When ``restore_media`` is false, the media remains deleted and its
        derived counts are reconciled from the current JSONL (or cleared when
        the deleted media has no JSONL). No source files are modified.
        """
        with self.annotation_mutation(media_id):
            index = ProjectIndex(self.index_path)
            try:
                index.initialize()
                media = index.get_media(media_id, include_deleted=True)
                if media is None or not media.is_deleted:
                    raise ValueError(f"Media {media_id} is not deleted")
                if index.pending_restore_sha256(media_id) != DISCARD_DELETED_MEDIA:
                    raise ValueError(
                        f"Media {media_id} has no recoverable media-discard intent"
                    )
                if not media.rel_path:
                    raise ValueError(f"Media {media_id} has no path")

                media_path = self.path / media.rel_path
                annotation_path = self.annotation_path_for_image(media_path)
                annotations: list[Annotation] = []
                annotation_missing = annotation_entry_missing(annotation_path)
                if annotation_missing:
                    if restore_media and media.object_count:
                        raise ValueError(
                            f"Missing required annotation JSONL: {annotation_path}"
                        )
                else:
                    loaded = self._read_annotations(media_path, None)
                    if not loaded.ok:
                        raise ValueError(loaded.error)
                    annotations = loaded.annotations

                if restore_media:
                    try:
                        media_missing = annotation_entry_missing(media_path)
                        if media_missing or not stat.S_ISREG(media_path.stat().st_mode):
                            raise ValueError(
                                f"Restored media file is missing or not a regular file: {media_path}"
                            )
                        with media_path.open("rb") as handle:
                            handle.read(1)
                    except OSError as exc:
                        raise ValueError(
                            f"Cannot read restored media file {media_path}: {exc}"
                        ) from exc

                sync_directory(annotation_path.parent)
                if restore_media:
                    sync_directory(media_path.parent)

                with index.transaction():
                    if restore_media:
                        index.restore_media(media)
                    index.reconcile_annotation_counts(
                        media_id, annotations, include_deleted=not restore_media
                    )
            finally:
                index.close()

    def load_classes(self) -> list[dict[str, Any]]:
        """Load classes from the project index and cache them on this instance."""
        index = self.get_index()
        try:
            records = index.list_classes()
        finally:
            index.close()

        self.classes = [
            {"id": record.id, "name": record.name, "color": record.color}
            for record in records
        ]
        return self.classes

    def save_classes(self, classes: list[dict[str, Any]]) -> None:
        """Persist the full class set to the project index."""
        with self.annotation_mutation():
            index = self.get_index()
            try:
                index.replace_classes(classes)
            finally:
                index.close()

        self.classes = [dict(class_def) for class_def in classes]

    def save_class_colors(self, colors: dict[int, str]) -> None:
        with self.annotation_mutation():
            index = self.get_index()
            try:
                index.update_class_colors(colors)
            finally:
                index.close()

        for class_def in self.classes:
            color = colors.get(int(class_def["id"]))
            if color is not None:
                class_def["color"] = color

    def annotation_path_for_image(self, image_path: Path | str) -> Path:
        """Return the annotation JSONL path for a given image path, mirroring subdirectory structure under annotations_dir.

        Args:
            image_path: Absolute or relative path to the image file.

        Returns:
            Path to the corresponding JSONL annotation file under annotations_dir.
        """
        path_obj = Path(image_path)
        try:
            try:
                abs_image = path_obj.resolve()
            except OSError:
                abs_image = path_obj

            try:
                abs_media = self.media_dir.resolve()
            except OSError:
                abs_media = self.media_dir

            try:
                rel_within_media = abs_image.relative_to(abs_media)
                return (
                    self.annotations_dir
                    / rel_within_media.parent
                    / f"{path_obj.name}.jsonl"
                )
            except ValueError:
                pass

            try:
                abs_project = self.path.resolve()
            except OSError:
                abs_project = self.path

            try:
                rel_project = abs_image.relative_to(abs_project)
                if len(rel_project.parts) > 1 and rel_project.parts[0] == "media":
                    rel_within_media = Path(*rel_project.parts[1:])
                    return (
                        self.annotations_dir
                        / rel_within_media.parent
                        / f"{path_obj.name}.jsonl"
                    )
                elif len(rel_project.parts) > 0:
                    return (
                        self.annotations_dir
                        / rel_project.parent
                        / f"{path_obj.name}.jsonl"
                    )
            except ValueError:
                pass

            if (
                not path_obj.is_absolute()
                and len(path_obj.parts) > 1
                and path_obj.parts[0] == "media"
            ):
                rel_within_media = Path(*path_obj.parts[1:])
                return (
                    self.annotations_dir
                    / rel_within_media.parent
                    / f"{path_obj.name}.jsonl"
                )
        except Exception:
            pass

        return self.annotations_dir / f"{path_obj.name}.jsonl"

    def load_annotations_for_image(
        self, image_path: Path, *, for_mutation: bool = False
    ) -> AnnotationLoadResult:
        """Load the JSONL annotation payload for a given image path."""
        annotation_path = self.annotation_path_for_image(image_path)
        key = annotation_path.resolve()
        with self.annotation_mutation():
            if for_mutation and key in _annotation_load_errors:
                return AnnotationLoadResult(
                    annotation_path=annotation_path, error=_annotation_load_errors[key]
                )
            try:
                index = self.get_index() if self.index_path.exists() else None
                try:
                    result = self._read_annotations(image_path, index)
                finally:
                    if index is not None:
                        index.close()
            except Exception as exc:
                result = AnnotationLoadResult(
                    annotation_path=annotation_path,
                    error=f"Unable to load annotations: {annotation_path} ({exc})",
                )
            if result.error:
                _annotation_load_errors[key] = result.error
            elif not for_mutation:
                _annotation_load_errors.pop(key, None)
            return result

    def record_annotation_load_failure(self, image_path: Path, error: str) -> None:
        """Latch an annotation load failure until a successful explicit reload."""
        annotation_path = self.annotation_path_for_image(image_path)
        _annotation_load_errors[annotation_path.resolve()] = error

    def _read_annotations(
        self, image_path: Path, index: ProjectIndex | None
    ) -> AnnotationLoadResult:
        annotation_path = self.annotation_path_for_image(image_path)
        try:
            handle = open(annotation_path, "r", encoding="utf-8")
        except FileNotFoundError as exc:
            try:
                missing = annotation_entry_missing(annotation_path)
            except OSError as inspect_exc:
                return AnnotationLoadResult(
                    annotation_path=annotation_path,
                    error=f"Unable to inspect annotations: {annotation_path} ({inspect_exc})",
                )
            if not missing:
                return AnnotationLoadResult(
                    annotation_path=annotation_path,
                    error=f"Unable to load annotations: {annotation_path} ({exc})",
                )
            media = None
            if index is not None:
                try:
                    relative = image_path.resolve().relative_to(self.path.resolve())
                    media = index.find_media_by_rel_path(relative.as_posix())
                except ValueError:
                    pass
            if (
                media is None
                or index is None
                or not index.has_indexed_annotations(media.id)
            ):
                return AnnotationLoadResult(annotation_path=annotation_path)
            return AnnotationLoadResult(
                annotation_path=annotation_path,
                error=f"Missing required annotation JSONL: {annotation_path} ({exc})",
            )
        except Exception as exc:
            _logger.exception("Annotation load failed")
            return AnnotationLoadResult(
                annotation_path=annotation_path,
                error=f"Unable to load annotations: {annotation_path} ({exc})",
            )

        try:
            annotations: list[Annotation] = []
            with handle:
                for line in handle:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    annotations.append(annotation_from_json(orjson.loads(stripped)))
        except Exception as exc:
            _logger.exception("Annotation load failed")
            return AnnotationLoadResult(
                annotation_path=annotation_path,
                annotations=[],
                error=f"Unable to load annotations: {annotation_path} ({exc})",
            )

        return AnnotationLoadResult(
            annotation_path=annotation_path, annotations=annotations
        )

    def save_annotations(
        self, annotation_path: Path, annotations: list[Annotation]
    ) -> SaveResult:
        """Write the JSONL annotation payload for a given annotation path."""
        temporary_path: Path | None = None
        published = False
        try:
            missing_directories: list[Path] = []
            directory = annotation_path.parent
            while not directory.exists():
                missing_directories.append(directory)
                directory = directory.parent
            annotation_path.parent.mkdir(parents=True, exist_ok=True)
            for directory in reversed(missing_directories):
                sync_directory(directory.parent)
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=annotation_path.parent,
                prefix=f"{annotation_path.name}.tmp-",
                delete=False,
            ) as handle:
                temporary_path = Path(handle.name)
                for annotation in annotations:
                    handle.write(orjson.dumps(annotation_to_json(annotation)) + b"\n")
                handle.flush()
                os.fsync(handle.fileno())
            temporary_path.replace(annotation_path)
            published = True
            sync_directory(annotation_path.parent)
        except (OSError, ValueError, TypeError) as exc:
            _logger.exception("Annotation save failed")
            return SaveResult(
                annotation_path=annotation_path,
                error=f"Unable to save annotations: {annotation_path} ({exc})",
                published=published,
            )
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    _logger.exception("Could not remove temporary annotation file")
        return SaveResult(annotation_path=annotation_path, published=True)

    def save_media_annotations(
        self, media_id: int, annotations: list[Annotation]
    ) -> SaveResult:
        """Publish annotations with a durable pending marker and derived counts."""
        with self.annotation_mutation(media_id):
            index = self.get_index()
            try:
                media = index.get_media(media_id)
                if media is None:
                    return SaveResult(
                        annotation_path=self.annotations_dir,
                        error=f"Unknown media_id: {media_id}",
                    )
                if not media.rel_path:
                    return SaveResult(
                        annotation_path=self.annotations_dir,
                        error=f"Media has no path: {media_id}",
                    )
                media_path = self.path / media.rel_path
                current = self.load_annotations_for_image(media_path, for_mutation=True)
                if not current.ok:
                    return SaveResult(
                        annotation_path=current.annotation_path,
                        error=current.error,
                        load_failed=True,
                    )
                class_ids = {record.id for record in index.list_classes()}
                missing_classes = {
                    class_id
                    for annotation in annotations
                    if (class_id := getattr(annotation, "class_id", None)) is not None
                    and class_id not in class_ids
                }
                if missing_classes:
                    return SaveResult(
                        annotation_path=current.annotation_path,
                        error=(
                            f"Cannot save {current.annotation_path}: annotations reference "
                            f"missing classes {sorted(missing_classes)}"
                        ),
                    )
                index.mark_annotation_pending(media_id)
                result = self.save_annotations(current.annotation_path, annotations)
                if not result.ok:
                    return result
                published = self._read_annotations(media_path, index)
                if not published.ok:
                    _annotation_load_errors[current.annotation_path.resolve()] = (
                        published.error or "Unable to load published annotations"
                    )
                    return SaveResult(
                        annotation_path=current.annotation_path,
                        error=published.error,
                        published=True,
                        load_failed=True,
                    )
                try:
                    index.reconcile_annotation_counts(media_id, published.annotations)
                except Exception as exc:
                    return SaveResult(
                        annotation_path=current.annotation_path,
                        error=f"Published annotations but could not reconcile {current.annotation_path}: {exc}",
                        published=True,
                    )
                return result
            finally:
                index.close()

    def list_annotations(self) -> list[Path]:
        """List all annotation JSONL files in the project.

        Returns:
            Sorted list of annotation file paths.
        """
        if not self.annotations_dir.exists():
            return []

        jsonl_files = sorted(self.annotations_dir.rglob("*.jsonl"))
        return jsonl_files

    def delete_image(self, image_path: Path | str) -> None:
        """Remove image media from the index and delete associated annotation files."""
        candidate = Path(image_path)
        try:
            normalized_path = candidate.resolve()
        except OSError:
            normalized_path = candidate

        with self.annotation_mutation():
            load = self.load_annotations_for_image(normalized_path, for_mutation=True)
            if not load.ok:
                raise ValueError(load.error)
            index = self.get_index()
            try:
                rel_path = normalized_path.relative_to(self.path.resolve()).as_posix()
                media = index.find_media_by_rel_path(rel_path)
                has_file = not annotation_entry_missing(load.annotation_path)
                if media is not None and has_file:
                    index.mark_annotation_pending(
                        media.id, restore_sha256=_DELETE_IMAGE_INTENT
                    )
                with index.transaction():
                    index.delete_media_by_rel_path(rel_path)
                    load.annotation_path.unlink(missing_ok=True)
                    if has_file:
                        sync_directory(load.annotation_path.parent)
                    if media is not None and has_file:
                        index.clear_annotation_pending(media.id)
            finally:
                index.close()

    @classmethod
    def open(
        cls,
        project_path: Path | str,
        *,
        progress: Callable[[int, int, str], None] | None = None,
        allow_upgrade: bool = False,
        allow_recovery: bool = False,
    ) -> Project:
        """Open an existing project.

        Args:
            project_path: Path to the VisVerity project folder.
            progress: Optional callback for project index rehydration progress.
            allow_upgrade: Explicit consent to upgrade an older project.
            allow_recovery: Explicit consent to restore unavailable index data.

        Returns:
            Project instance with loaded classes.

        Raises:
            ValueError: If the project descriptor or required directories are invalid.
        """
        path = Path(project_path)
        project = cls(path=path)
        project.validate_project_folder()
        if (
            project.validate_project_descriptor() < PROJECT_FORMAT_VERSION
            or project.upgrade_pending
        ):
            if not allow_upgrade:
                raise ProjectUpgradeRequired(
                    f"Project upgrade required: {path}. Older apps will no longer "
                    "open this project. Commit upgrade changes if using Oxen."
                )
            if not project.project_index_valid() and not allow_recovery:
                raise ProjectRecoveryRequired(
                    f"Index recovery requires confirmation: {path}. Newer unarchived "
                    "index-only changes may be unrecoverable."
                )
            project.upgrade(progress=progress)
        recover_archive(project.metadata_dir)
        if not project.project_index_valid():
            if not allow_recovery:
                raise ProjectRecoveryRequired(
                    f"Index recovery requires confirmation: {path}. Newer unarchived "
                    "index-only changes may be unrecoverable."
                )
            project.rehydrate_project_index(progress=progress)
        project.load_classes()
        return project

    @property
    def upgrade_pending(self) -> bool:
        """Return whether a previously accepted upgrade needs completion."""
        return (self.path / ".visverity-recovery" / "upgrade").exists()

    def upgrade(
        self, *, progress: Callable[[int, int, str], None] | None = None
    ) -> None:
        """Complete an explicitly accepted upgrade, retaining temporary recovery copies.

        An interrupted upgrade resumes from the live index; recovery copies
        remain ignored and are removed only after the new archive validates.
        """
        descriptor_version = self.validate_project_descriptor()
        workspace = self.path / ".visverity-recovery" / "upgrade"
        with archive_lock(self.metadata_dir):
            recover_archive(self.metadata_dir)
            if workspace.is_symlink():
                raise ArchiveRecoveryError(
                    f"Upgrade workspace must not be a symlink: {workspace}"
                )
            if (self.metadata_dir / "manifest.jsonl").exists():
                try:
                    validate_archive(self.metadata_dir, allow_legacy=False)
                except UnsupportedArchiveVersionError:
                    raise
                except ArchiveRecoveryError as exc:
                    _logger.warning(
                        "Upgrade will refresh the unavailable archive: %s", exc
                    )
            ready_path = workspace / "ready.json"
            if ready_path.exists():
                try:
                    ready = orjson.loads(ready_path.read_bytes())
                    if (
                        not isinstance(ready, dict)
                        or type(ready.get("project_format_version")) is not int
                        or ready["project_format_version"] not in PROJECT_FORMATS
                        or ready["project_format_version"] > PROJECT_FORMAT_VERSION
                        or "index" not in ready
                    ):
                        raise ValueError("unrecognized upgrade journal")
                    legacy_journal = set(ready) == {"project_format_version", "index"}
                    if legacy_journal:
                        # Keep the backup filename compatible with pending upgrades.
                        original_descriptor = orjson.loads(
                            (workspace / "marker").read_bytes()
                        )
                        if not isinstance(original_descriptor, dict):
                            raise ValueError("invalid original project descriptor")
                        ready["source_version"] = original_descriptor.get("version")
                        ready["completed_version"] = ready["source_version"]
                        _logger.info("Recognized a legacy pending upgrade journal")
                    source = ready.get("source_version")
                    completed = ready.get("completed_version")
                    if (
                        type(source) is not int
                        or type(completed) is not int
                        or not source <= completed <= ready["project_format_version"]
                    ):
                        raise ValueError("invalid upgrade progress")
                    check_project_migration_path(source, PROJECT_FORMAT_VERSION)
                    saved_index = ready["index"]
                    if saved_index is not None and (
                        not isinstance(saved_index, dict)
                        or saved_index != file_record(workspace / "index.sqlite")
                    ):
                        raise ValueError(
                            "upgrade index copy does not match its journal"
                        )
                except (OSError, ValueError) as exc:
                    raise ArchiveRecoveryError(
                        f"Cannot resume project upgrade from {workspace}: {exc}"
                    ) from exc
                if legacy_journal:
                    write_json(ready_path, ready)
                if saved_index is not None and not self.project_index_valid():
                    if any(
                        Path(f"{self.index_path}{suffix}").exists()
                        for suffix in ("-wal", "-shm")
                    ):
                        raise ArchiveRecoveryError(
                            "Close index readers before restoring the temporary upgrade copy."
                        )
                    with closing(sqlite3.connect(workspace / "index.sqlite")) as saved:
                        read_index_version(saved, workspace / "index.sqlite")
                        if saved.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                            raise ArchiveRecoveryError(
                                "Invalid temporary upgrade index copy."
                            )
                    restoring = workspace / "restore.sqlite"
                    ready["completed_version"] = ready["source_version"]
                    write_json(ready_path, ready)
                    shutil.copyfile(workspace / "index.sqlite", restoring)
                    sync_file(restoring)
                    restoring.replace(self.index_path)
                    sync_directory(self.path)
            else:
                check_project_migration_path(descriptor_version, PROJECT_FORMAT_VERSION)
            if self.project_index_valid():
                with closing(
                    sqlite3.connect(
                        f"{self.index_path.resolve().as_uri()}?mode=ro", uri=True
                    )
                ) as existing:
                    check_index_migration_path(
                        read_index_version(existing, self.index_path),
                        PROJECT_FORMATS[PROJECT_FORMAT_VERSION].index_schema,
                    )
            else:
                validate_archive(
                    self.metadata_dir,
                    allow_legacy=self.validate_project_descriptor() == 1,
                )
            self.write_oxenignore()
            if workspace.exists() and not (workspace / "ready.json").exists():
                shutil.rmtree(workspace)
            workspace.mkdir(parents=True, exist_ok=True)
            if not ready_path.exists():
                shutil.copyfile(self.project_descriptor_path, workspace / "marker")
                sync_file(workspace / "marker")
                index_was_valid = self.project_index_valid()
                if index_was_valid:
                    with closing(sqlite3.connect(self.index_path)) as source:
                        with closing(
                            sqlite3.connect(workspace / "index.sqlite")
                        ) as destination:
                            source.backup(destination)
                    sync_file(workspace / "index.sqlite")
                elif self.index_path.exists():
                    shutil.copyfile(self.index_path, workspace / "corrupt-index.sqlite")
                    sync_file(workspace / "corrupt-index.sqlite")
                previous = workspace / "metadata"
                previous.mkdir(exist_ok=True)
                for name in ARCHIVE_FILES:
                    source_path = self.metadata_dir / name
                    if source_path.is_file():
                        shutil.copyfile(source_path, previous / name)
                        sync_file(previous / name)
                sync_directory(previous)
                write_json(
                    ready_path,
                    {
                        "project_format_version": PROJECT_FORMAT_VERSION,
                        "source_version": descriptor_version,
                        "completed_version": descriptor_version,
                        "index": file_record(workspace / "index.sqlite")
                        if index_was_valid
                        else None,
                    },
                )
                sync_directory(workspace.parent)
                sync_directory(self.path)
            if not self.project_index_valid():
                self.rehydrate_project_index(progress=progress)
            write_json(
                self.project_descriptor_path,
                {"version": PROJECT_FORMAT_VERSION},
                temporary_dir=workspace,
            )
            ready = orjson.loads(ready_path.read_bytes())
            run_project_migrations(
                self.path,
                ready_path,
                ready,
                target=PROJECT_FORMAT_VERSION,
            )
            index = ProjectIndex(self.index_path)
            try:
                index.initialize()
                index.archive(
                    self.metadata_dir,
                    progress=progress,
                    project_format_version=PROJECT_FORMAT_VERSION,
                    verify_checksums=True,
                )
            finally:
                index.close()
            validate_archive(self.metadata_dir, allow_legacy=False)
            shutil.rmtree(workspace)
            sync_directory(workspace.parent)
            if not any(workspace.parent.iterdir()):
                workspace.parent.rmdir()
                sync_directory(self.path)
            self.was_upgraded = True

    @classmethod
    def create(cls, project_path: Path | str) -> Project:
        """Create a new project.

        Args:
            project_path: Path to the VisVerity project folder.

        Returns:
            Initialized Project instance.
        """
        path = Path(project_path)
        project = cls(path=path)
        project.initialize()
        return project

    def archive_project_index(
        self,
        metadata_dir: Path | None = None,
        chunk_size: int = 100_000,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> None:
        """Archives all tables in the project index to the specified path."""
        if metadata_dir is None:
            metadata_dir = self.metadata_dir
        with self.annotation_mutation():
            index = self.get_index()
            try:
                self.write_oxenignore()
                index.archive(
                    export_dir=metadata_dir, chunk_size=chunk_size, progress=progress
                )
            finally:
                index.close()

    def rehydrate_project_index(
        self,
        metadata_dir: Path | None = None,
        *,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> None:
        """Rehydrates the project index from the specified path.

        Args:
            metadata_dir: Directory containing the exported project index tables.
            progress: Optional callback for rehydration progress.

        """
        if metadata_dir is None:
            metadata_dir = self.metadata_dir
        index = ProjectIndex(self.index_path)
        try:
            index.rehydrate(
                metadata_dir,
                progress=progress,
                annotations_dir=self.annotations_dir,
                require_manifest=self.validate_project_descriptor() >= 2,
            )
        finally:
            index.close()
        self.annotations_dir.mkdir(exist_ok=True)
        self.media_dir.mkdir(exist_ok=True)
