from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QPushButton,
)

from visverity.annotation import annotation_controller as annotation_controller_module
from visverity.annotation import category_controller as category_controller_module
from visverity.annotation.annotation_state_change_dispatcher import AnnotationStateChangeDispatcher
from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.app_state import AppState
from visverity.projects.recent_projects_controller import RecentProjectsController
from visverity.sam import SAMManager
from visverity.services.annotation_sync import AnnotationSyncService, UIRuntimeState
from visverity.services.runtime_jobs import (
    AnnotationCacheRuntime,
    JobRegistry,
    RuntimeDependencies,
    RuntimeJobsService,
    WorkerRunner,
)
from visverity.services.ui_controller_registry import UIControllerRegistry, UIHandles
from visverity.ui.list_controllers import (
    AnnotationListController,
    CategoryListController,
    ImageListController,
    ModalityListController,
)
from visverity.undo_manager import UndoManager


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


@dataclass(slots=True, weakref_slot=True)
class AppServices:
    """Owns long-lived app services and exposes typed accessors."""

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
    _annotationStateChangeDispatcher: AnnotationStateChangeDispatcher | None = field(
        default=None, init=False, repr=False
    )
    _on_image_selection_changed: Callable[[Path | None], None] | None = field(
        default=None, init=False, repr=False
    )
    _runtime: RuntimeDependencies = field(
        default_factory=RuntimeDependencies,
        init=False,
        repr=False,
    )
    _ui_controller_registry: UIControllerRegistry = field(init=False, repr=False)
    _annotation_sync: AnnotationSyncService = field(init=False, repr=False)
    _runtime_jobs: RuntimeJobsService = field(init=False, repr=False)
    _debug_trace_callback: Callable[[str], None] | None = field(default=None, init=False, repr=False)
    _refresh_category_hotkeys_callback: Callable[[], None] | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._ui_controller_registry = UIControllerRegistry(self.window)
        self._annotation_sync = AnnotationSyncService(
            window=self.window,
            app_state=self.app_state,
            annotations_list_controller_getter=self.annotations_list_controller,
            runtime_sam2_controller_getter=lambda: self.runtime.sam2_controller,
            sam_manager_getter=lambda: self.sam_manager,
            debug_trace=self.debug_trace,
        )
        self._runtime_jobs = RuntimeJobsService(self._runtime.jobs)

    def set_dispatcher(self, dispatcher: AnnotationStateChangeDispatcher) -> None:
        """Register the dispatcher for list controller wiring."""
        if self._annotationStateChangeDispatcher is not None:
            raise RuntimeError("Dispatcher is already set")
        self._annotationStateChangeDispatcher = dispatcher

    @property
    def dispatcher(self) -> AnnotationStateChangeDispatcher:
        if self._annotationStateChangeDispatcher is None:
            raise RuntimeError("Dispatcher is not initialized")
        return self._annotationStateChangeDispatcher

    def set_on_image_selection_changed(
        self, callback: Callable[[Path | None], None]
    ) -> None:
        """Register the image selection callback."""
        self._on_image_selection_changed = callback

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

    def on_tool_mode_changed(self, mode_name: str) -> None:
        self._annotation_sync.on_tool_mode_changed(mode_name)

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
    def runtime(self) -> RuntimeDependencies:
        return self._runtime

    @property
    def ui_handles(self) -> UIHandles:
        return self._ui_controller_registry.handles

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
        annotation_controller_module._render_selected_image(self.window, image_path)

    def update_selected_image(self, image_path: Path | None) -> None:
        self._annotation_sync.update_selected_image(image_path)

    def set_categories_in_state(self, categories: list[dict[str, Any]]) -> None:
        category_controller_module._set_categories_in_state(
            self.window,
            self.app_state,
            categories,
            categories_list_controller=lambda _window, _app_state: self.categories_list_controller(),
            update_remove_category_button_state=lambda _window, _app_state: self.update_remove_category_button_state(),
        )
        self.refresh_category_hotkeys()

    def apply_categories_and_refresh(self, categories: list[dict[str, Any]]) -> None:
        self.set_categories_in_state(categories)
        self.refresh_annotation_visibility()

    def set_modalities_in_state(self, modalities: list[str]) -> None:
        annotation_controller_module._set_modalities_in_state(
            self.window,
            self.app_state,
            modalities,
            modalities_list_controller=lambda _window, _app_state: self.modalities_list_controller(),
        )

    def add_category(self) -> None:
        category_controller_module._add_category(
            self.window,
            self.app_state,
            apply_categories_and_refresh=lambda _window, _app_state, categories: self.apply_categories_and_refresh(categories),
            push_undo_command=self.undo_manager.push_command,
        )

    def remove_selected_category(self) -> None:
        category_controller_module._remove_selected_category(
            self.window,
            self.app_state,
            categories_list_controller=lambda _window, _app_state: self.categories_list_controller(),
            apply_categories_and_refresh=lambda _window, _app_state, categories: self.apply_categories_and_refresh(categories),
            push_undo_command=self.undo_manager.push_command,
        )

    def update_remove_category_button_state(self) -> None:
        category_controller_module._update_remove_category_button_state(
            self.window,
            self.app_state,
            categories_list_controller=lambda _window, _app_state: self.categories_list_controller(),
        )

    def update_change_annotation_category_button_state(self) -> None:
        button = self.window.findChild(QPushButton, "changeAnnotationCategoryButton")
        if button is None:
            return
        button.setEnabled(isinstance(self.app_state.selection.selected_annotation_key, str))

    def initialize_list_controllers(self) -> None:
        self._ui_controller_registry.initialize_list_controllers(
            app_state=self.app_state,
            on_image_selection_changed=self._on_image_selection_changed,
            dispatcher=self._annotationStateChangeDispatcher,
        )

    def image_list_controller(self) -> ImageListController:
        return self._ui_controller_registry.image_list_controller()

    def categories_list_controller(self) -> CategoryListController:
        return self._ui_controller_registry.categories_list_controller()

    def modalities_list_controller(self) -> ModalityListController:
        return self._ui_controller_registry.modalities_list_controller()

    def annotations_list_controller(self) -> AnnotationListController:
        return self._ui_controller_registry.annotations_list_controller()

    def clear_all_list_controllers(self) -> None:
        self._ui_controller_registry.clear_all_list_controllers()

