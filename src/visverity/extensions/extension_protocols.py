from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
import logging
from typing import TYPE_CHECKING, Callable, Mapping, Protocol, Any

from PySide6.QtWidgets import QMainWindow

from visverity.annotation.types import Annotation
from visverity.dataset.domain import DatasetAnnotationsSnapshot

if TYPE_CHECKING:
    from visverity.dataset.domain import DatasetMediaItem, DatasetQuery
    from visverity.dataset.workspace_dataset_protocols import (
        WorkspaceDatasetProvider,
        WorkspaceDatasetWriteResult,
        WorkspaceDatasetWriter,
    )
    from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
    from visverity.services.runtime_jobs import BaseWorker


class UIExtensionAPI(Protocol):
    """Supported UI attachment operations for extensions."""

    def add_menu(
        self, *, menu_object_name: str, text: str, before_menu_object_name: str
    ) -> None:
        """Insert a top-level menu before an existing top-level menu."""
        ...

    def add_menu_action(
        self,
        *,
        menu_object_name: str,
        action_object_name: str,
        text: str,
        on_triggered: Callable[[], None],
        enabled: bool = True,
        visible: bool = True,
    ) -> None: ...

    def override_menu_action(
        self,
        *,
        action_object_name: str,
        on_triggered: Callable[[], None] | None = None,
        text: str | None = None,
        enabled: bool | None = None,
        visible: bool | None = None,
    ) -> None: ...


class ExtensionAppStateAPI(Protocol):
    """Scoped, read-oriented access to application state."""

    def get_dataset_root(self) -> Path | None:
        """Return the root path of the current dataset, or None if no dataset is open."""
        ...

    def get_annotations_dir(self) -> Path | None:
        """Return the path to the annotations directory of the current dataset, or None if no dataset is open."""
        ...

    def get_current_image_path(self) -> Path | None:
        """Return the path to the currently selected image, or None if no image is selected."""
        ...

    def subscribe_to_selectedImagePathChanged(
        self, callback: Callable[[Path], None]
    ) -> None: ...

    def override_workspace_dataset_view(
        self,
        *,
        provider: WorkspaceDatasetProvider | None = None,
        writer: WorkspaceDatasetWriter | None = None,
        active_query: DatasetQuery | None = None,
    ) -> AbstractContextManager[WorkspaceDatasetView]:
        """Temporarily override workspace dataset seam state for extension-owned workflows."""
        ...

    def get_current_annotations_snapshot(self) -> DatasetAnnotationsSnapshot | None:
        """Return the current annotations snapshot, or None if no dataset is open."""
        ...

    def get_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        """Return annotations snapshot for a specific media id."""
        ...

    def count_media(self) -> int:
        """Return the number of media rows visible in the current active slice."""
        ...

    def get_media_page(self, *, limit: int, offset: int = 0) -> list[DatasetMediaItem]:
        """Return a deterministic page of media for the current active slice."""
        ...

    def replace_annotations(
        self,
        *,
        annotations: list[Annotation],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        """Replace annotations for a media item or the currently selected item."""
        ...

    def update_annotation(
        self,
        *,
        annotation_key: str,
        annotation: Annotation,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        """Apply a partial annotation update for a media item or selected item."""
        ...

    def delete_annotations(
        self,
        *,
        annotation_keys: list[str],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        """Delete one or more annotations for a media item or selected item."""
        ...


class ExtensionDiagnosticsAPI(Protocol):
    """Local diagnostics access; registering a sink does not authorize remote uploads."""

    @property
    def logger(self) -> logging.LoggerAdapter:
        """Identity-bound logger; scalar context goes in extra={\"fields\": {...}}."""
        ...

    @property
    def log_directory(self) -> Path: ...

    def set_level(self, level: str, *, component: str | None = None) -> None: ...

    def register_sink(
        self, sink: Callable[[Mapping[str, Any]], None]
    ) -> Callable[[], None]:
        """Receive immutable sanitized events on the logging thread; return cleanup.

        Sinks must return promptly, must not update Qt widgets directly, and are
        disabled on failure. Cleanup does not interrupt an in-flight callback.
        """
        ...

    def register_provider(
        self, name: str, provider: Callable[[], dict[str, Any]]
    ) -> Callable[[], None]:
        """Register a local, prompt scalar-only diagnostic contribution; return cleanup."""
        ...

    def export_bundle(
        self, destination: Path, *, include_crashes: bool = False
    ) -> Path:
        """Export local sanitized diagnostics after explicit user approval; never upload."""
        ...


class ExtensionServicesAPI(Protocol):
    """Restricted access to a small safe subset of services."""

    def for_extension(
        self, extension_id: str, *, version: str = "unknown"
    ) -> ExtensionServicesAPI:
        """Create an identity-bound service scope for ExtensionHost."""
        ...

    @property
    def diagnostics(self) -> ExtensionDiagnosticsAPI: ...

    def run_analysis(self, data_path: str) -> dict[str, object]: ...

    def main_window(self) -> QMainWindow:
        """Return the main window controller."""
        ...

    def replace_image_annotations(self, new_annotations: list[Annotation]) -> None:
        """Replace the current image annotations with the provided list of annotations. Undoable operation under the hood."""
        ...

    def run_worker_with_progress(
        self,
        *,
        worker: BaseWorker,
        category: str,
        on_finished: Callable[[dict[str, Any]], None],
        on_failed: Callable[[str], None],
        title: str,
        preparing_message: str,
        canceling_message: str,
        show_output_panel: bool = False,
        output_toggle_text: str = "Show details",
        output_hide_text: str = "Hide details",
    ) -> str:
        """Run a background worker via centralized runtime jobs with progress UI."""
        ...

    def show_all_annotations(self) -> None:
        """Show all annotations for the current image."""
        ...

    def hide_all_annotations(self) -> None:
        """Hide all annotations for the current image."""
        ...

    def set_annotation_visibility(self, annotation_key: str, visible: bool) -> None:
        """Set the visibility of a specific annotation for the current image."""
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

    def initialize(self, context: ExtensionContext) -> None: ...
