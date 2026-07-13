"""VisVerity project structure and management."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from visverity.projects.project_index import ProjectIndex


@dataclass
class Project:
    """Represents a VisVerity project (.slproj folder).

    A project folder contains:
    - annotations/ : folder containing image annotation JSON files in COCO format
    - metadata.json : project-level metadata (name, description, categories, etc.)

    Attributes:
        path: Path to the .slproj project folder.
        name: Project name.
        description: Project description.
        categories: List of annotation category definitions.
        images_root: Root directory for underlying source images.
    """

    path: Path
    name: str = ""
    description: str = ""
    categories: list[dict[str, Any]] = field(default_factory=list)
    images_root: str = ""

    @property
    def annotations_dir(self) -> Path:
        """Return the annotations subdirectory path."""
        return self.path / "annotations"

    @property
    def metadata_path(self) -> Path:
        """Return the metadata.json file path."""
        return self.path / "metadata.json"

    @property
    def index_path(self) -> Path:
        """Return the index.sqlite file path."""
        return self.path / "index.sqlite"

    @property
    def is_project_folder(self) -> bool:
        """Return True when this project points to a .slproj folder."""
        return self.path.suffix.lower() == ".slproj"

    def initialize(self) -> None:
        """Create the project folder structure.

        Creates:
        - .slproj folder
        - annotations/ subdirectory
        - metadata.json file
        """
        self.path.mkdir(parents=True, exist_ok=True)
        self.annotations_dir.mkdir(exist_ok=True)
        self.save_metadata()
        index = self.get_index()
        index.close()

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
            "categories": self.categories,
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
        self.categories = metadata.get("categories", [])
        self.images_root = metadata.get("images_root", "")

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
        """List all annotation JSON files in the project.

        Returns:
            Sorted list of annotation file paths.
        """
        if not self.annotations_dir.exists():
            return []

        json_files = sorted(self.annotations_dir.glob("*.json"))
        return json_files

    def delete_image(self, image_path: Path | str) -> None:
        """Remove an image asset from index and delete associated annotation files."""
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
                deleted = index.delete_asset_by_rel_path(rel_path)
            if not deleted:
                index.delete_asset_by_source_path(str(normalized_path))
        finally:
            index.close()

        # Current annotation IO uses image filename + ".json"; also clean legacy stem path.
        primary_annotation_path = self.annotations_dir / f"{normalized_path.name}.json"
        legacy_annotation_path = self.annotation_path(normalized_path.name)
        for path in (primary_annotation_path, legacy_annotation_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    @classmethod
    def open(cls, project_path: Path | str) -> Project:
        """Open an existing project.

        Args:
            project_path: Path to the .slproj project folder.

        Returns:
            Project instance with loaded metadata.
        """
        path = Path(project_path)
        project = cls(path=path)
        project.load_metadata()
        return project

    @classmethod
    def create(cls, project_path: Path | str, name: str, description: str = "") -> Project:
        """Create a new project.

        Args:
            project_path: Path to the .slproj project folder.
            name: Project name.
            description: Project description.

        Returns:
            Initialized Project instance.
        """
        path = Path(project_path)
        project = cls(path=path, name=name, description=description)
        project.initialize()
        return project
