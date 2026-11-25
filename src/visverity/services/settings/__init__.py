from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from visverity.services.settings.settings_controller import SettingsController

__all__ = ["SettingsController"]


def __getattr__(name: str):
    if name == "SettingsController":
        from visverity.services.settings.settings_controller import SettingsController

        return SettingsController
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
