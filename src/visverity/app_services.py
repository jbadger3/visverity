from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, QTimer
from PySide6.QtGui import QActionGroup, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QLineEdit,
    QMainWindow,
    QMenu,
    QProgressDialog,
    QPushButton,
    QRadioButton,
    QSlider,
    QToolButton,
)

from visverity.app_context import AppContext
from visverity.annotation import annotation_controller as annotation_controller_module
from visverity.annotation import category_controller as category_controller_module
from visverity.annotation.state_change_dispatcher import StateChangeDispatcher
from visverity.annotation.workflow_controller import AnnotationWorkflowController
from visverity.app_state import AppState
from visverity.projects.recent_projects_controller import RecentProjectsController
from visverity.sam import SAMManager
from visverity.ui import ui_initialization as ui_initialization_module
from visverity.ui.annotation_view import AnnotationView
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


@dataclass(slots=True)
class UIHandles:
    """Typed references for UI-owned controllers, widgets, and shortcuts."""

    image_list_controller: ImageListController | None = None
    categories_list_controller: CategoryListController | None = None
    modalities_list_controller: ModalityListController | None = None
    annotations_list_controller: AnnotationListController | None = None

    tool_mode_action_group: QActionGroup | None = None

    eraser_size_menu: QMenu | None = None
    eraser_size_slider: QSlider | None = None
    brush_size_menu: QMenu | None = None
    brush_size_slider: QSlider | None = None

    sam_model_combo: QComboBox | None = None
    sam_prompt_edit: QLineEdit | None = None
    sam_mode_group: Any | None = None
    sam_point_label_group: Any | None = None
    sam_point_button: QToolButton | None = None
    sam_box_button: QToolButton | None = None
    sam_point_label_widget: Any | None = None
    sam_point_pos_radio: QRadioButton | None = None
    sam_point_neg_radio: QRadioButton | None = None

    sam_commit_shortcut_space: QShortcut | None = None
    annotation_delete_shortcut_delete: QShortcut | None = None
    annotation_delete_shortcut_backspace: QShortcut | None = None

    category_numpad_hotkey_filter: QObject | None = None


@dataclass(slots=True)
class AnnotationCacheRuntime:
    """Runtime state for annotation cache work that should not live on QMainWindow."""

    bridge: QObject | None = None
    executor: ThreadPoolExecutor | None = None
    request_id: int = 0
    bridge_connected: bool = False
    future: Future[Any] | None = None


@dataclass(slots=True)
class WorkerRunner:
    """Tracks a background worker tuple with explicit names."""

    thread: QThread
    worker: QObject
    progress_dialog: QProgressDialog


@dataclass(slots=True)
class JobRegistry:
    """Tracks async import/export workers independently of the main window."""

    active_import_runners: list[WorkerRunner] = field(default_factory=list)
    active_export_runners: list[WorkerRunner] = field(default_factory=list)


@dataclass(slots=True)
class RuntimeDependencies:
    """Aggregates runtime handles that were previously stored on QMainWindow."""

    sam2_controller: Any | None = None
    sam2_controller_loading: bool = False
    ui: UIHandles = field(default_factory=UIHandles)
    cache: AnnotationCacheRuntime = field(default_factory=AnnotationCacheRuntime)
    jobs: JobRegistry = field(default_factory=JobRegistry)


@dataclass(slots=True)
class UIRuntimeState:
    """Ephemeral UI coordination state that should not live on QMainWindow."""

    image_update_generation: int = 0
    refresh_annotation_visibility_in_progress: bool = False
    refresh_annotation_visibility_pending: bool = False
    last_tool_mode: str = "pan_zoom"
    overlay_refresh_timer: Any | None = None


@dataclass(slots=True, weakref_slot=True)
class AppServices:
    """Owns long-lived app services and exposes typed accessors."""

    window: QMainWindow
    app_state: AppState
    _undo_manager: UndoManager | None = field(default=None, init=False, repr=False)
    _sam_manager: SAMManager | None = field(default=None, init=False, repr=False)
    _annotation_workflow_controller: AnnotationWorkflowController | None = field(
        default=None,
        init=False,
        repr=False,
    )
    _dispatcher: StateChangeDispatcher | None = field(
        default=None, init=False, repr=False
    )
    _on_image_selection_changed: Callable[[Path | None], None] | None = field(
        default=None, init=False, repr=False
    )
    _ui_state: UIRuntimeState = field(
        default_factory=UIRuntimeState,
        init=False,
        repr=False,
    )
    _runtime: RuntimeDependencies = field(
        default_factory=RuntimeDependencies,
        init=False,
        repr=False,
    )
    _debug_trace_callback: Callable[[str], None] | None = field(default=None, init=False, repr=False)
    _refresh_category_hotkeys_callback: Callable[[], None] | None = field(default=None, init=False, repr=False)

    def set_dispatcher(self, dispatcher: StateChangeDispatcher) -> None:
        """Register the dispatcher for list controller wiring."""
        if self._dispatcher is not None:
            raise RuntimeError("Dispatcher is already set")
        self._dispatcher = dispatcher

    @property
    def dispatcher(self) -> StateChangeDispatcher:
        if self._dispatcher is None:
            raise RuntimeError("Dispatcher is not initialized")
        return self._dispatcher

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
        """Handle tool mode transitions that affect brush sessions and SAM preview."""
        ui_state = self.ui_state
        previous_mode = ui_state.last_tool_mode
        ui_state.last_tool_mode = mode_name

        image_view = self.window.findChild(AnnotationView, "imageView")
        if image_view is not None:
            if previous_mode == "brush" and mode_name not in {"brush", "pan_zoom"}:
                image_view.flush_brush_session()
            elif mode_name == "brush":
                image_view.prepare_brush_session(self.app_state.selection.selected_annotation_key)

        if mode_name in {"sam", "pan_zoom"}:
            return

        if self.sam_manager.reset_pending_preview():
            self.refresh_annotation_visibility()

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
        sam_manager = SAMManager(self.app_state, parent=self.window)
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
        return self._ui_state

    @property
    def runtime(self) -> RuntimeDependencies:
        return self._runtime

    @property
    def ui_handles(self) -> UIHandles:
        return self._runtime.ui

    @property
    def annotation_cache_runtime(self) -> AnnotationCacheRuntime:
        return self._runtime.cache

    @property
    def job_registry(self) -> JobRegistry:
        return self._runtime.jobs

    def cancel_tracked_runners(self) -> None:
        """Request cancellation for tracked import/export workers on shutdown."""
        for runner in list(self.job_registry.active_import_runners):
            request_cancel = getattr(runner.worker, "request_cancel", None)
            if callable(request_cancel):
                request_cancel()
            runner.progress_dialog.close()

        for runner in list(self.job_registry.active_export_runners):
            request_cancel = getattr(runner.worker, "request_cancel", None)
            if callable(request_cancel):
                request_cancel()
            runner.progress_dialog.close()

    def refresh_annotation_visibility(
        self,
        window: QMainWindow | None = None,
        app_state: AppState | None = None,
    ) -> None:
        del window, app_state
        ui_state = self.ui_state
        if ui_state.refresh_annotation_visibility_in_progress:
            self.debug_trace("_refresh_annotation_visibility reentrant -> mark pending")
            ui_state.refresh_annotation_visibility_pending = True
            return

        ui_state.refresh_annotation_visibility_pending = False
        ui_state.refresh_annotation_visibility_in_progress = True
        self.debug_trace(
            "_refresh_annotation_visibility start "
            f"selected_image={self.app_state.selection.selected_image_path!s} "
            f"selected_annotation={self.app_state.selection.selected_annotation_key!s}"
        )
        try:
            annotation_controller_module._refresh_annotation_visibility(
                self.window,
                self.app_state,
                annotations_list_controller=self.annotations_list_controller_for_window,
            )
        finally:
            ui_state.refresh_annotation_visibility_in_progress = False
            self.debug_trace("_refresh_annotation_visibility end")

        if ui_state.refresh_annotation_visibility_pending:
            self.debug_trace("_refresh_annotation_visibility scheduling pending refresh")
            ui_state.refresh_annotation_visibility_pending = False
            QTimer.singleShot(0, self.refresh_annotation_visibility)

    def render_selected_image(self, image_path: Path | None) -> None:
        annotation_controller_module._render_selected_image(self.window, image_path)

    def update_selected_image(self, image_path: Path | None) -> None:
        self.debug_trace(
            f"_update_selected_image requested image_path={image_path!s} "
            f"prev_selected={self.app_state.selection.selected_image_path!s}"
        )
        ui_state = self.ui_state
        generation = ui_state.image_update_generation + 1
        ui_state.image_update_generation = generation
        self.debug_trace(f"_update_selected_image queued generation={generation}")

        def _apply_selected_image_update(expected_generation: int = generation, selected_path: Path | None = image_path) -> None:
            current_generation = ui_state.image_update_generation
            if current_generation != expected_generation:
                self.debug_trace(
                    f"_apply_selected_image_update skipped stale expected={expected_generation} current={current_generation}"
                )
                return

            self.debug_trace(
                f"_apply_selected_image_update start generation={expected_generation} selected_path={selected_path!s}"
            )
            image_view = self.window.findChild(AnnotationView, "imageView")
            if image_view is not None:
                self.debug_trace("_apply_selected_image_update flushing brush session")
                image_view.flush_brush_session()

            self.debug_trace("_apply_selected_image_update calling annotation_controller._update_selected_image")
            annotation_controller_module._update_selected_image(
                self.window,
                self.app_state,
                selected_path,
                refresh_annotation_visibility=self.refresh_annotation_visibility,
            )
            self.debug_trace("_apply_selected_image_update finished annotation_controller._update_selected_image")

            controller = self.runtime.sam2_controller
            clear_prompts = getattr(controller, "clear_prompts", None)
            if callable(clear_prompts):
                self.debug_trace("_apply_selected_image_update clearing SAM prompts")
                clear_prompts()

            self.debug_trace("_apply_selected_image_update done")

        QTimer.singleShot(0, _apply_selected_image_update)

    def set_categories_in_state(self, categories: list[dict[str, Any]]) -> None:
        category_controller_module._set_categories_in_state(
            self.window,
            self.app_state,
            categories,
            categories_list_controller=self.categories_list_controller_for_window,
            update_remove_category_button_state=self.update_remove_category_button_state_for_window,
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
            modalities_list_controller=self.modalities_list_controller_for_window,
        )

    def add_category(self) -> None:
        category_controller_module._add_category(
            self.window,
            self.app_state,
            apply_categories_and_refresh=self.apply_categories_and_refresh_for_window,
        )

    def add_category_for_window(
        self,
        _target_window: QMainWindow,
        _target_app_state: AppState,
    ) -> None:
        self.add_category()

    def remove_selected_category(self) -> None:
        category_controller_module._remove_selected_category(
            self.window,
            self.app_state,
            categories_list_controller=self.categories_list_controller_for_window,
            apply_categories_and_refresh=self.apply_categories_and_refresh_for_window,
        )

    def remove_selected_category_for_window(
        self,
        _target_window: QMainWindow,
        _target_app_state: AppState,
    ) -> None:
        self.remove_selected_category()

    def update_remove_category_button_state(self) -> None:
        category_controller_module._update_remove_category_button_state(
            self.window,
            self.app_state,
            categories_list_controller=self.categories_list_controller_for_window,
        )

    def annotations_list_controller_for_window(
        self, _target_window: QMainWindow
    ) -> AnnotationListController:
        return self.annotations_list_controller()

    def categories_list_controller_for_window(
        self,
        _target_window: QMainWindow,
        _target_app_state: AppState,
    ) -> CategoryListController:
        return self.categories_list_controller()

    def modalities_list_controller_for_window(
        self,
        _target_window: QMainWindow,
        _target_app_state: AppState,
    ) -> ModalityListController:
        return self.modalities_list_controller()

    def apply_categories_and_refresh_for_window(
        self,
        _target_window: QMainWindow,
        _target_app_state: AppState,
        categories: list[dict[str, Any]],
    ) -> None:
        self.apply_categories_and_refresh(categories)

    def update_remove_category_button_state_for_window(
        self,
        _target_window: QMainWindow,
        _target_app_state: AppState,
    ) -> None:
        self.update_remove_category_button_state()

    def update_change_annotation_category_button_state(self) -> None:
        button = self.window.findChild(QPushButton, "changeAnnotationCategoryButton")
        if button is None:
            return
        button.setEnabled(isinstance(self.app_state.selection.selected_annotation_key, str))

    def build_app_context(
        self,
        *,
        recent_projects: RecentProjectsController,
        new_project_dialog_factory: Callable[[QMainWindow], Any],
        on_bbox_geometry_changed: Callable[
            [str, tuple[float, float, float, float], tuple[float, float, float, float]],
            None,
        ],
        can_edit_mask: Callable[[], bool],
        on_mask_brushed: Callable[[str | None, Any, Any], str | None],
        on_mask_erased: Callable[[str, Any, Any], None],
        save_window_settings: Callable[[], None],
        shutdown_annotation_cache_executor: Callable[[], None],
        apply_default_splitter_sizes: Callable[[], None],
    ) -> AppContext:
        return AppContext(
            window=self.window,
            app_state=self.app_state,
            recent_projects=recent_projects,
            new_project_dialog_factory=new_project_dialog_factory,
            render_selected_image=self.render_selected_image,
            update_selected_image=self.update_selected_image,
            refresh_annotation_visibility=self.refresh_annotation_visibility,
            refresh_category_hotkeys=self.refresh_category_hotkeys,
            image_list_controller=self.image_list_controller,
            categories_list_controller=self.categories_list_controller,
            modalities_list_controller=self.modalities_list_controller,
            annotations_list_controller=self.annotations_list_controller,
            set_categories_in_state=self.set_categories_in_state,
            set_modalities_in_state=self.set_modalities_in_state,
            on_annotation_selected=self.dispatcher.on_annotation_selected,
            on_bbox_geometry_changed=on_bbox_geometry_changed,
            can_edit_mask=can_edit_mask,
            on_mask_brushed=on_mask_brushed,
            on_mask_erased=on_mask_erased,
            save_window_settings=save_window_settings,
            shutdown_annotation_cache_executor=shutdown_annotation_cache_executor,
            apply_default_splitter_sizes=apply_default_splitter_sizes,
        )

    def initialize_list_controllers(self) -> None:
        """Eagerly initialize list controllers during app composition."""
        if self._on_image_selection_changed is None:
            raise RuntimeError(
                "on_image_selection_changed callback not set before initializing list controllers"
            )
        if self._dispatcher is None:
            raise RuntimeError(
                "Dispatcher not set before initializing list controllers"
            )

        image_list_controller = ui_initialization_module.create_image_list_controller(
            self.window,
            on_selection_changed=self._on_image_selection_changed,
        )
        categories_list_controller = ui_initialization_module.create_categories_list_controller(
            self.window,
            on_visibility_changed=self._dispatcher.on_category_visibility_changed,
            on_name_changed=self._dispatcher.on_category_name_changed,
            on_color_changed=self._dispatcher.on_category_color_changed,
        )
        modalities_list_controller = ui_initialization_module.create_modalities_list_controller(
            self.window,
            on_visibility_changed=self._dispatcher.on_modality_visibility_changed,
        )
        annotations_list_controller = ui_initialization_module.create_annotations_list_controller(
            self.window,
            on_visibility_changed=self._dispatcher.on_annotation_visibility_changed,
            on_selection_changed=self._dispatcher.on_annotation_selected,
        )

        ui_handles = self.ui_handles
        ui_handles.image_list_controller = image_list_controller
        ui_handles.categories_list_controller = categories_list_controller
        ui_handles.modalities_list_controller = modalities_list_controller
        ui_handles.annotations_list_controller = annotations_list_controller

    def image_list_controller(self) -> ImageListController:
        """Get the image list controller initialized during composition."""
        controller = self.ui_handles.image_list_controller
        if controller is None:
            raise RuntimeError("Image list controller is not initialized")
        return controller

    def categories_list_controller(self) -> CategoryListController:
        """Get the categories list controller initialized during composition."""
        controller = self.ui_handles.categories_list_controller
        if controller is None:
            raise RuntimeError("Categories list controller is not initialized")
        return controller

    def modalities_list_controller(self) -> ModalityListController:
        """Get the modalities list controller initialized during composition."""
        controller = self.ui_handles.modalities_list_controller
        if controller is None:
            raise RuntimeError("Modalities list controller is not initialized")
        return controller

    def annotations_list_controller(self) -> AnnotationListController:
        """Get the annotations list controller initialized during composition."""
        controller = self.ui_handles.annotations_list_controller
        if controller is None:
            raise RuntimeError("Annotations list controller is not initialized")
        return controller

    def clear_all_list_controllers(self) -> None:
        """Clear all cached list controllers (e.g., when switching projects)."""
        ui_handles = self.ui_handles
        if ui_handles.image_list_controller is not None:
            ui_handles.image_list_controller.clear()
        if ui_handles.categories_list_controller is not None:
            ui_handles.categories_list_controller.clear()
        if ui_handles.modalities_list_controller is not None:
            ui_handles.modalities_list_controller.clear()
        if ui_handles.annotations_list_controller is not None:
            ui_handles.annotations_list_controller.clear()

