from __future__ import annotations

from dataclasses import dataclass

from typing import Any

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QMainWindow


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
        self.save_setting("window/width", window.width())
        self.save_setting("window/height", window.height())
