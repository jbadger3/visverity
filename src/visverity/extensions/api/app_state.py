from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from visverity.extensions.extension_protocols import ExtensionAppStateAPI
from visverity.state.app_state import AppState


@dataclass(slots=True)
class AppStateExtensionFacade(ExtensionAppStateAPI):
    """Minimal app-state facade used by extension startup scaffolding."""

    _app_state: AppState

    # Project related
    def get_project_root(self) -> Path | None:
        project = self._app_state.project.current_project
        return project.path if project else None

    def get_annotations_dir(self) -> Path | None:
        project = self._app_state.project.current_project
        annotations = project.path / "annotations" if project else None
        return annotations if annotations and annotations.exists() else None

    def subscribe_to_selectedImagePathChanged(self, callback: Callable[[Path], None]) -> None:
        self._app_state.selection.selectedImagePathChanged.connect(callback)

__all__ = ["AppStateExtensionFacade", "ExtensionAppStateAPI"]
