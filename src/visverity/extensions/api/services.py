from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import QMainWindow

from visverity.extensions.extension_protocols import ExtensionServicesAPI

if TYPE_CHECKING:
	from visverity.services.app_services import AppServices


@dataclass(slots=True)
class ServicesExtensionFacade(ExtensionServicesAPI):
	"""Minimal service facade used by extension startup scaffolding."""
	_app_services: AppServices

	def log_message(self, message: str, level: str = "INFO") -> None:
		self._app_services.debug_trace(f"[{level}] {message}")

	def run_analysis(self, data_path: str) -> dict[str, object]:
		del data_path
		raise NotImplementedError("Extension analysis APIs are not exposed yet")

	def main_window(self) -> QMainWindow:
		return self._app_services.window
	
	def replace_image_annotations(self, new_annotations: list[dict[str, Any]]) -> None:
		"""Replace the current image annotations with the provided list of annotations. Undoable operation under the hood."""
		self._app_services.extension_signal_hub.requestReplaceImageAnnotations.emit(new_annotations)
	
__all__ = ["ServicesExtensionFacade", "ExtensionServicesAPI"]
