"""VisVerity project structure and management."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import Enum
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import stat
from uuid import UUID, uuid4

import orjson
from typing import Any, Callable
from visverity.annotation.codecs import annotation_from_json, annotation_to_json
from visverity.annotation.types import Annotation
from visverity.projects.format_versions import PROJECT_FORMATS, PROJECT_FORMAT_VERSION
from visverity.projects.index_models import ClassRecord, MediaRecord
from visverity.projects.media_roots import (
    MediaRootMappingChanged,
    MediaRoots,
    SourceRoots,
    find_duplicate_sources,
    mapped_source_relative,
)
from visverity.projects.media_paths import (
    is_namespaced_import,
    linked_annotation_path,
    linked_source_relative_path,
    media_import_uuid,
    media_relative_path,
    namespaced_linked_path,
)
from visverity.projects.index_version import read_index_version
from visverity.projects.project_index import (
    IndexAnnotationRebuildRequired,
    ProjectIndex,
)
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
# Identifies a folder as a VisVerity project and stores its format version.
PROJECT_DESCRIPTOR_NAME = ".visverity"


class UnsupportedProjectVersionError(ValueError):
    """The project requires a different VisVerity version."""


class ProjectUpgradeRequired(ValueError):
    """An existing project requires explicit upgrade consent before use."""


class ProjectRecoveryRequired(ValueError):
    """A missing or corrupt index requires explicit restoration consent."""


class ProjectAccessMode(Enum):
    """Runtime access mode; independent of the project's saved format."""

    EDITABLE = "editable"
    HISTORICAL_READ_ONLY = "historical_read_only"
    UPGRADE_REQUIRED = "upgrade_required"
    BLOCKED = "blocked"


class ProjectAccessError(PermissionError):
    """A project mutation was rejected by the current access policy."""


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
    """

    path: Path
    was_upgraded: bool = field(default=False, init=False)
    recovered_missing_classes: list[tuple[int, str]] = field(
        default_factory=list, init=False
    )
    _undo_annotation_assignments: ContextVar[
        tuple[Path, tuple[Annotation, ...]] | None
    ] = field(
        default_factory=lambda: ContextVar("undo_annotation_assignments", default=None),
        init=False,
        repr=False,
        compare=False,
    )
    _access: tuple[ProjectAccessMode, str | None] = field(
        default=(ProjectAccessMode.EDITABLE, None),
        init=False,
        repr=False,
        compare=False,
    )

    @property
    def access_mode(self) -> ProjectAccessMode:
        """Return the runtime access mode shared by this project's consumers."""
        return self._access[0]

    @property
    def write_block_reason(self) -> str | None:
        """Return why project edits are blocked, or None when editable."""
        return self._access[1]

    def set_access_mode(
        self, mode: ProjectAccessMode, *, reason: str | None = None
    ) -> None:
        """Set the runtime access mode without modifying project files.

        Args:
            mode: The new access mode.
            reason: Explanation required for a blocked project; optional for a
                historical checkout or a project awaiting upgrade. Editable mode
                does not accept a reason.

        Raises:
            TypeError: If mode is not a ProjectAccessMode.
            ValueError: If the reason is missing, empty, or inappropriate.
        """
        if not isinstance(mode, ProjectAccessMode):
            raise TypeError("mode must be a ProjectAccessMode")
        if reason is not None and not reason.strip():
            raise ValueError("Access reason must not be empty")
        if mode is ProjectAccessMode.EDITABLE:
            if reason is not None:
                raise ValueError("Editable access does not accept a reason")
            block_reason = None
        elif mode is ProjectAccessMode.HISTORICAL_READ_ONLY:
            block_reason = reason or (
                "You're viewing an individual commit. "
                "Switch to a branch to resume editing at its latest commit."
            )
        elif mode is ProjectAccessMode.UPGRADE_REQUIRED:
            block_reason = reason or (
                "This project uses an older format. Update it to enable editing."
            )
        else:
            if reason is None:
                raise ValueError("Blocked access requires a reason")
            block_reason = reason
        self._access = (mode, block_reason)

    def require_editable(self) -> None:
        """Raise ProjectAccessError when project edits are not permitted."""
        reason = self.write_block_reason
        if reason is not None:
            raise ProjectAccessError(reason)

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
        return int(self._read_project_descriptor()["version"])

    def _read_project_descriptor(self) -> dict[str, Any]:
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
        if "uuid" in descriptor:
            value = descriptor["uuid"]
            try:
                if not isinstance(value, str) or str(UUID(value)) != value:
                    raise ValueError("project UUID must be a canonical UUID string")
            except ValueError as exc:
                raise ValueError(
                    f"Invalid project UUID in {self.project_descriptor_path}"
                ) from exc
        return descriptor

    @property
    def uuid(self) -> UUID:
        """Return the stable project identity from its descriptor."""
        descriptor = self._read_project_descriptor()
        if "uuid" not in descriptor:
            raise ValueError(
                f"Project descriptor has no UUID: {self.project_descriptor_path}"
            )
        return UUID(descriptor["uuid"])

    def validate_project_folder(self) -> int:
        """Validate the project descriptor and required project directories.

        Returns:
            The project format version from the descriptor.

        Raises:
            ValueError: If the descriptor or required directories are invalid.
        """
        version = self.validate_project_descriptor()
        if not all(
            directory.is_dir() for directory in (self.annotations_dir, self.media_dir)
        ):
            raise ValueError(
                f"Missing required VisVerity project directories: {self.path}"
            )
        return version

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
            descriptor_file.write(
                orjson.dumps({"version": PROJECT_FORMAT_VERSION, "uuid": str(uuid4())})
            )

    def write_oxenignore(self) -> None:
        """Add required ignore rules to an editable project.

        Raises:
            ProjectAccessError: If the project is not editable.
        """
        self.require_editable()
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
        )
        existing = set(contents.splitlines())
        missing = [line for line in required if line not in existing]
        if missing:
            with self.oxenignore_path.open("ab") as ignore_file:
                if contents and not contents.endswith((b"\n", b"\r")):
                    ignore_file.write(b"\n")
                ignore_file.write(b"\n".join(missing) + b"\n")

    def get_index(self) -> ProjectIndex:
        """Return an initialized project index instance.

        Non-editable access leaves pending archive recovery untouched. Historical
        and upgrade-required access require an existing index. Legacy annotation
        rebuilds must be performed explicitly before accessing the index.

        Raises:
            ProjectRecoveryRequired: If a viewing index is missing or an
                annotation rebuild is needed.
            ProjectUpgradeRequired: If editable access requires an upgrade.
        """
        viewing = self.access_mode in (
            ProjectAccessMode.HISTORICAL_READ_ONLY,
            ProjectAccessMode.UPGRADE_REQUIRED,
        )
        if viewing or self.project_descriptor_path.exists():
            version = self.validate_project_descriptor()
            if not viewing and (
                version < PROJECT_FORMAT_VERSION or self.upgrade_pending
            ):
                raise ProjectUpgradeRequired(
                    f"Update project before editing: {self.path}"
                )
            if not viewing and self.index_path.is_file():
                with closing(
                    sqlite3.connect(
                        f"{self.index_path.resolve().as_uri()}?mode=ro", uri=True
                    )
                ) as existing:
                    index_version = read_index_version(existing, self.index_path)
                    if (
                        index_version
                        not in PROJECT_FORMATS[version].compatible_index_schemas
                    ):
                        raise UnsupportedProjectVersionError(
                            f"Project format {version} is incompatible with index "
                            f"schema {index_version}: {self.index_path}"
                        )
            if self.access_mode is ProjectAccessMode.EDITABLE:
                recover_archive(self.metadata_dir)
        if viewing and not self.index_path.is_file():
            raise ProjectRecoveryRequired(
                f"Missing read-only project index; rebuild it from the project metadata: {self.index_path}"
            )
        index = ProjectIndex(self.index_path)
        try:
            index.initialize()
        except IndexAnnotationRebuildRequired as exc:
            raise ProjectRecoveryRequired(
                f"{exc} Open the project using the project-loading workflow to "
                "prepare the index."
            ) from exc
        return index

    def load_classes(self) -> list[dict[str, Any]]:
        """Load shared class definitions from the project index."""
        index = self.get_index()
        try:
            records = index.list_classes()
        finally:
            index.close()

        self._set_recovered_missing_classes(records)
        return [record.to_dict() for record in records]

    def _set_recovered_missing_classes(self, records: list[ClassRecord]) -> None:
        self.recovered_missing_classes = [
            (record.id, record.name)
            for record in records
            if record.metadata.get("missing_class_placeholder") == record.name
        ]

    @property
    def recovered_class_notice(self) -> str | None:
        """Describe unresolved placeholders recovered from legacy annotations."""
        if not self.recovered_missing_classes:
            return None
        names = "\n".join(
            f"- {name} (ID {class_id})"
            for class_id, name in self.recovered_missing_classes
        )
        destination = (
            "These placeholders are saved in the project metadata."
            if self.access_mode is ProjectAccessMode.EDITABLE
            else "The read-only reconstruction did not change tracked project files."
        )
        return (
            "Some annotations referenced classes that no longer exist. "
            "VisVerity created placeholders to preserve those annotations:\n\n"
            f"{names}\n\nThe original class names are unavailable. "
            f"{destination} Rename the placeholders when editing the project."
        )

    def save_classes(self, classes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Persist classes and return their canonical representation."""
        self.require_editable()
        index = self.get_index()
        try:
            index.replace_classes(classes)
            records = index.list_classes()
            self._set_recovered_missing_classes(records)
            return [record.to_dict() for record in records]
        finally:
            index.close()

    def save_class_colors(self, colors: dict[int, str]) -> None:
        self.require_editable()
        index = self.get_index()
        try:
            index.update_class_colors(colors)
        finally:
            index.close()

    def set_class_archived(self, class_id: int, archived: bool) -> list[dict[str, Any]]:
        """Persist one class's archive state and return canonical classes."""
        self.require_editable()
        index = self.get_index()
        try:
            index.set_class_archived(class_id, archived)
            records = index.list_classes()
            self._set_recovered_missing_classes(records)
            return [record.to_dict() for record in records]
        finally:
            index.close()

    def resolve_media_path(
        self,
        record: MediaRecord,
        *,
        roots: Mapping[UUID, Path] | None = None,
    ) -> Path | None:
        """Resolve an image using its local source mapping.

        Args:
            record: Indexed media record.
            roots: Optional preloaded source mappings for batch resolution.

        Returns:
            Image path, even if the image is offline, or None if unmapped.

        Raises:
            ValueError: If the record or source mapping contains an invalid path.
        """
        relative = media_relative_path(record.rel_path)
        if not record.is_linked:
            return self.path / relative
        relative = linked_source_relative_path(record)
        import_uuid = media_import_uuid(record)
        mappings = MediaRoots(self.uuid).load() if roots is None else roots
        root = mappings.get(import_uuid)
        if root is None:
            return None
        if not root.is_absolute():
            raise ValueError(f"Media source root must be absolute: {root}")
        return root / mapped_source_relative(mappings, import_uuid, relative)

    def annotation_path_for_media(self, record: MediaRecord) -> Path:
        """Return a project-owned annotation path without resolving the image.

        Args:
            record: Indexed media record.

        Returns:
            Project-owned JSONL path.

        Raises:
            ValueError: If the record contains an invalid path or import ID.
        """
        if not record.is_linked:
            return self.annotation_path_for_image(
                self.path / media_relative_path(record.rel_path)
            )
        return linked_annotation_path(self.annotations_dir, record)

    def relink_media_source(
        self,
        media_id: int,
        root: Path,
        *,
        expected_root: Path | None,
        expected_roots: Mapping[UUID, Path] | None = None,
    ) -> tuple[UUID, bool]:
        """Update a linked import's local root after validating one of its images.

        Args:
            media_id: Active linked image used to verify the selected folder.
            root: Absolute replacement for the originally selected image folder.
            expected_root: Mapping observed before the user selected the folder.
            expected_roots: Optional full source mapping snapshot.

        Returns:
            Import UUID and whether its local mapping changed.

        Raises:
            ValueError: If the media, folder, or expected mapping is invalid.
            OSError: If the source or mapping cannot be accessed.
        """
        root = Path(root)
        if not root.is_absolute() or not root.is_dir():
            raise ValueError(f"Select an existing absolute source folder: {root}")
        index = self.get_index()
        try:
            with index.transaction():
                index.reserve_transaction_write()
                record = index.get_media(media_id)
                if record is None or not record.is_linked:
                    raise ValueError("The selected image is not active linked media.")
                import_id = media_import_uuid(record)
                relative = linked_source_relative_path(record)
                source_prefix = (
                    relative.parts[0]
                    if not is_namespaced_import(record) and len(relative.parts) > 1
                    else None
                )
                selected_relative = (
                    Path(*relative.parts[1:]) if source_prefix else relative
                )
                candidate = root / selected_relative
                if not candidate.is_file():
                    raise ValueError(
                        f"The selected folder does not contain the expected image:\n{candidate}"
                    )
                mappings = MediaRoots(self.uuid)
                existing_roots = mappings.load()
                if existing_roots.get(import_id) != expected_root or (
                    expected_roots is not None and existing_roots != expected_roots
                ):
                    raise MediaRootMappingChanged(
                        "The media source mapping changed while relinking. Try again."
                    )
                previous_prefix = existing_roots.prefixes.get(import_id)
                previous_folder = (
                    expected_root / source_prefix
                    if expected_root is not None
                    and source_prefix is not None
                    and previous_prefix is None
                    else expected_root
                )
                if root == previous_folder:
                    return import_id, False
                if root != expected_root:
                    source_paths = index.linked_source_paths(import_id)
                    if source_prefix is not None:
                        prefix_mapping = SourceRoots(
                            prefixes={import_id: source_prefix}
                        )
                        source_paths = [
                            mapped_source_relative(
                                prefix_mapping, import_id, Path(path)
                            ).as_posix()
                            for path in source_paths
                        ]
                    conflicts = find_duplicate_sources(
                        index,
                        existing_roots,
                        root,
                        source_paths,
                        exclude_import_id=import_id,
                        include_repeated=False,
                    )
                    if conflicts:
                        raise ValueError(
                            f"Cannot relink: image already belongs to another import: {min(conflicts)}"
                        )
                changed = mappings.replace_if_unchanged(
                    import_id,
                    root,
                    expected_root=expected_root,
                    expected_roots=existing_roots,
                    source_prefix=source_prefix,
                )
        finally:
            index.close()
        return import_id, changed

    def find_media_by_path(
        self, image_path: Path | str, *, index: ProjectIndex | None = None
    ) -> MediaRecord | None:
        """Find active copied or linked media by its resolved image path.

        Args:
            image_path: Image path to find.
            index: Optional open index; owned by the caller when provided.

        Returns:
            Matching media record, or None if no active record matches.
        """
        lexical = Path(os.path.abspath(image_path))
        owned_index = index is None
        if index is None:
            index = self.get_index()
        try:
            resolved = lexical.resolve()
            roots: SourceRoots | None = None
            matches: dict[int, MediaRecord] = {}
            for path, project_root, resolve_roots in (
                (lexical, Path(os.path.abspath(self.path)), False),
                (resolved, self.path.resolve(), True),
            ):
                if path.is_relative_to(project_root):
                    relative = path.relative_to(project_root).as_posix()
                    record = index.find_media_by_rel_path(relative)
                    if record is not None and not record.is_linked:
                        matches[record.id] = record
                if roots is None:
                    roots = (
                        MediaRoots(self.uuid).load()
                        if index.has_linked_media()
                        else SourceRoots()
                    )
                for import_id, source_root in roots.items():
                    root = (
                        source_root.resolve()
                        if resolve_roots
                        else Path(os.path.abspath(source_root))
                    )
                    if not path.is_relative_to(root):
                        continue
                    relative = path.relative_to(root).as_posix()
                    for record in index.find_linked_samples(import_id, relative):
                        matches[record.id] = record
                    if import_id in roots.prefixes:
                        relative = (
                            Path(roots.prefixes[import_id]) / relative
                        ).as_posix()
                    for stored_path in (
                        relative,
                        *(
                            namespaced_linked_path(import_id, relative, split)
                            for split in ("train", "val", "test")
                        ),
                    ):
                        record = index.find_media_by_rel_path(stored_path)
                        if (
                            record is not None
                            and record.is_linked
                            and record.import_id == str(import_id)
                        ):
                            matches[record.id] = record
            if len(matches) > 1:
                raise ValueError(
                    f"Image path matches multiple media samples: {image_path}"
                )
            return next(iter(matches.values()), None)
        finally:
            if owned_index:
                index.close()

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

    def load_annotations_for_image(self, image_path: Path) -> AnnotationLoadResult:
        """Load the JSONL annotation payload for a given image path."""
        return self.load_annotations(self.annotation_path_for_image(image_path))

    def load_annotations(self, annotation_path: Path) -> AnnotationLoadResult:
        """Load annotations from a project-owned JSONL path."""
        if not annotation_path.exists():
            return AnnotationLoadResult(annotation_path=annotation_path, annotations=[])

        try:
            annotations: list[Annotation] = []
            with open(annotation_path, "r", encoding="utf-8") as handle:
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

    @contextmanager
    def _allow_undo_annotation_assignments(
        self, annotation_path: Path, annotations: tuple[Annotation, ...]
    ) -> Iterator[None]:
        """Allow specific historical assignments only while writing this file."""
        token = self._undo_annotation_assignments.set(
            (annotation_path.resolve(), annotations)
        )
        try:
            yield
        finally:
            self._undo_annotation_assignments.reset(token)

    def save_annotations(
        self, annotation_path: Path, annotations: list[Annotation]
    ) -> SaveResult:
        """Write the JSONL annotation payload for a given annotation path."""
        reason = self.write_block_reason
        if reason is not None:
            return SaveResult(annotation_path=annotation_path, error=reason)
        try:
            index = self.get_index()
            try:
                classes = {record.id: record for record in index.list_classes()}
                archived_ids = {
                    class_id
                    for class_id, record in classes.items()
                    if record.is_archived
                }
                existing: list[Annotation] = []
                if (
                    archived_ids
                    and any(
                        getattr(annotation, "class_id", None) in archived_ids
                        for annotation in annotations
                    )
                    and annotation_path.exists()
                ):
                    with annotation_path.open("rb") as handle:
                        existing = [
                            annotation_from_json(orjson.loads(line))
                            for line in handle
                            if line.strip()
                        ]
                undo_assignments = self._undo_annotation_assignments.get()
                if (
                    undo_assignments is not None
                    and annotation_path.resolve() == undo_assignments[0]
                ):
                    existing.extend(undo_assignments[1])
                index.validate_annotation_references(
                    annotations,
                    media=str(annotation_path),
                    existing=existing,
                    classes=classes,
                )
            finally:
                index.close()
        except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
            return SaveResult(annotation_path=annotation_path, error=str(exc))
        temporary: Path | None = None
        try:
            target = annotation_path.resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            candidate = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
            descriptor = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
            temporary = candidate
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                for annotation in annotations:
                    handle.write(
                        orjson.dumps(annotation_to_json(annotation)).decode("utf-8")
                    )
                    handle.write("\n")
            if target.exists():
                os.chmod(temporary, stat.S_IMODE(target.stat().st_mode))
            temporary.replace(target)
        except (OSError, ValueError, TypeError) as exc:
            _logger.exception("Annotation save failed")
            return SaveResult(
                annotation_path=annotation_path,
                error=f"Unable to save annotations: {annotation_path} ({exc})",
            )
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    _logger.exception(
                        "Unable to remove temporary annotation file: %s", temporary
                    )
        return SaveResult(annotation_path=annotation_path)

    def list_annotations(self) -> list[Path]:
        """List all annotation JSONL files in the project.

        Returns:
            Sorted list of annotation file paths.
        """
        if not self.annotations_dir.exists():
            return []

        jsonl_files = sorted(self.annotations_dir.rglob("*.jsonl"))
        return jsonl_files

    def delete_image(
        self, image_path: Path | str | None, *, media_id: int | None = None
    ) -> None:
        """Mark media as deleted without changing its image or annotations."""
        self.require_editable()
        if image_path is None and media_id is None:
            raise ValueError("A media ID or image path is required.")
        candidate = Path(image_path) if image_path is not None else None
        normalized_path = candidate.resolve() if candidate is not None else None

        index = self.get_index()
        try:
            if media_id is not None:
                media = index.get_media(media_id)
            else:
                assert candidate is not None
                media = self.find_media_by_path(candidate, index=index)
            if media_id is not None and media is None:
                raise ValueError(f"Unknown project media ID: {media_id}")
            if media_id is not None and media is not None:
                media_path = self.resolve_media_path(media)
                if (
                    media_path is None
                    and normalized_path is not None
                    or media_path is not None
                    and media_path.resolve() != normalized_path
                ):
                    raise ValueError(
                        f"Image path does not match project media ID: {media_id}"
                    )
            if media is None:
                raise ValueError(f"Unknown project media: {normalized_path}")
            index.delete_media(media.id)
        finally:
            index.close()

    def restore_deleted_media(self, media_id: int) -> bool:
        """Restore deleted media, returning whether its missing JSONL was recreated."""
        self.require_editable()
        index = self.get_index()
        created = False
        try:
            media = index.get_media(media_id, include_deleted=True)
            if media is None or not media.is_deleted:
                raise ValueError(f"Media {media_id} is not deleted.")
            path = self.annotation_path_for_media(media)
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb"):
                    pass
                created = True
            with index.transaction():
                if created:
                    index.replace_media_class_counts(media_id, {})
                index.undelete_media(media_id)
        except Exception as exc:
            if created:
                self.set_access_mode(
                    ProjectAccessMode.BLOCKED,
                    reason=f"Media restore could not be completed: {exc}. Reopen the project.",
                )
            raise
        finally:
            index.close()
        return created

    @classmethod
    def open(
        cls,
        project_path: Path | str,
        *,
        progress: Callable[[int, int, str], None] | None = None,
        allow_upgrade: bool = False,
        allow_recovery: bool = False,
        historical: bool = False,
        defer_upgrade: bool = False,
    ) -> Project:
        """Open an existing project.

        Historical opening replaces the local index from the selected revision.
        Callers must resolve unexported metadata and close index readers first.

        Args:
            project_path: Path to the VisVerity project folder.
            progress: Optional callback for project index rehydration progress.
            allow_upgrade: Explicit consent to upgrade an older editable project.
            allow_recovery: Explicit consent to restore unavailable editable index data.
            historical: Rebuild the local index and open the project read-only,
                without modifying tracked files.
            defer_upgrade: Open a project that needs an upgrade read-only instead
                of raising. The existing local index is kept; a missing index is
                rebuilt from metadata without modifying tracked files. Projects
                that do not need an upgrade open normally.

        Returns:
            Project instance ready for class data to be loaded.

        Raises:
            ValueError: If the project descriptor or required directories are
                invalid, or incompatible open flags are combined.
            ProjectRecoveryRequired: If a deferred upgrade cannot be viewed
                because its local index is unavailable and must be restored by
                the upgrade.
        """
        if historical and (allow_upgrade or allow_recovery or defer_upgrade):
            raise ValueError(
                "Editable upgrade or recovery flags cannot be used with historical opening."
            )
        if defer_upgrade and allow_upgrade:
            raise ValueError("An upgrade cannot be both allowed and deferred.")
        path = Path(project_path)
        project = cls(path=path)
        version = project.validate_project_folder()
        if historical:
            project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
            project.rehydrate_project_index(progress=progress, historical=True)
            project.load_classes()
            return project
        if version < PROJECT_FORMAT_VERSION or project.upgrade_pending:
            if defer_upgrade:
                project.set_access_mode(ProjectAccessMode.UPGRADE_REQUIRED)
                index_missing = not (
                    project.index_path.exists() or project.index_path.is_symlink()
                )
                # A pending upgrade may hold the only copy of index-only changes.
                if index_missing and not project.upgrade_pending:
                    project.rehydrate_project_index(progress=progress, historical=True)
                elif not project.project_index_valid():
                    raise ProjectRecoveryRequired(
                        f"The project index is unavailable: {path}. Update the "
                        "project to restore it before viewing."
                    )
                else:
                    index = ProjectIndex(project.index_path, allow_pending_rebuild=True)
                    try:
                        index.initialize()
                        index.rebuild_legacy_annotations(
                            project.annotations_dir, progress=progress
                        )
                    finally:
                        index.close()
                project.load_classes()
                return project
            if not allow_upgrade:
                raise ProjectUpgradeRequired(
                    f"Project update required: {path}. Older versions of VisVerity "
                    "won't be able to open it afterward. Commit the update changes "
                    "if using Oxen."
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
            descriptor = self._read_project_descriptor()
            descriptor["version"] = PROJECT_FORMAT_VERSION
            descriptor.setdefault("uuid", str(uuid4()))
            write_json(
                self.project_descriptor_path,
                descriptor,
                temporary_dir=workspace,
            )
            ready = orjson.loads(ready_path.read_bytes())
            run_project_migrations(
                self.path,
                ready_path,
                ready,
                target=PROJECT_FORMAT_VERSION,
            )
            index = ProjectIndex(self.index_path, allow_pending_rebuild=True)
            try:
                index.initialize()
                index.rebuild_legacy_annotations(
                    self.annotations_dir, progress=progress
                )
                index.archive(
                    self.metadata_dir,
                    progress=progress,
                    project_format_version=PROJECT_FORMAT_VERSION,
                    verify_checksums=True,
                )
                self._set_recovered_missing_classes(index.list_classes())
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
        """Archive all tables in the project index to the specified path.

        Raises:
            ProjectAccessError: If the project is not editable.
        """
        self.require_editable()
        if metadata_dir is None:
            metadata_dir = self.metadata_dir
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
        historical: bool = False,
    ) -> None:
        """Rehydrate the local index from saved CSV metadata.

        Historical mode preserves source files without applying pending archive
        rollback or repairing project directories. Legacy archives require a
        JSONL scan to rebuild representation counts; current archives do not.
        Index schemas migrate locally to the current runtime.

        Callers must protect unexported metadata and close existing index readers
        before replacement. Normal rehydration requires an editable project;
        historical rehydration is permitted in any access mode.

        Args:
            metadata_dir: Directory containing exported tables; defaults to the
                project's metadata directory.
            progress: Optional progress callback; exceptions cancel the rebuild
                before publication and retain the existing index.
            historical: Rebuild from checked-out sources without source recovery
                or modifying tracked files.

        Raises:
            ProjectAccessError: If normal rehydration is requested for a
                non-editable project.
            ValueError: If the project or archive is unsupported or invalid,
                or normal-mode annotation reconciliation fails.
            sqlite3.Error: If index validation or publication fails.
            OSError: If project files or the local index cannot be accessed.
        """
        if not historical:
            self.require_editable()
        if metadata_dir is None:
            metadata_dir = self.metadata_dir
        version = (
            self.validate_project_folder()
            if historical
            else self.validate_project_descriptor()
        )
        index = ProjectIndex(self.index_path)
        try:
            index.rehydrate(
                metadata_dir,
                progress=progress,
                annotations_dir=self.annotations_dir,
                require_manifest=version >= 2,
                historical=historical,
                project_format_version=version if historical else None,
            )
            self._set_recovered_missing_classes(index.list_classes())
        finally:
            index.close()
        if not historical:
            self.annotations_dir.mkdir(exist_ok=True)
            self.media_dir.mkdir(exist_ok=True)
