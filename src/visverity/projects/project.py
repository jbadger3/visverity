"""VisVerity project structure and management."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from pathlib import Path
import sqlite3

import orjson
import polars as pl
from typing import Any, Callable
from visverity.annotation.codecs import annotation_from_json, annotation_to_json
from visverity.annotation.types import Annotation
from visverity.projects.project_index import ProjectIndex
from visverity.projects.schema import TABLE_NAMES

_logger = logging.getLogger(__name__)
PROJECT_MARKER_NAME = ".visverity"
PROJECT_FORMAT_VERSION = 1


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

    A project folder is identified by a versioned .visverity marker and the
    required annotations/ and media/ subfolders.

    A project folder contains:
    - .visverity : JSON project format marker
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
    def marker_path(self) -> Path:
        """Return the project format marker path."""
        return self.path / PROJECT_MARKER_NAME

    def _validate_project_folder(self) -> None:
        """Validate the marker and required project directories."""
        try:
            marker = orjson.loads(self.marker_path.read_bytes())
        except (OSError, orjson.JSONDecodeError) as exc:
            raise ValueError(
                f"Invalid VisVerity project marker: {self.marker_path}"
            ) from exc
        if (
            not isinstance(marker, dict)
            or type(marker.get("version")) is not int
            or marker["version"] != PROJECT_FORMAT_VERSION
        ):
            raise ValueError(
                f"Invalid or unsupported VisVerity project marker: {self.marker_path}"
            )
        if not all(
            directory.is_dir() for directory in (self.annotations_dir, self.media_dir)
        ):
            raise ValueError(
                f"Missing required VisVerity project directories: {self.path}"
            )

    def _validate_project_data(self) -> None:
        """Check the existing index and archived metadata without creating either."""
        try:
            with sqlite3.connect(
                f"{self.index_path.resolve().as_uri()}?mode=ro", uri=True
            ) as connection:
                if connection.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise ValueError("integrity check failed")
                columns = {
                    table: [
                        row[1]
                        for row in connection.execute(f"PRAGMA table_xinfo({table})")
                        if row[6] != 1
                    ]
                    for table in TABLE_NAMES
                }
                if any(not names for names in columns.values()):
                    raise ValueError("required tables are missing")
        except (OSError, sqlite3.Error, ValueError) as exc:
            raise ValueError(
                f"Invalid or missing project index: {self.index_path}"
            ) from exc

        for table, expected_columns in columns.items():
            path = self.metadata_dir / f"{table}.csv"
            try:
                reader = pl.scan_csv(path, separator="|", infer_schema_length=0)
                if reader.collect_schema().names() != expected_columns:
                    raise ValueError("unexpected metadata columns")
                for _ in reader.collect_batches(engine="streaming"):
                    pass
            except (OSError, pl.exceptions.PolarsError, ValueError) as exc:
                raise ValueError(
                    f"Invalid or missing project metadata: {path}"
                ) from exc

    @property
    def is_project_folder(self) -> bool:
        """Return whether this path is a valid, supported project."""
        try:
            self._validate_project_folder()
        except ValueError:
            return False
        return True

    def initialize(self) -> None:
        if self.marker_path.exists() or self.marker_path.is_symlink():
            raise FileExistsError(f"Project marker already exists: {self.marker_path}")
        self.path.mkdir(parents=True, exist_ok=True)
        self.annotations_dir.mkdir(exist_ok=True)
        self.media_dir.mkdir(exist_ok=True)
        self.metadata_dir.mkdir(exist_ok=True)
        self.write_oxenignore()
        index = self.get_index()
        index.close()
        self.archive_project_index()
        with self.marker_path.open("xb") as marker_file:
            marker_file.write(orjson.dumps({"version": PROJECT_FORMAT_VERSION}))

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
        index = ProjectIndex(self.index_path)
        index.initialize()
        return index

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
        index = self.get_index()
        try:
            index.replace_classes(classes)
        finally:
            index.close()

        self.classes = [dict(class_def) for class_def in classes]

    def save_class_colors(self, colors: dict[int, str]) -> None:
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

    def load_annotations_for_image(self, image_path: Path) -> AnnotationLoadResult:
        """Load the JSONL annotation payload for a given image path."""
        annotation_path = self.annotation_path_for_image(image_path)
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

    def save_annotations(
        self, annotation_path: Path, annotations: list[Annotation]
    ) -> SaveResult:
        """Write the JSONL annotation payload for a given annotation path."""
        try:
            annotation_path.parent.mkdir(parents=True, exist_ok=True)
            with open(annotation_path, "w", encoding="utf-8") as handle:
                for annotation in annotations:
                    handle.write(
                        orjson.dumps(annotation_to_json(annotation)).decode("utf-8")
                    )
                    handle.write("\n")
        except (OSError, ValueError, TypeError) as exc:
            _logger.exception("Annotation save failed")
            return SaveResult(
                annotation_path=annotation_path,
                error=f"Unable to save annotations: {annotation_path} ({exc})",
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

    def delete_image(self, image_path: Path | str) -> None:
        """Remove image media from the index and delete associated annotation files."""
        candidate = Path(image_path)
        try:
            normalized_path = candidate.resolve()
        except OSError:
            normalized_path = candidate

        index = self.get_index()
        try:
            rel_path = normalized_path.relative_to(self.path.resolve()).as_posix()
            index.delete_media_by_rel_path(rel_path)
        except ValueError:
            pass
        finally:
            index.close()

        path = self.annotation_path_for_image(normalized_path)

        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    @classmethod
    def open(cls, project_path: Path | str) -> Project:
        """Open an existing project.

        Args:
            project_path: Path to the VisVerity project folder.

        Returns:
            Project instance with loaded classes.

        Raises:
            ValueError: If the project marker or required directories are invalid.
        """
        path = Path(project_path)
        project = cls(path=path)
        project._validate_project_folder()
        project._validate_project_data()
        project.load_classes()
        return project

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

        index = self.get_index()
        try:
            index.archive(
                export_dir=metadata_dir, chunk_size=chunk_size, progress=progress
            )
        finally:
            index.close()

    def rehydrate_project_index(self, metadata_dir: Path | None = None) -> None:
        """Rehydrates the project index from the specified path.

        Args:
            metadata_dir: Directory containing the exported project index tables.

        """
        if metadata_dir is None:
            metadata_dir = self.metadata_dir
        index = self.get_index()
        index.rehydrate(metadata_dir)
        index.close()
        self.annotations_dir.mkdir(exist_ok=True)
        self.media_dir.mkdir(exist_ok=True)
