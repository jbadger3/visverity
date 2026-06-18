from __future__ import annotations

from dataclasses import dataclass

from typing import Any

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QDockWidget, QMainWindow


_DOCK_VISIBILITY_KEY_BY_OBJECT = {
    "mediaDockWidget": "window/docks/media_visible",
    "categoriesDockWidget": "window/docks/categories_visible",
    "annotationsDockWidget": "window/docks/annotations_visible",
    "samDockWidget": "window/docks/sam_visible",
}


@dataclass(slots=True)
class SettingsController:
    """Controller scaffold for main-window settings workflow."""

    def get_setting(self, key: str, default: Any | None = None) -> Any:
        settings = QSettings()
        return settings.value(key, default)

    def save_setting(self, key: str, value: Any) -> None:
        settings = QSettings()
        settings.setValue(key, value)
        settings.sync()

    def save_window_settings(self, window: QMainWindow) -> None:
        state = window.saveState(1)
        self.save_setting("window/width", window.width())
        self.save_setting("window/height", window.height())
        self.save_setting("window/state", state)
        self.save_setting("window/state_schema", "dock-layout-v2")

        find_child = getattr(window, "findChild", None)
        if not callable(find_child):
            return

        for dock_name, key in _DOCK_VISIBILITY_KEY_BY_OBJECT.items():
            dock = find_child(QDockWidget, dock_name)
            if dock is None:
                continue
            self.save_setting(key, bool(dock.isVisible()))
