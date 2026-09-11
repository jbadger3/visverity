"""VisVerity project structure and management."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from typing import Any

from numpy.strings import index

from visverity.projects.project_index import ProjectIndex

#MIGRATE
import sqlite3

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
        images_root: Root directory for underlying source images.
    """

    path: Path
    name: str = ""
    description: str = ""
    classes: list[dict[str, Any]] = field(default_factory=list)
    images_root: str = ""

    @property
    def annotations_dir(self) -> Path:
        """Return the annotations subdirectory path."""
        return self.path / "annotations"

    @property
    def media_dir(self) -> Path:
        """Return the media subdirectory path (root for copied source files)."""
        return self.path / "media"

    @property
    def metadata_path(self) -> Path:
        """Return the metadata.json file path."""
        return self.path / "metadata.json"

    @property
    def index_path(self) -> Path:
        """Return the project_index.duckdb file path."""
        return self.path / "project_index.duckdb"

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
        """Create the project folder structure.

        Creates:
        - project folder
        - annotations/ subdirectory
        - media/ subdirectory
        - .oxen/ placeholder (real Oxen repo init lands with the Oxen wrapper)
        - metadata.json file
        """
        self.path.mkdir(parents=True, exist_ok=True)
        self.annotations_dir.mkdir(exist_ok=True)
        self.media_dir.mkdir(exist_ok=True)
        (self.path / ".oxen").mkdir(exist_ok=True)
        self.save_metadata()
        index = self.get_index()
        index.close()

    def migrate_legacy_media_folder(self) -> bool:
        """Rename a legacy images/ folder to media/ and rewrite index rel_paths.

        Returns True if a migration was performed.
        """
        legacy_dir = self.path / "images"
        if not legacy_dir.is_dir():
            return False
        if self.media_dir.exists():
            # Both exist; leave the legacy folder alone for manual inspection.
            return False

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
            "images_root": self.images_root,
        }
        with open(self.metadata_path, "w") as f:
            json.dump(metadata, f, indent=2)

    def load_metadata(self) -> None:
        """Load metadata.json from the project folder."""
        if not self.metadata_path.exists():
            return

        with open(self.metadata_path, "r") as f:
            metadata = json.load(f)

        self.name = metadata.get("name", "")
        self.description = metadata.get("description", "")
        self.images_root = metadata.get("images_root", "")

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

    def annotation_path(self, image_filename: str) -> Path:
        """Return the annotation path for a given image.

        Args:
            image_filename: Name of the image file (e.g., "photo.jpg").

        Returns:
            Path to the corresponding JSON annotation file.
        """
        name_stem = Path(image_filename).stem
        return self.annotations_dir / f"{name_stem}.json"

    def list_annotations(self) -> list[Path]:
        """List all annotation JSONL files in the project.

        Returns:
            Sorted list of annotation file paths.
        """
        if not self.annotations_dir.exists():
            return []

        jsonl_files = sorted(self.annotations_dir.glob("*.jsonl"))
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
            try:
                rel_path = normalized_path.relative_to(self.path.resolve()).as_posix()
            except ValueError:
                rel_path = None

            deleted = False
            if rel_path:
                deleted = index.delete_media_by_rel_path(rel_path)
            if not deleted:
                index.delete_media_by_source_path(str(normalized_path))
        finally:
            index.close()

        # Current annotation IO uses image filename + ".jsonl"; also clean legacy stem path.
        primary_annotation_path = self.annotations_dir / f"{normalized_path.name}.jsonl"
        legacy_annotation_path = self.annotation_path(normalized_path.name)
        for path in (primary_annotation_path, legacy_annotation_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def migrate_legacy_project(self) -> None:
        """Migrate legacy project structure to the current format."""
        print("Legacy project detected.  Starting migration.")
        print("Making missing dirs")
        # ensure media dir exists
        self.media_dir.mkdir(parents=True, exist_ok=True)
        # make fake .oxen dir
        (self.path / ".oxen").mkdir(exist_ok=True)
        print("Loading metadata")
        with open(self.path / "metadata.json", "r") as fh:
            metadata = json.load(fh)
        self.name = metadata.get("name", self.path.stem)
        self.description = metadata.get("description", "")
        self.images_root = metadata.get("images_root", "")
        self.save_metadata()

        #write all the legacy categories to the duck db index
        legacy_categories = metadata.get("categories", [])

        index = self.get_index()
        old_index_path = self.path / "index.sqlite"
        if not old_index_path.exists():
            print("Old index not found.")

        old_index = sqlite3.connect(old_index_path)
        cursor = old_index.cursor()
        cursor.execute('SELECT * from assets')
        asset_rows = cursor.fetchall()
        #get all old assets
        
        
        
        index.close()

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
        # MIGRATE
        if project.path.suffix == ".slproj" and project.path.is_dir():
            project.migrate_legacy_project()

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
