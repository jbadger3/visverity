from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from PySide6.QtWidgets import QMainWindow

from visverity.annotation.types import Annotation
from visverity.extensions.extension_protocols import ExtensionServicesAPI
from visverity.extensions.api.diagnostics import DiagnosticsExtensionFacade
from visverity.services.runtime_jobs import run_tracked_worker_with_progress
from visverity.app_support.logging_runtime import get_logging_runtime

if TYPE_CHECKING:
    from visverity.services.app_services import AppServices
    from visverity.services.runtime_jobs import BaseWorker


@dataclass(slots=True)
class ServicesExtensionFacade(ExtensionServicesAPI):
    """Minimal service facade used by extension startup scaffolding."""

    _app_services: AppServices
    _extension_id: str = "core"

    def for_extension(
        self, extension_id: str, *, version: str = "unknown"
    ) -> ServicesExtensionFacade:
        if not extension_id or any(character in extension_id for character in "\r\n\0"):
            raise ValueError(
                "Extension identity must be non-empty and contain no line breaks or nulls"
            )
        try:
            runtime = get_logging_runtime()
        except RuntimeError:
            runtime = None
        if runtime is not None:
            runtime.register_extension_version(extension_id, version)
        return ServicesExtensionFacade(self._app_services, extension_id)

    @property
    def diagnostics(self) -> DiagnosticsExtensionFacade:
        return DiagnosticsExtensionFacade(self._extension_id)

    def run_analysis(self, data_path: str) -> dict[str, object]:
        del data_path
        raise NotImplementedError("Extension analysis APIs are not exposed yet")

    def main_window(self) -> QMainWindow:
        return self._app_services.window

    def replace_image_annotations(self, new_annotations: list[Annotation]) -> None:
        """Replace the current image annotations with the provided list of annotations. Undoable operation under the hood."""
        self._app_services.extension_signal_hub.requestReplaceImageAnnotations.emit(
            new_annotations
        )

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
        return run_tracked_worker_with_progress(
            window=self._app_services.window,
            runtime_jobs=self._app_services.runtime_jobs,
            worker=worker,
            category=category,
            on_finished=on_finished,
            on_failed=on_failed,
            title=title,
            preparing_message=preparing_message,
            canceling_message=canceling_message,
            show_output_panel=show_output_panel,
            output_toggle_text=output_toggle_text,
            output_hide_text=output_hide_text,
        )

    def show_all_annotations(self) -> None:
        """Show all annotations for the current image."""
        self._app_services.show_all_annotations()

    def hide_all_annotations(self) -> None:
        """Hide all annotations for the current image."""
        self._app_services.hide_all_annotations()

    def set_annotation_visibility(self, annotation_key: str, visible: bool) -> None:
        """Set the visibility of a specific annotation for the current image."""
        self._app_services.annotation_sync.set_annotation_visibility(
            annotation_key=annotation_key, visible=visible
        )


__all__ = ["ServicesExtensionFacade", "ExtensionServicesAPI"]
