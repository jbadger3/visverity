"""VisVerity project structure and management."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
import os
from pathlib import Path

import orjson
from typing import Any

from visverity.projects.project_index import ProjectIndex

#MIGRATE
import sqlite3, shutil
from visverity.projects.project_index import MediaRecord


@dataclass(slots=True)
class AnnotationLoadResult:
    annotation_path: Path
    annotations: list[dict[str, Any]] = field(default_factory=list)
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

    A project folder is identified by having .oxen/, annotations/, and media/
    subfolders (see `is_project_folder`); no special folder extension is required.

    A project folder contains:
    - .oxen/ : Oxen version control repository
    - annotations/ : folder containing one JSONL file per media item (one JSON annotation object per line)
    - media/ : root folder for copied source media files
    - metadata.json : project-level metadata (name, description, etc.)

    Attributes:
        path: Path to the VisVerity project folder.
        name: Project name.
        description: Project description.
        classes: List of annotation class definitions.
    """

    path: Path
    name: str = ""
    description: str = ""
    classes: list[dict[str, Any]] = field(default_factory=list)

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
    def metadata_path(self) -> Path:
        """Return the metadata.json file path."""
        return self.path / "metadata.json"

    @property
    def index_path(self) -> Path:
        """Return the project_index.sqlite file path."""
        return self.path / "project_index.sqlite"

    @property
    def oxenignore_path(self) -> Path:
        """Return the .oxenignore file path."""
        return self.path / ".oxenignore"

    @property
    def is_project_folder(self) -> bool:
        """Return True when this path has the .oxen/, annotations/, and media/ subfolders of a VisVerity project."""
        # MIGRATE
        # temp code for legacy .slproj support
        if (self.path.suffix == ".slproj") and self.path.is_dir():
            return True
        ## 
        return (
            (self.path / ".oxen").is_dir()
            and self.annotations_dir.is_dir()
            and self.media_dir.is_dir()
        )

    def initialize(self) -> None:
        self.path.mkdir(parents=True, exist_ok=True)
        self.annotations_dir.mkdir(exist_ok=True)
        self.media_dir.mkdir(exist_ok=True)
        self.metadata_dir.mkdir(exist_ok=True)
        (self.path / ".oxen").mkdir(exist_ok=True)
        self.write_oxenignore()
        self.save_metadata()
        index = self.get_index()
        index.close()
        self.archive_project_index()

    def write_oxenignore(self) -> None:
        self.oxenignore_path.write_text(
            f"{self.index_path.name}\n{self.index_path.name}-*\n*.sqlite\n*.sqlite-*\n"
        )

    def migrate_legacy_media_folder(self) -> bool:
        # MIGRATE
        # temp code for legacy images/ folder support

        """Rename a legacy images/ folder to media/ and rewrite index rel_paths.

        Returns True if a migration was performed.
        """
        legacy_dir = self.path / "images"
        print("Checking for legacy images/ folder...")
        if not legacy_dir.is_dir():
            print("No legacy images/ folder found.")
            return False
        if self.media_dir.exists():
            # Both exist; leave the legacy folder alone for manual inspection.
            print("Both legacy images/ and media/ folders exist. Skipping migration.")
            return False

        print("Migrating legacy images/ folder to media/...")
        legacy_dir.rename(self.media_dir)
        index = self.get_index()
        try:
            index.rewrite_rel_path_prefix("images/", "media/")
        finally:
            index.close()
        return True

    def get_index(self) -> ProjectIndex:
        """Return an initialized project index instance."""
        index = ProjectIndex(self.index_path)
        index.initialize()
        return index

    def save_metadata(self) -> None:
        """Write metadata.json to the project folder."""
        metadata = {
            "name": self.name,
            "description": self.description,
        }
        with open(self.metadata_path, "w") as f:
            f.write(orjson.dumps(metadata, option=orjson.OPT_INDENT_2).decode("utf-8"))

    def load_metadata(self) -> None:
        """Load metadata.json from the project folder."""
        if not self.metadata_path.exists():
            return

        with open(self.metadata_path, "r") as f:
            metadata = orjson.loads(f.read())

        self.name = metadata.get("name", "")
        self.description = metadata.get("description", "")

    def load_classes(self) -> list[dict[str, Any]]:
        """Load classes from the project index and cache them on this instance."""
        index = self.get_index()
        try:
            records = index.list_classes()
        finally:
            index.close()

        self.classes = [
            {"id": record.id, "name": record.name, "color": record.color} for record in records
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
                return self.annotations_dir / rel_within_media.parent / f"{path_obj.name}.jsonl"
            except ValueError:
                pass

            try:
                abs_project = self.path.resolve()
            except OSError:
                abs_project = self.path

            try:
                rel_project = abs_image.relative_to(abs_project)
                if len(rel_project.parts) > 1 and rel_project.parts[0] in ("media", "images"):
                    rel_within_media = Path(*rel_project.parts[1:])
                    return self.annotations_dir / rel_within_media.parent / f"{path_obj.name}.jsonl"
                elif len(rel_project.parts) > 0:
                    return self.annotations_dir / rel_project.parent / f"{path_obj.name}.jsonl"
            except ValueError:
                pass

            if not path_obj.is_absolute() and len(path_obj.parts) > 1 and path_obj.parts[0] in ("media", "images"):
                rel_within_media = Path(*path_obj.parts[1:])
                return self.annotations_dir / rel_within_media.parent / f"{path_obj.name}.jsonl"
        except Exception:
            pass

        return self.annotations_dir / f"{path_obj.name}.jsonl"

    def annotation_path(self, image_name: str) -> Path:
        """Return the legacy flat annotation path for an image filename."""
        return self.annotations_dir / f"{Path(image_name).name}.jsonl"

    def load_annotations_for_image(self, image_path: Path) -> AnnotationLoadResult:
        """Load the JSONL annotation payload for a given image path."""
        annotation_path = self.annotation_path_for_image(image_path)
        if not annotation_path.exists():
            return AnnotationLoadResult(annotation_path=annotation_path, annotations=[])

        try:
            annotations: list[dict[str, Any]] = []
            with open(annotation_path, "r", encoding="utf-8") as handle:
                for line in handle:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    entry = orjson.loads(stripped)
                    if isinstance(entry, dict):
                        annotations.append(entry)
        except Exception as exc:
            return AnnotationLoadResult(
                annotation_path=annotation_path,
                annotations=[],
                error=f"Unable to load annotations: {annotation_path} ({exc})",
            )

        return AnnotationLoadResult(annotation_path=annotation_path, annotations=annotations)

    def save_annotations(self, annotation_path: Path, annotations: list[dict[str, Any]]) -> SaveResult:
        """Write the JSONL annotation payload for a given annotation path."""
        try:
            annotation_path.parent.mkdir(parents=True, exist_ok=True)
            with open(annotation_path, "w", encoding="utf-8") as handle:
                for annotation in annotations:
                    handle.write(orjson.dumps(annotation).decode("utf-8"))
                    handle.write("\n")
        except OSError as exc:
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

        # Current annotation IO uses image filename + ".jsonl"; also clean legacy stem path.
        path = self.annotation_path_for_image(normalized_path)
       
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            self.annotation_path(normalized_path.name).unlink(missing_ok=True)
        except OSError:
            pass

    def migrate_legacy_project(self) -> bool:
        """Migrate legacy project structure to the current format.

        Returns:
            True if a migration was performed, False if the project was already migrated.
        """
        old_index_path = self.path / "index.sqlite"
        if not old_index_path.exists():
            # Legacy index already consumed by a prior migration; re-running would
            # wipe classes/media since metadata.json no longer carries legacy fields.
            print("Legacy project already migrated. Skipping migration.")
            return False

        print("Legacy project detected.  Starting migration.")
        self.migrate_legacy_media_folder()
        print("Making missing dirs")
        # ensure media dir exists
        self.media_dir.mkdir(parents=True, exist_ok=True)
        # make fake .oxen dir
        (self.path / ".oxen").mkdir(exist_ok=True)
        self.write_oxenignore()
        print("Loading metadata")
        with open(self.path / "metadata.json", "r") as fh:
            metadata = orjson.loads(fh.read())
        self.name = metadata.get("name", self.path.stem)
        self.description = metadata.get("description", "")

        index = self.get_index()

        print("Updating classes in index")
        index.replace_classes(classes=metadata.get("categories", []))
        old_index: sqlite3.Connection | None = None
        try:
            old_index = sqlite3.connect(old_index_path)
            old_index.row_factory = sqlite3.Row
            columns = {str(row[1]) for row in old_index.execute("PRAGMA table_info(assets)")}
            if "id" not in columns:
                raise ValueError("Legacy assets table is missing required id column")
            for row in old_index.execute("SELECT * FROM assets ORDER BY id ASC"):
                asset = dict(row)
                asset_id = int(asset["id"])
                rel_path = self._normalize_legacy_media_path(asset.get("rel_path"), asset.get("storage_mode"), asset.get("source_path"), asset_id)
                annotations = self._load_legacy_annotations(rel_path)
                record = MediaRecord(id=asset_id, rel_path=rel_path, width=int(asset["width"]) if asset.get("width") is not None else None, height=int(asset["height"]) if asset.get("height") is not None else None, media_type="image", annotation_status="done" if annotations else "unstarted", object_count=len(annotations), updated_at=str(asset.get("discovered_at") or ""))
                index.restore_media(record, checksum=asset.get("checksum"), discovered_at=asset.get("discovered_at"))
                self._write_migrated_annotations(rel_path, annotations)
                self._store_legacy_class_counts(index, asset_id, annotations)
                index.set_annotation_state(asset_id, status=record.annotation_status, has_annotations=bool(annotations), object_count=len(annotations), updated_at=record.updated_at or None)
            self._recompute_summary_stats(index)
            index.archive(export_dir=self.metadata_dir)
            old_index.close()
            old_index = None
            old_index_path.rename(old_index_path.with_suffix(".sqlite.migrated"))
            self.save_metadata()
        finally:
            if old_index is not None:
                old_index.close()
            index.close()
        if self.path.suffix == ".slproj":
            os.rename(self.path, self.path.with_suffix(""))
            self.path = self.path.with_suffix("")

        print("Migration complete.")
        return True

    def _normalize_legacy_media_path(
        self,
        rel_path: str | None,
        storage_mode: str | None,
        source_path: str | None,
        asset_id: int,
    ) -> str:
        if storage_mode == "reference":
            if not source_path:
                raise ValueError(f"Legacy asset {asset_id} has no source_path")
            source = Path(source_path)
            if not source.exists():
                raise FileNotFoundError(f"Legacy asset {asset_id} source is missing: {source}")
            destination = self.media_dir / source.name
            if destination.exists() and destination.resolve() != source.resolve():
                destination = self.media_dir / f"{source.stem}-{asset_id}{source.suffix}"
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                shutil.copy2(source, destination)
            return destination.relative_to(self.path).as_posix()
        if not rel_path:
            raise ValueError(f"Legacy asset {asset_id} has no rel_path")
        if rel_path.startswith("images/"):
            return f"{self.media_dir.name}/{rel_path[len('images/'):]}"
        return rel_path

    def _load_legacy_annotations(self, media_rel_path: str) -> list[dict[str, Any]]:
        legacy_path = self.annotations_dir / f"{Path(media_rel_path).name}.json"
        if not legacy_path.exists():
            return []
        try:
            payload = orjson.loads(legacy_path.read_bytes())
        except (OSError, orjson.JSONDecodeError) as exc:
            raise ValueError(f"Unable to read legacy annotations: {legacy_path}") from exc
        if not isinstance(payload, list):
            raise ValueError(f"Legacy annotations must be a list: {legacy_path}")
        return [entry for entry in payload if isinstance(entry, dict)]

    def _write_migrated_annotations(self, media_rel_path: str, annotations: list[dict[str, Any]]) -> None:
        legacy_path = self.annotations_dir / f"{Path(media_rel_path).name}.json"
        if not legacy_path.exists():
            return
        new_path = self.annotation_path_for_image(self.path / media_rel_path)
        new_path.parent.mkdir(parents=True, exist_ok=True)
        with new_path.open("w", encoding="utf-8") as handle:
            for annotation in annotations:
                handle.write(orjson.dumps(annotation).decode("utf-8"))
                handle.write("\n")

    @staticmethod
    def _store_legacy_class_counts(index: ProjectIndex, media_id: int, annotations: list[dict[str, Any]]) -> None:
        counts: dict[int, int] = {}
        for annotation in annotations:
            class_value = annotation.get("category_id", annotation.get("class_id"))
            if class_value is None:
                continue
            class_id = int(class_value)
            counts[class_id] = counts.get(class_id, 0) + 1
        connection = index._get_connection()
        for class_id, count in counts.items():
            if connection.execute("SELECT 1 FROM classes WHERE id = ?", (class_id,)).fetchone() is None:
                index.upsert_class(class_id=class_id, name=f"Legacy class {class_id}", color=None)
            connection.execute(
                "INSERT OR REPLACE INTO media_class_counts(media_id, class_id, count) VALUES (?, ?, ?)",
                (media_id, class_id, count),
            )

    @staticmethod
    def _recompute_summary_stats(index: ProjectIndex) -> None:
        connection = index._get_connection()
        row = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(is_deleted = 0), 0), COALESCE(SUM(object_count), 0) FROM media"
        ).fetchone()
        counts = index.counts_by_status()
        connection.execute(
            """
            INSERT INTO dataset_summary_stats(
                id, total_media, total_active_media, total_annotations,
                unstarted_count, in_progress_count, review_count, done_count,
                skipped_count, last_updated_at
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                total_media=excluded.total_media,
                total_active_media=excluded.total_active_media,
                total_annotations=excluded.total_annotations,
                unstarted_count=excluded.unstarted_count,
                in_progress_count=excluded.in_progress_count,
                review_count=excluded.review_count,
                done_count=excluded.done_count,
                skipped_count=excluded.skipped_count,
                last_updated_at=excluded.last_updated_at
            """,
            (int(row[0]), int(row[1]), int(row[2]), counts["unstarted"], counts["in_progress"], counts["review"], counts["done"], counts["skipped"], datetime.now(UTC).isoformat(timespec="seconds")),
        )

    def _migrate_legacy_annotation_file(self, media_rel_path: str) -> None:
        """Convert a legacy flat '<stem>.json' annotation file to the mirrored '.jsonl' layout."""
        media_abs_path = self.path / media_rel_path
        file_name = Path(media_rel_path).name
        legacy_path = self.annotations_dir / f"{file_name}.json"
        if not legacy_path.exists():
            return

        try:
            with open(legacy_path, "r", encoding="utf-8") as fh:
                legacy_annotations = orjson.loads(fh.read())
        except (OSError, orjson.JSONDecodeError):
            print(f"Skipping unreadable legacy annotation file: {legacy_path}")
            return
        if not isinstance(legacy_annotations, list):
            return

        new_path = self.annotation_path_for_image(media_abs_path)
        new_path.parent.mkdir(parents=True, exist_ok=True)
        with open(new_path, "w", encoding="utf-8") as fh:
            for entry in legacy_annotations:
                if isinstance(entry, dict):
                    fh.write(orjson.dumps(entry).decode("utf-8") + "\n")

    @classmethod
    def open(cls, project_path: Path | str) -> Project:
        """Open an existing project.

        Args:
            project_path: Path to the VisVerity project folder.

        Returns:
            Project instance with loaded metadata.
        """
        path = Path(project_path)
        project = cls(path=path)
        project.load_metadata()
        project.load_classes()
        return project

    @classmethod
    def create(cls, project_path: Path | str, name: str, description: str = "") -> Project:
        """Create a new project.

        Args:
            project_path: Path to the VisVerity project folder.
            name: Project name.
            description: Project description.

        Returns:
            Initialized Project instance.
        """
        path = Path(project_path)
        project = cls(path=path, name=name, description=description)
        project.initialize()
        return project

    def archive_project_index(self, metadata_dir: Path | None = None, chunk_size: int = 100_000) -> None:
        """Archives all tables in the project index to the specified path."""
        if metadata_dir is None:
            metadata_dir = self.metadata_dir

        index = self.get_index()
        index.archive(export_dir=metadata_dir, chunk_size=chunk_size)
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
