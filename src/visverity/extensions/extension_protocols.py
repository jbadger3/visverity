from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol, TYPE_CHECKING

from PySide6.QtWidgets import QMainWindow

from visverity.state.app_state import AppState

if TYPE_CHECKING:
    from visverity.services.app_services import AppServices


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

    def get_current_project_id(self) -> str | None:
        ...

    def subscribe_to_selection_changes(self, callback: Callable[[list[str]], None]) -> None:
        ...


class ExtensionServicesAPI(Protocol):
    """Restricted access to a small safe subset of services."""

    def log_message(self, message: str, level: str = "INFO") -> None:
        ...

    def run_analysis(self, data_path: str) -> dict[str, object]:
        ...


@dataclass(slots=True)
class AppStateExtensionFacade:
    """Minimal app-state facade used by extension startup scaffolding."""

    _app_state: AppState

    def get_current_project_id(self) -> str | None:
        project = self._app_state.project.current_project
        if project is None:
            return None
        return str(project.path)

    def subscribe_to_selection_changes(self, callback: Callable[[list[str]], None]) -> None:
        def _on_selection_changed(value: object) -> None:
            if value is None:
                callback([])
                return
            if isinstance(value, (list, tuple)):
                callback([str(item) for item in value])
                return
            callback([str(value)])

        self._app_state.selection.selectedImagePathChanged.connect(_on_selection_changed)


@dataclass(slots=True)
class ServicesExtensionFacade:
    """Minimal service facade used by extension startup scaffolding."""

    _app_services: AppServices

    def log_message(self, message: str, level: str = "INFO") -> None:
        self._app_services.debug_trace(f"[{level}] {message}")

    def run_analysis(self, data_path: str) -> dict[str, object]:
        del data_path
        raise NotImplementedError("Extension analysis APIs are not exposed yet")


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