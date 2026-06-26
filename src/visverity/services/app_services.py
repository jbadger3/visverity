from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, ClassVar

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
)

from visverity.annotation.category_controller import CategoryController
from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.annotation.shared import AnnotationViewController
from visverity.state.app_state import AppState
from visverity.projects.recent_projects_controller import RecentProjectsController
from visverity.sam import SAMManager
from visverity.ui.main_window.settings.settings_controller import SettingsController
from visverity.services.annotation_sync import AnnotationSyncService, UIRuntimeState
from visverity.services.runtime_jobs import (
    AnnotationCacheRuntime,
    JobRegistry,
    RuntimeDependencies,
    RuntimeJobsService,
    WorkerRunner,
)
from visverity.ui.main_window import main_window_wiring as main_window_wiring_module
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import AnnotationTableViewController
from visverity.ui.main_window.view_controllers.category_tableview_controller import CategoryTableViewController
from visverity.ui.main_window.view_controllers.media_listview_controller import MediaListViewController
from visverity.services.undo.undo_manager import UndoManager


def app_services_or_none(window: QMainWindow) -> AppServices | None:
    del window
    app = QApplication.instance()
    services = app.property("app_services") if app is not None else None
    if isinstance(services, AppServices):
        return services
    return None


def require_app_services(window: QMainWindow) -> AppServices:
    services = app_services_or_none(window)
    if services is None:
        raise RuntimeError("App services are not initialized")
    return services


def ui_runtime_state(window: QMainWindow) -> UIRuntimeState:
    return require_app_services(window).ui_state


def app_runtime(window: QMainWindow) -> RuntimeDependencies:
    return require_app_services(window).runtime


@dataclass(slots=True, weakref_slot=True, init=False)
class AppServices:
    """Owns long-lived app services and exposes typed accessors."""

    _instance: ClassVar[AppServices | None] = None
    _initialized: ClassVar[bool] = False

    window: QMainWindow
    app_state: AppState
    recent_projects: RecentProjectsController
    new_project_dialog_factory: Callable[[QMainWindow], Any]
    _undo_manager: UndoManager | None = field(default=None, init=False, repr=False)
    _sam_manager: SAMManager | None = field(default=None, init=False, repr=False)
    _annotation_workflow_controller: AnnotationWorkflowController | None = field(
        default=None,
        init=False,
        repr=False,
    )
    _runtime: RuntimeDependencies = field(
        default_factory=RuntimeDependencies,
        init=False,
        repr=False,
    )
    _media_listview_controller: MediaListViewController | None = field(default=None, init=False, repr=False)
    _categories_tableview_controller: CategoryTableViewController | None = field(default=None, init=False, repr=False)
    _annotations_tableview_controller: AnnotationTableViewController | None = field(default=None, init=False, repr=False)
    _settings_controller: SettingsController = field(default_factory=SettingsController, init=False, repr=False)
    _annotation_sync: AnnotationSyncService = field(init=False, repr=False)
    _runtime_jobs: RuntimeJobsService = field(init=False, repr=False)
    _view_controller: AnnotationViewController | None = field(default=None, init=False, repr=False)
    _debug_trace_callback: Callable[[str], None] | None = field(default=None, init=False, repr=False)
    _refresh_category_hotkeys_callback: Callable[[], None] | None = field(default=None, init=False, repr=False)
    _category_controller: CategoryController | None = field(default=None, init=False, repr=False)

    def __new__(cls, *args: Any, **kwargs: Any) -> AppServices:
        if cls._instance is None:
            cls._instance = object.__new__(cls)
        return cls._instance

    def __init__(
        self,
        window: QMainWindow | None = None,
        app_state: AppState | None = None,
        recent_projects: RecentProjectsController | None = None,
        new_project_dialog_factory: Callable[[QMainWindow], Any] | None = None,
    ) -> None:
        if type(self)._initialized:
            return

        if (
            window is None
            or app_state is None
            or recent_projects is None
            or new_project_dialog_factory is None
        ):
            raise RuntimeError(
                "AppServices singleton is not initialized. "
                "First construction must provide window, app_state, recent_projects, "
                "and new_project_dialog_factory."
            )

        self.window = window
        self.app_state = app_state
        self.recent_projects = recent_projects
        self.new_project_dialog_factory = new_project_dialog_factory
        self._undo_manager = None
        self._sam_manager = None
        self._annotation_workflow_controller = None
        self._runtime = RuntimeDependencies()
        self._media_listview_controller = None
        self._categories_tableview_controller = None
        self._annotations_tableview_controller = None
        self._settings_controller = SettingsController()
        self._view_controller = None
        self._debug_trace_callback = None
        self._refresh_category_hotkeys_callback = None
        self._category_controller = None

        self.__post_init__()
        type(self)._initialized = True

    def __post_init__(self) -> None:
        self._annotation_sync = AnnotationSyncService(
            window=self.window,
            app_state=self.app_state,
            debug_trace=self.debug_trace,
            update_change_annotation_category_button_state=self._update_change_annotation_category_button_state_proxy,
        )
        self._runtime_jobs = RuntimeJobsService(self._runtime.jobs)

    def _update_change_annotation_category_button_state_proxy(self) -> None:
        controller = self._category_controller
        if controller is not None:
            controller.update_change_annotation_category_button_state()

    def _wire_annotation_sync(self) -> None:
        self._annotation_sync.wire_runtime(
            workflow_controller=self._annotation_workflow_controller,
            sam_manager=self._sam_manager,
            view_controller=self._view_controller,
            runtime_sam2_controller=self.runtime.sam2_controller,
        )

    def set_utility_functions(
        self,
        *,
        debug_trace: Callable[[str], None],
        refresh_category_hotkeys: Callable[[], None] | None = None,
    ) -> None:
        """Register utility callbacks for diagnostics and UI wiring."""
        self._debug_trace_callback = debug_trace
        self._refresh_category_hotkeys_callback = refresh_category_hotkeys

    def debug_trace(self, message: str) -> None:
        callback = self._debug_trace_callback
        if callback is not None:
            callback(message)

    def refresh_category_hotkeys(self) -> None:
        callback = self._refresh_category_hotkeys_callback
        if callback is not None:
            callback()

    def initialize(
        self,
        *,
        workflow_controller_factory: Callable[[], AnnotationWorkflowController],
        undo_limit: int = 100,
    ) -> None:
        """Create core services and register them on the main window."""
        if self._undo_manager is not None or self._sam_manager is not None:
            raise RuntimeError("AppServices is already initialized")

        undo_manager = UndoManager(main_window=self.window, undo_limit=undo_limit)
        sam_manager = SAMManager(
            self.app_state,
            parent=self.window,
            set_runtime_sam_state=self._set_runtime_sam_state,
        )
        annotation_workflow_controller = workflow_controller_factory()
        if not isinstance(annotation_workflow_controller, AnnotationWorkflowController):
            raise RuntimeError(
                "workflow_controller_factory must return AnnotationWorkflowController"
            )

        self._undo_manager = undo_manager
        self._sam_manager = sam_manager
        self._annotation_workflow_controller = annotation_workflow_controller
        self._wire_annotation_sync()

    @property
    def undo_manager(self) -> UndoManager:
        if self._undo_manager is None:
            raise RuntimeError("Undo manager is not initialized")
        return self._undo_manager

    @property
    def sam_manager(self) -> SAMManager:
        if self._sam_manager is None:
            raise RuntimeError("SAM manager is not initialized")
        return self._sam_manager

    @property
    def annotation_workflow_controller(self) -> AnnotationWorkflowController:
        if self._annotation_workflow_controller is None:
            raise RuntimeError("Annotation workflow controller is not initialized")
        return self._annotation_workflow_controller

    @property
    def ui_state(self) -> UIRuntimeState:
        return self._annotation_sync.state

    @property
    def annotation_sync(self) -> AnnotationSyncService:
        return self._annotation_sync

    @property
    def annotation_visibility(self) -> AppServices:
        """Compatibility alias for call sites that still reference annotation_visibility."""
        return self

    @property
    def view_controller(self) -> AnnotationViewController:
        controller = self._view_controller
        if controller is None:
            raise RuntimeError("Annotation view controller is not initialized")
        return controller

    def view_controller_or_none(self) -> AnnotationViewController | None:
        return self._view_controller

    def bind_annotation_view(self, annotation_view: Any) -> AnnotationViewController:
        controller = AnnotationViewController(annotation_view)
        self._view_controller = controller
        self._wire_annotation_sync()
        return controller

    def create_annotation_view_controller(self, annotation_view: Any) -> AnnotationViewController:
        return self.bind_annotation_view(annotation_view)

    @property
    def runtime(self) -> RuntimeDependencies:
        return self._runtime

    @property
    def settings_controller(self) -> SettingsController:
        return self._settings_controller

    @property
    def annotation_cache_runtime(self) -> AnnotationCacheRuntime:
        return self._runtime.cache

    @property
    def job_registry(self) -> JobRegistry:
        return self._runtime.jobs

    def _set_runtime_sam_state(
        self,
        _window: QMainWindow,
        controller: Any | None,
        loading: bool,
    ) -> None:
        self.runtime.sam2_controller = controller
        self.runtime.sam2_controller_loading = bool(loading)
        self._wire_annotation_sync()

    def cancel_tracked_runners(self) -> None:
        self._runtime_jobs.cancel_tracked_runners()

    def refresh_annotation_visibility(
        self,
        window: QMainWindow | None = None,
        app_state: AppState | None = None,
    ) -> None:
        del window, app_state
        self._annotation_sync.refresh_annotation_visibility()

    def render_selected_image(self, image_path: Path | None) -> None:
        controller = self._annotation_workflow_controller
        if controller is None:
            raise RuntimeError("Annotation workflow controller is not initialized")
        controller.render_selected_image(image_path)

    def show_all_annotations(self) -> None:
        self._annotation_sync.set_all_annotations_visibility(True)

    def hide_all_annotations(self) -> None:
        self._annotation_sync.set_all_annotations_visibility(False)

    def on_overlay_annotation_clicked(
        self,
        annotation_key: str | None,
        modifiers: Qt.KeyboardModifier,
    ) -> None:
        self.debug_trace(
            f"_on_overlay_annotation_clicked key={annotation_key!s} modifiers={modifiers!s}"
        )
        controller = self.annotations_tableview_controller()
        controller.apply_click_selection(annotation_key, modifiers)
        self.debug_trace("_on_overlay_annotation_clicked apply_click_selection done")

    def initialize_tableview_controllers(self) -> None:
        self._media_listview_controller = (
            main_window_wiring_module.create_media_listview_controller(
                self.window,
            )
        )
        self._categories_tableview_controller = (
            main_window_wiring_module.create_categories_tableview_controller(
                self.window,
            )
        )
        self._annotations_tableview_controller = (
            main_window_wiring_module.create_annotations_tableview_controller(
                self.window
            )
        )
        self._annotations_tableview_controller.annotation_table_model.annotationVisibilityChanged.connect(
            self._annotation_sync.set_annotation_visibility
        )
        self._annotations_tableview_controller.selectedAnnotationChanged.connect(self._annotation_sync.handle_annotation_selected)

    def media_listview_controller(self) -> MediaListViewController:
        controller = self._media_listview_controller
        if controller is None:
            raise RuntimeError("Media listview controller is not initialized")
        return controller

    def categories_tableview_controller(self) -> CategoryTableViewController:
        controller = self._categories_tableview_controller
        if controller is None:
            raise RuntimeError("Categories tableview controller is not initialized")
        return controller

    @property
    def category_controller(self) -> CategoryController:
        controller = self._category_controller
        if controller is None:
            controller = CategoryController(
                self.window,
                self.app_state,
                categories_tableview_controller=self.categories_tableview_controller(),
                refresh_annotation_visibility=self.refresh_annotation_visibility,
                refresh_category_hotkeys=self.refresh_category_hotkeys,
                push_undo_command=lambda command: self.undo_manager.push_command(command),
            )
            self._category_controller = controller
        return controller

    @property
    def categories(self) -> CategoryController:
        """Compatibility alias for call sites that still reference categories."""
        return self.category_controller

    def annotations_tableview_controller(self) -> AnnotationTableViewController:
        controller = self._annotations_tableview_controller
        if controller is None:
            raise RuntimeError("Annotations tableview controller is not initialized")
        return controller

    def clear_all_tableview_controllers(self) -> None:
        if self._media_listview_controller is not None:
            self._media_listview_controller.clear()
        if self._categories_tableview_controller is not None:
            self._categories_tableview_controller.clear()
        if self._annotations_tableview_controller is not None:
            self._annotations_tableview_controller.clear()

