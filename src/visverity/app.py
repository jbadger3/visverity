from __future__ import annotations

import logging
import os
import sys

import qdarktheme
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

from PySide6.QtCore import QCoreApplication, Qt

from visverity.services.app_services import AppServices
from visverity.extensions import (
    AppStateExtensionFacade,
    ServicesExtensionFacade,
    ExtensionContext,
    ExtensionHost,
)
from visverity.extensions.api.ui import QtUIExtensionAPI

from visverity.services.settings import settings_keys as settings_module
from visverity.resources import toolbar_icons as main_window_toolbar_module
from visverity.projects.recent_projects_controller import RecentProjectsController
import visverity.resources.resources_rc  # noqa: F401  registers bundled Qt resources
from visverity.state.app_state import AppState, app_state
from visverity.app_support.logging_runtime import (
    LoggingConfig, configure_logging, parse_logging_arguments, shutdown_logging,
)
from visverity.app_support.paths import get_app_data_dir
from visverity.app_support.crash_capture import CrashCapture
from visverity.services.settings.settings_controller import SettingsController
from visverity.ui.main_window.main_window_controller import MainWindowController

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
_logger = logging.getLogger(__name__)


def _system_theme(app: QApplication) -> str:
    color_scheme = app.styleHints().colorScheme()
    if color_scheme == Qt.ColorScheme.Dark:
        return "dark"
    if color_scheme == Qt.ColorScheme.Light:
        return "light"

    window_color = app.palette().color(QPalette.ColorRole.Window)
    return "dark" if window_color.lightnessF() < 0.5 else "light"


def setup_app() -> QCoreApplication:
    app = QApplication(sys.argv)
    app.setOrganizationName("DabblingBadgerLLC")
    app.setApplicationName("VisVerity")
    theme = _system_theme(app)
    app.setStyleSheet(qdarktheme.load_stylesheet(theme))
    app.setPalette(qdarktheme.load_palette(theme))


    #Update qdarktheme styling so that unfocused selected items still appear highlighted
    palette = app.palette()
    
   
    active_accent = palette.color(palette.ColorGroup.Active, QPalette.ColorRole.Highlight)
    r, g, b, _ = active_accent.getRgb() # type: ignore
    
 
    white_text = palette.color(palette.ColorGroup.Active, QPalette.ColorRole.HighlightedText).name()
    
    # Grab the precise text color the theme uses for standard non-selected elements
    # This automatically provides the correct matching "Gray" for the active theme mode
    matching_gray_text = palette.color(palette.ColorGroup.Active, QPalette.ColorRole.Text).name()

    # Create the multi-component separate styling maps
    custom_qss = f"""
    /* --- 1. LISTS & TREES: 100% Solid Opacity & White Highlight Text --- */
    QListView:!active, QTreeView:!active {{
        selection-background-color: rgba({r}, {g}, {b}, 1.0) !important;
        selection-color: {white_text} !important;
    }}
    QListView::item:selected:!active, QTreeView::item:selected:!active {{
        background-color: rgba({r}, {g}, {b}, 1.0) !important;
        color: {white_text} !important;
    }}

    /* --- 2. TABLES: 35% Transparent Opacity & Matching Gray Highlight Text --- */
    QTableView:!active {{
        selection-background-color: rgba({r}, {g}, {b}, 0.35) !important;
        selection-color: {matching_gray_text} !important;
    }}
    QTableView::item:selected:!active {{
        background-color: rgba({r}, {g}, {b}, 0.35) !important;
        color: {matching_gray_text} !important;
    }}
    """

    # Append styling    
    app.setStyleSheet(app.styleSheet() + custom_qss)

    return app

def main(
    extension_host: ExtensionHost | None = None, display_name: str = "VisVerity",
    *, logging_config: LoggingConfig | None = None,
) -> int:
    explicit_level = "VISVERITY_LOG_LEVEL" in os.environ or any(
        arg == "--log-level" or arg.startswith("--log-level=") for arg in sys.argv
    )
    sys.argv, level, components, console = parse_logging_arguments(sys.argv)
    QCoreApplication.setOrganizationName("DabblingBadgerLLC")
    QCoreApplication.setApplicationName("VisVerity")
    if not explicit_level and SettingsController().get_debug_logging():
        level = "DEBUG"
    runtime = configure_logging(logging_config or LoggingConfig(get_app_data_dir() / "logs", level=level, console=console))
    capture = CrashCapture(runtime)
    try:
        capture.install()
        for component, component_level in components.items():
            runtime.set_level(component_level, component=component)
        _logger.info("Application starting")
        app = setup_app()
        return _run_app(app, extension_host, display_name)
    except Exception:
        _logger.exception("Application failed")
        raise
    finally:
        _logger.info("Application stopped")
        capture.close()
        shutdown_logging()


def _run_app(app: QCoreApplication, extension_host: ExtensionHost | None, display_name: str) -> int:

    recent_projects = RecentProjectsController()

    app_state.display_name = display_name
    window = MainWindowController(app_state)
    services = AppServices(
        window,
        app_state,
        recent_projects=recent_projects,
    )
    services.sam_manager.set_model_change_loading_enabled(False)
    try:
        services.settings_controller.restore_application_settings(window, app_state)
    finally:
        services.sam_manager.set_model_change_loading_enabled(True)
    
    main_window_toolbar_module.apply_toolbar_icons(window)
    window.bind_and_wire(services)

    if extension_host is not None:
        extension_host.initialize_all(
            ExtensionContext(
                ui=QtUIExtensionAPI(window),
                state=AppStateExtensionFacade(app_state),
                services=ServicesExtensionFacade(services),
            )
        )

    window.show()
    return app.exec()
