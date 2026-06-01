from __future__ import annotations

import faulthandler
import sys
from functools import partial

from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
)

from visverity.services.app_services import AppServices
from visverity.annotation.annotation_cache_service import (
    _shutdown_annotation_cache_executor,
)
from visverity.annotation.annotation_callbacks import AnnotationCallbacks
from visverity.annotation.annotation_state_change_dispatcher import AnnotationStateChangeDispatcher
from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.annotation import category_controller as category_controller_module
from visverity.projects import project_controller as project_controller_module
from visverity.sam import SAMManager, SAM_MODEL_OPTIONS
from visverity.ui.main_window.annotation_view.annotation_view import AnnotationView
from visverity.ui.dialogs import NewProjectDialog
from visverity.ui.main_window.main_window_controller import MainWindowController
from visverity.ui.main_window.settings import settings_wiring as settings_module
from visverity.ui.main_window.toolbar.toollbar_controller import ToolbarController
from visverity.ui.main_window.toolbar import toolbar_wiring as main_window_toolbar_module
from visverity.ui.main_window import main_window_wiring as main_window_wiring_module
from visverity.projects.recent_projects_controller import RecentProjectsController
import visverity.resources.resources_rc  # noqa: F401  registers bundled Qt resources
from visverity.app_state import AppState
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
) -> tuple[AppServices, AnnotationStateChangeDispatcher]:
    
    services = AppServices(
        window,
        app_state,
        recent_projects=recent_projects,
        new_project_dialog_factory=NewProjectDialog,
    )
    dispatcher = AnnotationStateChangeDispatcher(window, app_state, services)
    services.set_on_image_selection_changed(services.update_selected_image)
    services.set_utility_functions(
        debug_trace=_debug_trace,
        refresh_category_hotkeys=partial(refresh_category_hotkeys, window),
    )
    app.setProperty("app_services", services)
    services.initialize_list_controllers(dispatcher=dispatcher)
    return services, dispatcher


def _create_annotation_callbacks(
    window: QMainWindow,
    app_state: AppState,
    services: AppServices,
) -> AnnotationCallbacks:
    return AnnotationCallbacks(
        window,
        app_state,
        annotations_list_controller=lambda _window: services.annotations_list_controller(),
        categories_list_controller=lambda _window, _app_state: services.categories_list_controller(),
        refresh_annotation_visibility=services.refresh_annotation_visibility,
        push_undo_command=lambda command: services.undo_manager.push_command(command),
    )


def _initialize_services(
    window: QMainWindow,
    app_state: AppState,
    services: AppServices,
    annotation_callbacks: AnnotationCallbacks,
) -> None:
    services.initialize(
        workflow_controller_factory=lambda: AnnotationWorkflowController(
            window,
            app_state,
            categories_list_controller=lambda _window, _app_state: services.categories_list_controller(),
            annotations_list_controller=lambda _window: services.annotations_list_controller(),
            find_selected_annotation_index=annotation_callbacks.find_selected_annotation_index,
            apply_annotations_snapshot=annotation_callbacks.apply_annotations_snapshot,
            apply_deleted_annotations=annotation_callbacks.apply_deleted_annotations,
            coerce_sam_score=SAMManager._coerce_sam_score,
            update_change_annotation_category_button_state=services.update_change_annotation_category_button_state,
            push_undo_command=lambda command: services.undo_manager.push_command(command),
            sam2_controller_getter=lambda: services.runtime.sam2_controller,
        )
    )


def _wire_main_window_actions(
    app: QApplication,
    window: QMainWindow,
    app_state: AppState,
    toolbar_controller: ToolbarController,
    services: AppServices,
    dispatcher: AnnotationStateChangeDispatcher,
    annotation_workflow_controller: AnnotationWorkflowController,
    sam_manager: SAMManager,
) -> None:
    services.clear_all_list_controllers()
    project_controller_module.wire_actions(services, app)
    main_window_toolbar_module.wire(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        annotation_sync=services.annotation_sync,
        on_sam_mode_selected=partial(sam_manager.ensure_selected_model_ready, window),
        apply_sam_model=partial(sam_manager.select_model, window),
        sam_model_options=SAM_MODEL_OPTIONS,
    )
    services.settings_controller.save_setting(
        settings_module.SettingKeys.sam_model,
        str(app_state.sam.sam_model),
    )
    main_window_wiring_module.wire_sam_commit_shortcuts(window, annotation_workflow_controller)
    main_window_wiring_module.wire_annotation_delete_shortcuts(window, annotation_workflow_controller)
    main_window_wiring_module.wire_annotation_buttons(window, dispatcher, annotation_workflow_controller, services)
    category_controller_module.wire_category_buttons(
        window,
        app_state,
        add_category=lambda _window, _app_state: services.add_category(),
        remove_selected_category=lambda _window, _app_state: services.remove_selected_category(),
        update_remove_category_button_state=lambda _window, _app_state: services.update_remove_category_button_state(),
    )
    wire_category_hotkeys(
        app,
        window,
        app_state,
        lambda _window, _app_state: services.categories_list_controller(),
    )


def _wire_annotation_view(
    window: QMainWindow,
    app_state: AppState,
    services: AppServices,
    dispatcher: AnnotationStateChangeDispatcher,
    annotation_callbacks: AnnotationCallbacks,
    annotation_workflow_controller: AnnotationWorkflowController,
    sam_manager: SAMManager,
) -> None:
    annotation_view = window.findChild(AnnotationView, "annotationView")
    if annotation_view is None:
        return

    view_controller = services.create_annotation_view_controller(annotation_view)
    annotation_view.set_view_controller(view_controller)

    can_edit_mask = partial(annotation_callbacks.allow_mask_tool_action, show_popup=True)

    def _reset_sam_preview_and_refresh() -> None:
        if sam_manager.reset_pending_preview():
            services.refresh_annotation_visibility()

    annotation_view.set_brush_size(app_state.tool.brush_size_px)
    annotation_view.set_eraser_size(app_state.tool.eraser_size_px)
    annotation_view.set_sam_input_mode(app_state.sam.sam_input_mode)
    annotation_view.set_sam_point_label(app_state.sam.sam_point_label)
    main_window_wiring_module.wire_reactive_state_bindings(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        refresh_annotation_visibility=services.refresh_annotation_visibility,
    )

    annotation_workflow_controller.configure_interaction_adapters(
        on_bbox_prompt=annotation_callbacks.on_bbox_prompt,
        on_polygon_draw_start=annotation_callbacks.on_polygon_draw_start,
        on_polygon_prompt=annotation_callbacks.on_polygon_prompt,
        on_sam_point_prompt=sam_manager.add_point_prompt,
        on_sam_box_prompt=sam_manager.add_box_prompt,
        on_sam_reset_requested=_reset_sam_preview_and_refresh,
    )

    annotation_view.set_annotation_callbacks(
        on_bbox_selected=dispatcher.on_overlay_annotation_clicked,
        on_bbox_changed=annotation_callbacks.on_bbox_geometry_changed,
        on_polygon_changed=annotation_callbacks.on_polygon_geometry_changed,
        can_edit_mask=can_edit_mask,
        on_mask_brushed=annotation_callbacks.on_mask_brushed,
        on_mask_erased=annotation_callbacks.on_mask_erased,
        on_bbox_prompt=annotation_workflow_controller.on_bbox_prompt,
        on_polygon_draw_start=annotation_workflow_controller.on_polygon_draw_start,
        on_polygon_prompt=annotation_workflow_controller.on_polygon_prompt,
        on_sam_point_prompt=annotation_workflow_controller.on_sam_point_prompt,
        on_sam_box_prompt=annotation_workflow_controller.on_sam_box_prompt,
        on_sam_commit_requested=annotation_workflow_controller.commit_sam_preview_annotation,
        on_sam_reset_requested=annotation_workflow_controller.on_sam_reset_requested,
    )


def _connect_application_shutdown(
    app: QApplication,
    window: QMainWindow,
    app_state: AppState,
    services: AppServices,
    sam_manager: SAMManager,
) -> None:
    def _save_ui_settings() -> None:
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

    shutdown_annotation_cache_executor = partial(_shutdown_annotation_cache_executor, window)
    app.aboutToQuit.connect(_save_ui_settings)
    app.aboutToQuit.connect(shutdown_annotation_cache_executor)
    app.aboutToQuit.connect(services.cancel_tracked_runners)
    app.aboutToQuit.connect(sam_manager.shutdown)


def _wire_application(
    app: QApplication,
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsController,
) -> None:
    services, dispatcher = _create_services(app, window, app_state, recent_projects)
    annotation_callbacks = _create_annotation_callbacks(window, app_state, services)
    settings_module.restore_application_settings(window, app_state)
    _initialize_services(window, app_state, services, annotation_callbacks)
    toolbar_controller = ToolbarController()

    sam_manager = services.sam_manager
    annotation_workflow_controller = services.annotation_workflow_controller

    _wire_main_window_actions(
        app,
        window,
        app_state,
        toolbar_controller,
        services,
        dispatcher,
        annotation_workflow_controller,
        sam_manager,
    )
    _wire_annotation_view(
        window,
        app_state,
        services,
        dispatcher,
        annotation_callbacks,
        annotation_workflow_controller,
        sam_manager,
    )

    settings_module.wire_display_settings_bindings(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        refresh_annotation_visibility=services.refresh_annotation_visibility,
    )
    _connect_application_shutdown(app, window, app_state, services, sam_manager)
    main_window_controller = MainWindowController(
        window,
        app_state,
    )
    main_window_controller.show_main_window()


def main() -> int:
    sys.argv = configure_from_argv(sys.argv)

    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    app.setStyle("Fusion") #enable automatic support for dark mode

    if is_debug_trace_enabled():
        faulthandler.enable(all_threads=True)
        _debug_trace("faulthandler enabled")

    app.setOrganizationName("DabblingBadgerLLC")
    app.setApplicationName("Visverity")

    app_state = AppState()
    app.setProperty("app_state", app_state)
    recent_projects = RecentProjectsController()

    window = main_window_wiring_module.create_main_window(AnnotationView)
    main_window_toolbar_module.apply_toolbar_icons(window)

    _wire_application(app, window, app_state, recent_projects)
    return app.exec()
