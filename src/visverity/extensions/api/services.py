"""Concrete services facade exposed to extensions as ``ExtensionContext.services``.

Wraps :class:`AppServices` so extensions can run background jobs, edit annotations,
and control annotation visibility without access to the full service layer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from PySide6.QtWidgets import QMainWindow

from visverity.extensions.extension_protocols import ExtensionServicesAPI
from visverity.extensions.api.diagnostics import DiagnosticsExtensionFacade
from visverity.services.runtime_jobs import run_tracked_worker_with_progress
from visverity.app_support.logging_runtime import get_logging_runtime

if TYPE_CHECKING:
	from visverity.services.app_services import AppServices
	from visverity.services.runtime_jobs import BaseWorker


@dataclass(slots=True)
class ServicesExtensionFacade(ExtensionServicesAPI):
	"""Minimal service facade used by extension startup scaffolding.

	Attributes:
		_app_services: Application services wrapped by this facade.
		_extension_id: Identity of the extension this facade is bound to.
	"""

	_app_services: AppServices
	_extension_id: str = "core"

	def for_extension(self, extension_id: str, *, version: str = "unknown") -> ServicesExtensionFacade:
		"""Creates an identity-bound facade for an extension.

		The extension version is registered with the logging runtime when available.

		Args:
			extension_id: Unique identifier of the extension.
			version: Extension version recorded for diagnostics.

		Returns:
			A new facade bound to ``extension_id``.

		Raises:
			ValueError: If ``extension_id`` is empty or contains line breaks or nulls.
		"""
		if not extension_id or any(character in extension_id for character in "\r\n\0"):
			raise ValueError("Extension identity must be non-empty and contain no line breaks or nulls")
		try:
			runtime = get_logging_runtime()
		except RuntimeError:
			runtime = None
		if runtime is not None:
			runtime.register_extension_version(extension_id, version)
		return ServicesExtensionFacade(self._app_services, extension_id)

	@property
	def diagnostics(self) -> DiagnosticsExtensionFacade:
		"""Diagnostics facade bound to this extension's identity."""
		return DiagnosticsExtensionFacade(self._extension_id)

	def run_analysis(self, data_path: str) -> dict[str, object]:
		"""Reserved for future use.

		Args:
			data_path: Path to the data to analyze (currently unused).

		Raises:
			NotImplementedError: Always; extension analysis APIs are not exposed yet.
		"""
		del data_path
		raise NotImplementedError("Extension analysis APIs are not exposed yet")

	def main_window(self) -> QMainWindow:
		"""Returns the application's main window."""
		return self._app_services.window
	
	def replace_image_annotations(self, new_annotations: list[dict[str, Any]]) -> None:
		"""Replaces the current image's annotations.

		The change is recorded as an undoable operation.

		Args:
			new_annotations: Annotation records that replace the existing ones.
		"""
		self._app_services.extension_signal_hub.requestReplaceImageAnnotations.emit(new_annotations)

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
		"""Shows all annotations for the current image."""
		self._app_services.show_all_annotations()

	def hide_all_annotations(self) -> None:
		"""Hides all annotations for the current image."""
		self._app_services.hide_all_annotations()
	
	def set_annotation_visibility(self, annotation_key: str, visible: bool) -> None:
		"""Sets the visibility of a single annotation on the current image.

		Args:
			annotation_key: Key identifying the annotation.
			visible: Whether the annotation should be shown.
		"""
		self._app_services.annotation_sync.set_annotation_visibility(annotation_key=annotation_key, visible=visible)

__all__ = ["ServicesExtensionFacade", "ExtensionServicesAPI"]
