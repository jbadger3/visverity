"""Recent project persistence for VisVerity."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings

from visverity.projects.project import Project, UnsupportedProjectVersionError
from visverity.services.settings import settings_defaults as defaults


class RecentProjectsController:
    """Stores and retrieves recent VisVerity project folders via QSettings."""

    SETTINGS_KEY = "recentProjects"

    def __init__(self, max_items: int = defaults.RECENT_PROJECTS_MAX_ITEMS) -> None:
        self._settings = QSettings("DabblingBadgerLLC", "VisVerity")
        self._max_items = max_items

    def add_project(self, project_path: Path | str) -> None:
        """Insert a project at the top of the recent list."""
        project = Path(project_path).expanduser().resolve()
        as_str = str(project)

        current = [str(path) for path in self.get_recent_projects()]
        if as_str in current:
            current.remove(as_str)

        current.insert(0, as_str)
        self._settings.setValue(self.SETTINGS_KEY, current[: self._max_items])

    def get_recent_projects(self) -> list[Path]:
        """Return valid recent VisVerity project folders in most-recent-first order."""
        raw_value = self._settings.value(
            self.SETTINGS_KEY, list(defaults.RECENT_PROJECTS)
        )

        if isinstance(raw_value, str):
            raw_paths = [raw_value]
        elif isinstance(raw_value, list):
            raw_paths = [str(item) for item in raw_value]
        else:
            raw_paths = []

        projects: list[Path] = []
        for raw_path in raw_paths:
            path = Path(raw_path)
            if not path.exists() or not path.is_dir():
                continue
            try:
                Project(path=path).validate_project_folder()
            except UnsupportedProjectVersionError:
                pass
            except ValueError:
                continue
            projects.append(path)

        # Persist cleaned list to remove stale entries.
        cleaned = [str(path) for path in projects[: self._max_items]]
        self._settings.setValue(self.SETTINGS_KEY, cleaned)
        return projects[: self._max_items]

    def clear(self) -> None:
        """Clear all recent projects."""
        self._settings.remove(self.SETTINGS_KEY)
