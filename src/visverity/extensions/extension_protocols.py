from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Protocol

if TYPE_CHECKING:
    from visverity.dataset.domain import DatasetSlice
    from visverity.dataset.workspace_dataset_protocols import WorkspaceDatasetProvider, WorkspaceDatasetWriter
    from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView


class UIExtensionAPI(Protocol):
    """Supported UI attachment operations for extensions."""

    def add_menu_action(
        self,
        *,
        menu_object_name: str,
        action_object_name: str,
        text: str,
        on_triggered: Callable[[], None],
        enabled: bool = True,
        visible: bool = True,
    ) -> None:
        ...

    def override_menu_action(
        self,
        *,
        action_object_name: str,
        on_triggered: Callable[[], None] | None = None,
        text: str | None = None,
        enabled: bool | None = None,
        visible: bool | None = None,
    ) -> None:
        ...


class ExtensionAppStateAPI(Protocol):
    """Scoped, read-oriented access to application state."""

    def get_project_root(self) -> Path | None:
        """Return the root path of the current project, or None if no project is open."""
        ...

    def get_annotations_dir(self) -> Path | None:
        """Return the path to the annotations directory of the current project, or None if no project is open."""
        ...
        
    def subscribe_to_selectedImagePathChanged(self, callback: Callable[[Path], None]) -> None:
        ...

    def override_workspace_dataset_view(
        self,
        *,
        provider: WorkspaceDatasetProvider | None = None,
        writer: WorkspaceDatasetWriter | None = None,
        active_slice: DatasetSlice | None = None,
    ) -> AbstractContextManager[WorkspaceDatasetView]:
        """Temporarily override workspace dataset seam state for extension-owned workflows."""
        ...


class ExtensionServicesAPI(Protocol):
    """Restricted access to a small safe subset of services."""

    def log_message(self, message: str, level: str = "INFO") -> None:
        ...

    def run_analysis(self, data_path: str) -> dict[str, object]:
        ...


@dataclass(slots=True)
class ExtensionContext:
    """Guarded dependencies provided to extensions at startup."""

    ui: UIExtensionAPI
    state: ExtensionAppStateAPI
    services: ExtensionServicesAPI


class VisVerityExtension(Protocol):
    """Contract for optional extensions."""

    extension_id: str
    display_name: str

    def initialize(self, context: ExtensionContext) -> None:
        ...