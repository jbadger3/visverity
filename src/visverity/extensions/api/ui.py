from __future__ import annotations

from typing import TYPE_CHECKING, Callable, cast

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow, QMenu

from visverity.extensions.extension_protocols import UIExtensionAPI

__all__ = ["UIExtensionAPI", "QtUIExtensionAPI"]


class QtUIExtensionAPI(UIExtensionAPI):
    """Qt-backed adapter for the UI extension protocol.

    DO NOT instantiate this class directly. Instead utilize the
    context passed in from the initialize method on your extension implementation.
    """

    def __init__(self, window: QMainWindow) -> None:
        self._window = window

    def add_menu(
        self, *, menu_object_name: str, text: str, before_menu_object_name: str
    ) -> None:
        normalized_name = menu_object_name.strip()
        if not normalized_name:
            raise ValueError("menu_object_name cannot be empty")
        if self._window.findChild(QMenu, normalized_name) is not None:
            raise ValueError(f"Menu already exists: {normalized_name}")
        before = self._require_menu(before_menu_object_name)
        menubar = self._window.menuBar()
        if before.menuAction() not in menubar.actions():
            raise ValueError("The insertion target must be a top-level menu")
        menu = QMenu(str(text), menubar)
        menu.setObjectName(normalized_name)
        menubar.insertMenu(before.menuAction(), menu)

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
        menu = self._require_menu(menu_object_name)
        normalized_action_name = action_object_name.strip()
        if not normalized_action_name:
            raise ValueError("action_object_name cannot be empty")
        if self._window.findChild(QAction, normalized_action_name) is not None:
            raise ValueError(f"Action already exists: {normalized_action_name}")

        action = QAction(str(text), menu)
        action.setObjectName(normalized_action_name)
        action.setEnabled(bool(enabled))
        action.setVisible(bool(visible))
        self._bind_action_trigger(action, on_triggered)
        menu.addAction(action)

    def override_menu_action(
        self,
        *,
        action_object_name: str,
        on_triggered: Callable[[], None] | None = None,
        text: str | None = None,
        enabled: bool | None = None,
        visible: bool | None = None,
    ) -> None:
        action = self._require_action(action_object_name)
        if on_triggered is not None:
            self._bind_action_trigger(action, on_triggered)
        if text is not None:
            action.setText(str(text))
        if enabled is not None:
            action.setEnabled(bool(enabled))
        if visible is not None:
            action.setVisible(bool(visible))

    def _require_menu(self, menu_object_name: str) -> QMenu:
        normalized_name = menu_object_name.strip()
        if not normalized_name:
            raise ValueError("menu_object_name cannot be empty")
        menu = self._window.findChild(QMenu, normalized_name)
        if menu is None:
            raise ValueError(f"Menu not found: {normalized_name}")
        return menu

    def _require_action(self, action_object_name: str) -> QAction:
        normalized_name = action_object_name.strip()
        if not normalized_name:
            raise ValueError("action_object_name cannot be empty")
        action = self._window.findChild(QAction, normalized_name)
        if action is None:
            raise ValueError(f"Action not found: {normalized_name}")
        return action

    @staticmethod
    def _bind_action_trigger(action: QAction, callback: Callable[[], None]) -> None:
        try:
            action.triggered.disconnect()
        except (RuntimeError, RuntimeWarning, TypeError):
            pass
        action.triggered.connect(lambda _checked=False: callback())


if TYPE_CHECKING:
    # Static-only conformance assertion so protocol drift is flagged by type checkers.
    _ui_protocol_conformance_check: UIExtensionAPI = QtUIExtensionAPI(
        cast(QMainWindow, None)
    )
