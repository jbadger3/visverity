from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, ClassVar

from PySide6.QtWidgets import QMainWindow

from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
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
from visverity.services.undo.undo_manager import UndoManager


if TYPE_CHECKING:
    from visverity.projects.project_controller import ProjectController
    from visverity.sam.sam_controller import SamController


class AppServices:
    """Owns long-lived app services and exposes typed accessors."""

    _instance: ClassVar[AppServices | None] = None
    _initialized: ClassVar[bool] = False

    window: QMainWindow
    app_state: AppState
    recent_projects: RecentProjectsController
    _undo_manager: UndoManager | None = None
    _sam_manager: SAMManager | None = None
    _annotation_workflow_controller: AnnotationWorkflowController | None = None
    _runtime: RuntimeDependencies = RuntimeDependencies()
    _settings_controller: SettingsController = SettingsController()
    _annotation_sync: AnnotationSyncService = None
    _runtime_jobs: RuntimeJobsService = None
    _debug_trace_callback: Callable[[str], None] | None = None
    _project_controller: ProjectController | None = None

    def __new__(cls, *args: Any, **kwargs: Any) -> AppServices:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(
        self,
        window: QMainWindow | None = None,
        app_state: AppState | None = None,
        recent_projects: RecentProjectsController | None = None,
        *,
        undo_manager: UndoManager | None = None,
        sam_manager: SAMManager | None = None,
    ) -> None:
        if type(self)._initialized:
            return

        if (
            window is None
            or app_state is None
            or recent_projects is None
        ):
            raise RuntimeError(
                "AppServices singleton is not initialized. "
                "First construction must provide window, app_state, and recent_projects."
            )

        self.window = window
        self.app_state = app_state
        self.recent_projects = recent_projects
        self._undo_manager = None
        self._sam_manager = None
        self._annotation_workflow_controller = None
        self._runtime = RuntimeDependencies()
        self._settings_controller = SettingsController()
        self._debug_trace_callback = None
        self._project_controller = None


        self._annotation_sync = AnnotationSyncService(
            window=self.window,
            app_state=self.app_state,
            debug_trace=self.debug_trace,
        )
        self._undo_manager = undo_manager or UndoManager(
            main_window=self.window,
        )
        self._sam_manager = sam_manager or SAMManager(
            self.app_state,
            parent=self.window,
            set_runtime_sam_state=self._set_runtime_sam_state,
        )
        self._runtime_jobs = RuntimeJobsService(self._runtime.jobs)
        from visverity.projects.project_controller import ProjectController

        self._project_controller = ProjectController(self)
        type(self)._initialized = True

    def _wire_annotation_sync(self) -> None:
        render_callback: Callable[[], None] | None = None
        if self._annotation_workflow_controller is not None:
            render_callback = self._annotation_workflow_controller.render_annotation_visibility
        self._annotation_sync.wire_runtime(
            render_annotation_visibility=render_callback,
        )

    def set_utility_functions(
        self,
        *,
        debug_trace: Callable[[str], None],
    ) -> None:
        """Register utility callbacks for diagnostics and UI wiring."""
        self._debug_trace_callback = debug_trace

    def debug_trace(self, message: str) -> None:
        callback = self._debug_trace_callback
        if callback is not None:
            callback(message)

    def initialize(
        self,
        *,
        workflow_controller_factory: Callable[[], AnnotationWorkflowController],
    ) -> None:
        """Create and wire the annotation workflow controller."""
        if self._annotation_workflow_controller is not None:
            raise RuntimeError("AppServices is already initialized")
        annotation_workflow_controller = workflow_controller_factory()
        if not isinstance(annotation_workflow_controller, AnnotationWorkflowController):
            raise RuntimeError(
                "workflow_controller_factory must return AnnotationWorkflowController"
            )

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
        controller: SamController | None,
        loading: bool,
    ) -> None:
        self.runtime.sam_controller = controller
        self.runtime.sam_controller_loading = bool(loading)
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

    @property
    def project_controller(self) -> ProjectController:
        controller = self._project_controller
        if controller is None:
            raise RuntimeError("Project controller is not initialized")
        return controller

