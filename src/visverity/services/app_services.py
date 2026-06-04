from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QPushButton,
)

from visverity.annotation import category_controller as category_controller_module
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
from visverity.ui.main_window.tableviews.annotation_tableview_controller import AnnotationTableViewController
from visverity.ui.main_window.tableviews.category_tableview_controller import CategoryTableViewController
from visverity.ui.main_window.tableviews.image_tableview_controller import ImageTableViewController
from visverity.ui.main_window.tableviews.modality_tableview_controller import ModalityTableViewController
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
    _on_image_selection_changed: Callable[[Path | None], None] | None = field(
        default=None, init=False, repr=False
    )
    _runtime: RuntimeDependencies = field(
        default_factory=RuntimeDependencies,
        init=False,
        repr=False,
    )
    _image_tableview_controller: ImageTableViewController | None = field(default=None, init=False, repr=False)
    _categories_tableview_controller: CategoryTableViewController | None = field(default=None, init=False, repr=False)
    _modalities_tableview_controller: ModalityTableViewController | None = field(default=None, init=False, repr=False)
    _annotations_tableview_controller: AnnotationTableViewController | None = field(default=None, init=False, repr=False)
    _settings_controller: SettingsController = field(default_factory=SettingsController, init=False, repr=False)
    _annotation_sync: AnnotationSyncService = field(init=False, repr=False)
    _runtime_jobs: RuntimeJobsService = field(init=False, repr=False)
    _view_controller: AnnotationViewController | None = field(default=None, init=False, repr=False)
    _annotation_view: Any | None = field(default=None, init=False, repr=False)
    _debug_trace_callback: Callable[[str], None] | None = field(default=None, init=False, repr=False)
    _refresh_category_hotkeys_callback: Callable[[], None] | None = field(default=None, init=False, repr=False)
    _remove_category_button: QPushButton | None = field(default=None, init=False, repr=False)
    _change_annotation_category_button: QPushButton | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._annotation_sync = AnnotationSyncService(
            window=self.window,
            app_state=self.app_state,
            debug_trace=self.debug_trace,
            update_change_annotation_category_button_state=self.update_change_annotation_category_button_state,
        )
        self._runtime_jobs = RuntimeJobsService(self._runtime.jobs)

    def _wire_annotation_sync(self) -> None:
        self._annotation_sync.wire_runtime(
            workflow_controller=self._annotation_workflow_controller,
            sam_manager=self._sam_manager,
            view_controller=self._view_controller,
            runtime_sam2_controller=self.runtime.sam2_controller,
        )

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

    def bind_ui_buttons(
        self,
        *,
        remove_category_button: QPushButton | None = None,
        change_annotation_category_button: QPushButton | None = None,
    ) -> None:
        """Bind runtime UI buttons once during wiring.

        Runtime behavior callbacks should use these references and avoid window tree lookups.
        """
        self._remove_category_button = remove_category_button
        self._change_annotation_category_button = change_annotation_category_button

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
    def view_controller(self) -> AnnotationViewController:
        controller = self._view_controller
        if controller is None:
            raise RuntimeError("Annotation view controller is not initialized")
        return controller

    def view_controller_or_none(self) -> AnnotationViewController | None:
        return self._view_controller

    @property
    def annotation_view(self) -> Any:
        view = self._annotation_view
        if view is None:
            raise RuntimeError("Annotation view is not initialized")
        return view

    def annotation_view_or_none(self) -> Any | None:
        return self._annotation_view

    def bind_annotation_view(self, annotation_view: Any) -> AnnotationViewController:
        self._annotation_view = annotation_view
        controller = AnnotationViewController(annotation_view)
        self._view_controller = controller
        self._wire_annotation_sync()
        set_presented_tool_mode = getattr(annotation_view, "set_presented_tool_mode", None)
        if callable(set_presented_tool_mode):
            controller.tool_mode_changed.connect(set_presented_tool_mode)
            set_presented_tool_mode(str(controller.tool_mode))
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

    def update_selected_image(self, image_path: Path | None) -> None:
        self._annotation_sync.update_selected_image(image_path)

    def set_categories_in_state(self, categories: list[dict[str, Any]]) -> None:
        category_controller_module.set_categories_in_state(
            self.window,
            self.app_state,
            categories,
            categories_tableview_controller=self.categories_tableview_controller,
            update_remove_category_button_state=self.update_remove_category_button_state,
        )
        self.refresh_category_hotkeys()

    def apply_categories_and_refresh(self, categories: list[dict[str, Any]]) -> None:
        self.set_categories_in_state(categories)
        self.refresh_annotation_visibility()

    def set_modalities_in_state(self, modalities: list[str]) -> None:
        normalized_modalities = [
            modality.strip()
            for modality in modalities
            if isinstance(modality, str) and modality.strip()
        ]
        existing_visibility = self.app_state.project.modality_visibility or {}
        modality_visibility = {
            modality: existing_visibility.get(modality, True)
            for modality in normalized_modalities
        }
        self.app_state.project.modality_visibility = modality_visibility
        self.modalities_tableview_controller().set_modalities(
            normalized_modalities,
            modality_visibility,
        )

    def add_category(self) -> None:
        category_controller_module.add_category(
            self.window,
            self.app_state,
            apply_categories_and_refresh=self.apply_categories_and_refresh,
            push_undo_command=self.undo_manager.push_command,
        )

    def remove_selected_category(self) -> None:
        category_controller_module.remove_selected_category(
            self.window,
            self.app_state,
            categories_tableview_controller=self.categories_tableview_controller,
            apply_categories_and_refresh=self.apply_categories_and_refresh,
            push_undo_command=self.undo_manager.push_command,
        )

    def update_remove_category_button_state(self) -> None:
        category_controller_module.update_remove_category_button_state(
            self.window,
            self.app_state,
            categories_tableview_controller=self.categories_tableview_controller,
            remove_button=self._remove_category_button,
        )

    def update_change_annotation_category_button_state(self) -> None:
        button = self._change_annotation_category_button
        if button is None:
            return
        button.setEnabled(isinstance(self.app_state.selection.selected_annotation_key, str))

    def on_category_visibility_changed(self, category_id: int, visible: bool) -> None:
        category_controller_module.on_category_visibility_changed(
            self.window,
            self.app_state,
            category_id,
            visible,
        )
        self.refresh_annotation_visibility()

    def on_category_color_changed(self, category_id: int, color_hex: str) -> None:
        category_controller_module.on_category_color_changed(
            self.window,
            self.app_state,
            category_id,
            color_hex,
        )
        self.refresh_annotation_visibility()

    def on_category_name_changed(self, category_id: int, name: str) -> None:
        category_controller_module.on_category_name_changed(
            self.window,
            self.app_state,
            category_id,
            name,
        )
        self.refresh_annotation_visibility()

    def on_modality_visibility_changed(self, modality: str, visible: bool) -> None:
        self._annotation_sync.set_modality_visibility(modality, visible)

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
        if self._on_image_selection_changed is None:
            raise RuntimeError(
                "on_image_selection_changed callback not set before initializing tableview controllers"
            )

        self._image_tableview_controller = (
            main_window_wiring_module.create_image_tableview_controller(
                self.window,
                on_selection_changed=self._on_image_selection_changed,
            )
        )
        self._categories_tableview_controller = (
            main_window_wiring_module.create_categories_tableview_controller(
                self.window,
                on_visibility_changed=self.on_category_visibility_changed,
                on_name_changed=self.on_category_name_changed,
                on_color_changed=self.on_category_color_changed,
            )
        )
        self._modalities_tableview_controller = (
            main_window_wiring_module.create_modalities_tableview_controller(
                self.window,
                on_visibility_changed=self.on_modality_visibility_changed,
            )
        )
        self._annotations_tableview_controller = (
            main_window_wiring_module.create_annotations_tableview_controller(
                self.window,
                on_visibility_changed=self._annotation_sync.set_annotation_visibility,
                on_selection_changed=self._annotation_sync.handle_annotation_selected,
            )
        )

    def image_tableview_controller(self) -> ImageTableViewController:
        controller = self._image_tableview_controller
        if controller is None:
            raise RuntimeError("Image tableview controller is not initialized")
        return controller

    def categories_tableview_controller(self) -> CategoryTableViewController:
        controller = self._categories_tableview_controller
        if controller is None:
            raise RuntimeError("Categories tableview controller is not initialized")
        return controller

    def modalities_tableview_controller(self) -> ModalityTableViewController:
        controller = self._modalities_tableview_controller
        if controller is None:
            raise RuntimeError("Modalities tableview controller is not initialized")
        return controller

    def annotations_tableview_controller(self) -> AnnotationTableViewController:
        controller = self._annotations_tableview_controller
        if controller is None:
            raise RuntimeError("Annotations tableview controller is not initialized")
        return controller

    def clear_all_tableview_controllers(self) -> None:
        if self._image_tableview_controller is not None:
            self._image_tableview_controller.clear()
        if self._categories_tableview_controller is not None:
            self._categories_tableview_controller.clear()
        if self._modalities_tableview_controller is not None:
            self._modalities_tableview_controller.clear()
        if self._annotations_tableview_controller is not None:
            self._annotations_tableview_controller.clear()

