"""Public protocols and context that define the extension contract.

Extensions implement :class:`VisVerityExtension` and receive an
:class:`ExtensionContext` whose members are the only supported way to interact
with the application. Concrete implementations live in ``extensions/api/``.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
import logging
from typing import TYPE_CHECKING, Callable, Mapping, Protocol, Any

from PySide6.QtWidgets import QMainWindow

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
        """Adds a new action to an existing menu.

        Args:
            menu_object_name: Qt object name of the target menu (e.g. ``"menuTools"``).
            action_object_name: Unique Qt object name for the new action.
            text: Label shown in the menu.
            on_triggered: Callback invoked when the action is triggered.
            enabled: Whether the action is initially enabled.
            visible: Whether the action is initially visible.

        Raises:
            ValueError: If a name is empty, the menu is not found, or the action
                already exists.
        """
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
        """Overrides properties of an existing action.

        Only arguments that are not ``None`` are applied.

        Args:
            action_object_name: Qt object name of the action to modify.
            on_triggered: Replacement callback invoked when the action is triggered.
            text: New label for the action.
            enabled: New enabled state.
            visible: New visibility state.

        Raises:
            ValueError: If the name is empty or no such action exists.
        """
        ...


class ExtensionAppStateAPI(Protocol):
    """Scoped, read-oriented access to application state."""

    def get_project_root(self) -> Path | None:
        """Returns the root path of the current project.

        Returns:
            The project root, or ``None`` if no project is open.
        """
        ...

    def get_annotations_dir(self) -> Path | None:
        """Returns the annotations directory of the current project.

        Returns:
            The ``annotations`` directory, or ``None`` if no project is open or
            the directory does not exist.
        """
        ...

    def get_current_image_path(self) -> Path | None:
        """Returns the path of the currently selected image.

        Returns:
            The selected image path, or ``None`` if no image is selected.
        """
        ...

    def subscribe_to_selectedImagePathChanged(self, callback: Callable[[Path], None]) -> None:
        """Subscribes to changes of the selected image.

        Args:
            callback: Called with the new image path whenever the selection changes.
        """
        ...

    def override_workspace_dataset_view(
        self,
        *,
        provider: WorkspaceDatasetProvider | None = None,
        writer: WorkspaceDatasetWriter | None = None,
        active_query: DatasetQuery | None = None,
    ) -> AbstractContextManager[WorkspaceDatasetView]:
        """Temporarily overrides workspace dataset state.

        Use as a context manager. Previous state is restored on exit.

        Args:
            provider: Replacement data provider, or ``None`` to keep the current one.
            writer: Replacement data writer, or ``None`` to keep the current one.
            active_query: Replacement active query, or ``None`` to keep the current one.

        Returns:
            A context manager yielding the overridden dataset view.
        """
        ...

    def get_current_annotations_snapshot(self) -> DatasetAnnotationsSnapshot | None:
        """Returns the annotations snapshot for the currently selected media.

        Returns:
            The current snapshot, or ``None`` if no media is selected.
        """
        ...

    def get_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        """Loads the annotations snapshot for a media item without changing selection.

        Args:
            media_id: Identifier of the media item.

        Returns:
            The annotations snapshot for ``media_id``.
        """
        ...

    def count_media(self) -> int:
        """Counts media items in the active query slice.

        Returns:
            The number of matching media items.
        """
        ...

    def get_media_page(self, *, limit: int, offset: int = 0) -> list[DatasetMediaItem]:
        """Returns a deterministic page of media for the active query slice.

        Args:
            limit: Maximum number of items to return.
            offset: Number of items to skip.

        Returns:
            The media items for the requested page.
        """
        ...

    def replace_annotations(
        self,
        *,
        annotations: list[dict[str, Any]],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        """Replaces all annotations for a media item.

        Args:
            annotations: New annotation records.
            reason: Human-readable reason recorded with the change.
            media_id: Target media item. Defaults to the currently selected media.

        Returns:
            The write outcome; ``ok`` is ``False`` with an error on failure.
        """
        ...

    def update_annotation(
        self,
        *,
        annotation_key: str,
        patch: dict[str, Any],
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        """Applies a partial update to a single annotation.

        Args:
            annotation_key: Key identifying the annotation to update.
            patch: Fields to change on the annotation.
            media_id: Target media item. Defaults to the currently selected media.

        Returns:
            The write outcome; ``ok`` is ``False`` with an error on failure.
        """
        ...

    def delete_annotations(
        self,
        *,
        annotation_keys: list[str],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        """Deletes one or more annotations from a media item.

        Args:
            annotation_keys: Keys of the annotations to delete.
            reason: Human-readable reason recorded with the change.
            media_id: Target media item. Defaults to the currently selected media.

        Returns:
            The write outcome; ``ok`` is ``False`` with an error on failure.
        """
        ...


class ExtensionDiagnosticsAPI(Protocol):
    """Local diagnostics access; registering a sink does not authorize remote uploads."""

    @property
    def logger(self) -> logging.LoggerAdapter:
        """Identity-bound logger; scalar context goes in extra={\"fields\": {...}}."""
        ...

    @property
    def log_directory(self) -> Path:
        """Directory where the application writes its log files."""
        ...

    def set_level(self, level: str, *, component: str | None = None) -> None:
        """Sets a logging level.

        Args:
            level: Level name (e.g. ``"DEBUG"``).
            component: Logger name within the ``visverity.`` namespace to change.
                If ``None``, the root application logger is changed.
        """
        ...

    def register_sink(self, sink: Callable[[Mapping[str, Any]], None]) -> Callable[[], None]:
        """Receives immutable sanitized events on the logging thread.

        Sinks must return promptly, must not update Qt widgets directly, and are
        disabled on failure. Cleanup does not interrupt an in-flight callback.

        Args:
            sink: Callback invoked with each event.

        Returns:
            A function that unregisters the sink.
        """
        ...

    def register_provider(self, name: str, provider: Callable[[], dict[str, Any]]) -> Callable[[], None]:
        """Registers a local diagnostic contribution.

        Providers must return promptly and only scalar values.

        Args:
            name: Provider name, unique for this extension.
            provider: Callable returning a dictionary of scalar diagnostic fields.

        Returns:
            A function that unregisters the provider.
        """
        ...

    def export_bundle(self, destination: Path, *, include_crashes: bool = False) -> Path:
        """Exports sanitized local diagnostics; never uploads.

        Call only after explicit user approval.

        Args:
            destination: Output path for the bundle.
            include_crashes: Whether to include crash reports.

        Returns:
            The path of the exported bundle.
        """
        ...


class ExtensionServicesAPI(Protocol):
    """Restricted access to a small safe subset of services."""

    def for_extension(self, extension_id: str, *, version: str = "unknown") -> ExtensionServicesAPI:
        """Creates an identity-bound service scope for ``ExtensionHost``.

        Args:
            extension_id: Unique identifier of the extension.
            version: Extension version recorded for diagnostics.

        Returns:
            A services API bound to ``extension_id``.
        """
        ...

    @property
    def diagnostics(self) -> ExtensionDiagnosticsAPI:
        """Diagnostics API bound to this extension's identity."""
        ...

    def run_analysis(self, data_path: str) -> dict[str, object]:
        """Reserved for future use.

        Args:
            data_path: Path to the data to analyze.

        Raises:
            NotImplementedError: Extension analysis APIs are not exposed yet.
        """
        ...

    def main_window(self) -> QMainWindow:
        """Returns the application's main window."""
        ...
    
    def replace_image_annotations(self, new_annotations: list[dict[str, Any]]) -> None:
        """Replaces the current image's annotations as an undoable operation.

        Args:
            new_annotations: Annotation records that replace the existing ones.
        """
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
        """Runs a worker in the background queue with a progress dialog.

        Args:
            worker: Worker to execute.
            category: Job category used by the runtime job queue.
            on_finished: Called with the worker's result dictionary on success.
            on_failed: Called with an error message if the worker fails.
            title: Title of the progress dialog.
            preparing_message: Message shown while the job is starting.
            canceling_message: Message shown while the job is being canceled.
            show_output_panel: Whether to show a collapsible output panel.
            output_toggle_text: Label of the button that shows the output panel.
            output_hide_text: Label of the button that hides the output panel.

        Returns:
            The identifier of the submitted job.
        """
        ...

    def show_all_annotations(self) -> None:
        """Shows all annotations for the current image."""
        ...

    def hide_all_annotations(self) -> None:
        """Hides all annotations for the current image."""
        ...

    def set_annotation_visibility(self, annotation_key: str, visible: bool) -> None:
        """Sets the visibility of a single annotation on the current image.

        Args:
            annotation_key: Key identifying the annotation.
            visible: Whether the annotation should be shown.
        """
        ...


@dataclass(slots=True)
class ExtensionContext:
    """Guarded dependencies provided to extensions at startup.

    Attributes:
        ui: Approved UI hooks such as menu actions.
        state: Read-oriented access to application state.
        services: Safe service calls, bound to the extension's identity.
    """

    ui: UIExtensionAPI
    state: ExtensionAppStateAPI
    services: ExtensionServicesAPI


class VisVerityExtension(Protocol):
    """Contract for optional extensions.

    Attributes:
        extension_id: Unique, non-empty identifier of the extension.
        display_name: Non-empty human-readable name of the extension.
    """

    extension_id: str
    display_name: str

    def initialize(self, context: ExtensionContext) -> None:
        """Called once at startup to let the extension attach itself.

        Args:
            context: Guarded facades for UI, state, and services.
        """
        ...