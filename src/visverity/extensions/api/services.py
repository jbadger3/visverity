from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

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

__all__ = ["ServicesExtensionFacade", "ExtensionServicesAPI"]
