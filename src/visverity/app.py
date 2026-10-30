from __future__ import annotations

import faulthandler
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
from visverity.app_support.debug_trace import configure_from_argv, is_enabled as is_debug_trace_enabled
from visverity.ui.main_window.main_window_controller import MainWindowController

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
_DEBUG_TRACE_COUNTER = 0


def _debug_trace(message: str) -> None:
    if not is_debug_trace_enabled():
        return
    global _DEBUG_TRACE_COUNTER
    _DEBUG_TRACE_COUNTER += 1
    print(f"[TRACE app {_DEBUG_TRACE_COUNTER:05d}] {message}", flush=True)


def _system_theme(app: QApplication) -> str:
    color_scheme = app.styleHints().colorScheme()
    if color_scheme == Qt.ColorScheme.Dark:
        return "dark"
    if color_scheme == Qt.ColorScheme.Light:
        return "light"

    window_color = app.palette().color(QPalette.ColorRole.Window)
    return "dark" if window_color.lightnessF() < 0.5 else "light"


def setup_app() -> QCoreApplication:
    sys.argv = configure_from_argv(sys.argv)

    app = QApplication(sys.argv)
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

    if is_debug_trace_enabled():
        faulthandler.enable(all_threads=True)
        _debug_trace("faulthandler enabled")

    app.setOrganizationName("DabblingBadgerLLC")
    app.setApplicationName("VisVerity")
    return app

def main(extension_host: ExtensionHost | None = None, display_name: str = "VisVerity") -> int:
    app = setup_app()

    recent_projects = RecentProjectsController()

    app_state.display_name = display_name
    window = MainWindowController(app_state)
    services = AppServices(
        window,
        app_state,
        recent_projects=recent_projects,
    )
    services.set_utility_functions(
        debug_trace=_debug_trace,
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
