from __future__ import annotations

import faulthandler
import sys
from functools import partial

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QPushButton,
)

from visverity.services.app_services import AppServices
from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.annotation.annotation_io_controller import AnnotationIOController
from visverity.annotation.shared.annotation_view_controller import AnnotationViewController
from visverity.extensions import (
    AppStateExtensionFacade,
    ServicesExtensionFacade,
    ExtensionContext,
    ExtensionHost,
    QtUIExtensionAPI,
)
from visverity.projects import project_controller as project_controller_module
from visverity.sam import SAMManager, SAM_MODEL_OPTIONS
from visverity.ui.main_window.annotation_view.annotation_view import AnnotationView
from visverity.ui.dialogs import NewProjectDialog
from visverity.ui.main_window.main_window_controller import MainWindowController
from visverity.ui.main_window.settings import settings_wiring as settings_module
from visverity.ui.main_window.toolbar.toolbar_controller import ToolbarController
from visverity.ui.main_window.toolbar import toolbar_wiring as main_window_toolbar_module
from visverity.ui.main_window import main_window_wiring as main_window_wiring_module
from visverity.projects.recent_projects_controller import RecentProjectsController
import visverity.resources.resources_rc  # noqa: F401  registers bundled Qt resources
from visverity.state.app_state import AppState
from visverity.app_support.debug_trace import configure_from_argv, is_enabled as is_debug_trace_enabled
from visverity.ui.main_window.category_hotkeys.category_hotkeys_wiring import (
    refresh_category_hotkeys,
    wire_category_hotkeys,
)


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
_DEBUG_TRACE_COUNTER = 0


def _debug_trace(message: str) -> None:
    if not is_debug_trace_enabled():
        return
    global _DEBUG_TRACE_COUNTER
    _DEBUG_TRACE_COUNTER += 1
    print(f"[TRACE app {_DEBUG_TRACE_COUNTER:05d}] {message}", flush=True)



def _create_services(
    app: QApplication,
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsController,
) -> AppServices:
    
    services = AppServices(
        window,
        app_state,
        recent_projects=recent_projects,
        new_project_dialog_factory=NewProjectDialog,
    )
    services.set_utility_functions(
        debug_trace=_debug_trace,
        refresh_category_hotkeys=partial(refresh_category_hotkeys, window),
    )
    app.setProperty("app_services", services)
    services.initialize_tableview_controllers()
    return services


def _initialize_services(
    window: QMainWindow,
    app_state: AppState,
    services: AppServices,
    annotation_view_controller: AnnotationViewController,
) -> None:
    annotation_io_controller = AnnotationIOController()

    services.initialize(
        workflow_controller_factory=lambda: AnnotationWorkflowController(
            window,
            app_state,
            categories_tableview_controller=services.categories_tableview_controller,
            annotations_tableview_controller=services.annotations_tableview_controller,
            update_change_annotation_category_button_state=services.category_controller.update_change_annotation_category_button_state,
            push_undo_command=lambda command: services.undo_manager.push_command(command),
            sam2_controller_getter=lambda: services.runtime.sam2_controller,
            annotation_sync_service=services.annotation_sync,
            annotation_view_controller=annotation_view_controller,
            annotation_io_controller=annotation_io_controller,
        )
    )


def _wire_main_window_actions(
    app: QApplication,
    window: QMainWindow,
    app_state: AppState,
    toolbar_controller: ToolbarController,
    services: AppServices,
    annotation_workflow_controller: AnnotationWorkflowController,
    sam_manager: SAMManager,
) -> None:
    services.category_controller.bind_buttons(
        add_button=window.findChild(QPushButton, "addCategoryButton"),
        remove_button=window.findChild(QPushButton, "removeCategoryButton"),
        change_annotation_category_button=window.findChild(QPushButton, "changeAnnotationCategoryButton"),
    )
    services.clear_all_tableview_controllers()
    project_controller_module.wire_actions(services, app)
    main_window_toolbar_module.wire(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        on_sam_mode_selected=partial(sam_manager.ensure_selected_model_ready, window),
        on_sam_prompt_submitted=sam_manager.submit_text_prompt,
        apply_sam_model=partial(sam_manager.select_model, window),
        sam_model_options=SAM_MODEL_OPTIONS,
    )
    services.settings_controller.save_setting(
        settings_module.SettingKeys.sam_model,
        str(app_state.sam.sam_model),
    )
    main_window_wiring_module.wire_sam_review_widgets_visibility(window, app_state)
    main_window_wiring_module.wire_sam_review_table(
        window,
        app_state,
        annotation_workflow_controller,
    )
    main_window_wiring_module.wire_sam_commit_shortcuts(window, annotation_workflow_controller)
    main_window_wiring_module.wire_annotation_delete_shortcuts(window, annotation_workflow_controller)
    main_window_wiring_module.wire_annotation_buttons(window, services, annotation_workflow_controller)
    services.category_controller.wire_category_buttons()
    wire_category_hotkeys(
        app,
        window,
        app_state,
        services.categories_tableview_controller,
    )


def _wire_annotation_view(
    app_state: AppState,
    services: AppServices,
    view_controller: AnnotationViewController,
    toolbar_controller: ToolbarController,
    annotation_workflow_controller: AnnotationWorkflowController,
    sam_manager: SAMManager,
) -> None:
    can_edit_mask = partial(annotation_workflow_controller.allow_mask_tool_action, show_popup=True)

    def _reset_sam_preview_and_refresh() -> None:
        if sam_manager.reset_pending_preview():
            services.refresh_annotation_visibility()

    view_controller.set_brush_size(app_state.tool.brush_size_px)
    view_controller.set_eraser_size(app_state.tool.eraser_size_px)
    view_controller.set_sam_input_mode(app_state.sam.sam_input_mode)
    view_controller.set_sam_point_label(app_state.sam.sam_point_label)

    main_window_wiring_module.wire_reactive_state_bindings(
        view_controller,
        app_state,
        refresh_annotation_visibility=services.refresh_annotation_visibility,
    )

    annotation_workflow_controller.configure_request_handlers(
        on_request_add_sam_point=sam_manager.add_point_prompt,
        on_request_add_sam_box=sam_manager.add_box_prompt,
        on_request_reset_sam_preview=_reset_sam_preview_and_refresh,
    )
    view_controller.request_add_bbox.connect(annotation_workflow_controller.on_request_add_bbox)
    view_controller.request_add_polygon.connect(annotation_workflow_controller.on_request_add_polygon)
    view_controller.request_overlay_selected.connect(services.on_overlay_annotation_clicked)
    view_controller.request_update_bbox_geometry.connect(annotation_workflow_controller.on_request_update_bbox_geometry)
    view_controller.request_update_polygon_geometry.connect(annotation_workflow_controller.on_request_update_polygon_geometry)
    view_controller.request_add_sam_point.connect(annotation_workflow_controller.on_request_add_sam_point)
    view_controller.request_add_sam_box.connect(annotation_workflow_controller.on_request_add_sam_box)
    view_controller.request_reset_sam_preview.connect(
        annotation_workflow_controller.on_request_reset_sam_preview
    )
    view_controller.set_polygon_draw_start_guard(
        annotation_workflow_controller.on_request_start_polygon_draw
    )
    view_controller.set_mask_edit_handlers(
        can_edit_mask=can_edit_mask,
        on_request_apply_mask_brush=annotation_workflow_controller.on_request_apply_mask_brush,
        on_request_apply_mask_erase=annotation_workflow_controller.on_request_apply_mask_erase,
        on_request_commit_sam=annotation_workflow_controller.commit_sam_preview_annotations,
    )


def _wire_state_orchestration(app_state: AppState, services: AppServices) -> None:
    app_state.selection.selectedImagePathChanged.connect(
        services.annotation_sync.update_selected_image
    )


def _connect_application_shutdown(
    app: QApplication,
    window: QMainWindow,
    app_state: AppState,
    services: AppServices,
    sam_manager: SAMManager,
) -> None:
    state = {"saved": False}

    def _save_ui_settings() -> None:
        if state["saved"]:
            return
        state["saved"] = True
        services.settings_controller.save_window_settings(window)
        services.settings_controller.save_setting(
            settings_module.SettingKeys.brush_size,
            int(app_state.tool.brush_size_px),
        )
        services.settings_controller.save_setting(
            settings_module.SettingKeys.eraser_size,
            int(app_state.tool.eraser_size_px),
        )
        services.settings_controller.save_setting(
            settings_module.SettingKeys.sam_prompt,
            str(app_state.sam.sam_prompt),
        )

    class _WindowClosePersistenceFilter(QObject):
        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if watched is window and event.type() == QEvent.Type.Close:
                _save_ui_settings()
            return False

    close_filter = _WindowClosePersistenceFilter()
    install_event_filter = getattr(window, "installEventFilter", None)
    if callable(install_event_filter):
        install_event_filter(close_filter)
    set_property = getattr(window, "setProperty", None)
    if callable(set_property):
        set_property("_close_persistence_filter", close_filter)
    try:
        window._close_persistence_filter = close_filter
    except Exception:
        pass

    app.aboutToQuit.connect(_save_ui_settings)
    app.aboutToQuit.connect(services.annotation_sync.shutdown_annotation_cache_executor)
    app.aboutToQuit.connect(services.cancel_tracked_runners)
    app.aboutToQuit.connect(sam_manager.shutdown)


def _wire_application(
    app: QApplication,
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsController,
    extension_host: ExtensionHost | None = None,
) -> None:
    services = _create_services(app, window, app_state, recent_projects)
    annotation_view = window.findChild(AnnotationView, "annotationView")
    if annotation_view is None:
        raise RuntimeError("Annotation view is not available")
    annotation_view_controller = services.bind_annotation_view(annotation_view)
    settings_module.restore_application_settings(window, app_state)
    _initialize_services(window, app_state, services, annotation_view_controller)
    toolbar_controller = ToolbarController(app_state.tool)

    sam_manager = services.sam_manager
    annotation_workflow_controller = services.annotation_workflow_controller
    app_state.tool.toolModeChanged.connect(annotation_workflow_controller.on_toolModeChanged)

    _wire_main_window_actions(
        app,
        window,
        app_state,
        toolbar_controller,
        services,
        annotation_workflow_controller,
        sam_manager,
    )
    _wire_annotation_view(
        app_state,
        services,
        annotation_view_controller,
        toolbar_controller,
        annotation_workflow_controller,
        sam_manager,
    )
    _wire_state_orchestration(app_state, services)
    if extension_host is not None:
        extension_host.initialize_all(
            ExtensionContext(
                ui=QtUIExtensionAPI(window),
                state=AppStateExtensionFacade(app_state),
                services=ServicesExtensionFacade(services),
            )
        )
    annotation_workflow_controller.on_toolModeChanged(app_state.tool.current_tool_mode)

    settings_module.wire_display_settings_bindings(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        settings_controller=services.settings_controller,
        ui_state=services.ui_state,
        refresh_annotation_visibility=services.refresh_annotation_visibility,
    )
    _connect_application_shutdown(app, window, app_state, services, sam_manager)
    main_window_controller = MainWindowController(
        window,
        app_state,
    )
    main_window_controller.show_main_window()


def main(extension_host: ExtensionHost | None = None) -> int:
    sys.argv = configure_from_argv(sys.argv)

    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    app.setStyle("Fusion") #enable automatic support for dark mode

    if is_debug_trace_enabled():
        faulthandler.enable(all_threads=True)
        _debug_trace("faulthandler enabled")

    app.setOrganizationName("DabblingBadgerLLC")
    app.setApplicationName("VisVerity")

    app_state = AppState()
    app.setProperty("app_state", app_state)
    recent_projects = RecentProjectsController()

    window = main_window_wiring_module.create_main_window(AnnotationView)
    main_window_toolbar_module.apply_toolbar_icons(window)

    _wire_application(app, window, app_state, recent_projects, extension_host=extension_host)
    return app.exec()
