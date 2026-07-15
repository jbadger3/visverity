from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, ClassVar

from PySide6.QtWidgets import QMainWindow

from visverity.annotation.annotation_io_controller import AnnotationIOController
from visverity.dataset import (
    EmptyWorkspaceDataProvider,
    EmptyWorkspaceDataWriter,
    WorkspaceDataView,
    WorkspaceDataWriter,
)
from visverity.state.app_state import AppState
from visverity.projects.recent_projects_controller import RecentProjectsController
from visverity.sam import SAMManager
from visverity.services.settings.settings_controller import SettingsController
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
    _runtime: RuntimeDependencies = RuntimeDependencies()
    _settings_controller: SettingsController = SettingsController()
    _annotation_sync: AnnotationSyncService = None
    _annotation_io: AnnotationIOController = None
    _runtime_jobs: RuntimeJobsService = None
    _workspace_data_view: WorkspaceDataView | None = None
    _workspace_data_writer: WorkspaceDataWriter | None = None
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
        self._runtime = RuntimeDependencies()
        self._settings_controller = SettingsController()
        self._workspace_data_view = None
        self._workspace_data_writer = None
        self._debug_trace_callback = None
        self._project_controller = None

        self._annotation_io = AnnotationIOController()

        self._annotation_sync = AnnotationSyncService(
            parent=self.window,
            project_state=self.app_state.project,
            runtime_cache=self._runtime.cache,
            debug_trace=self.debug_trace,
        )
        self._workspace_data_writer = EmptyWorkspaceDataWriter()
        self._workspace_data_view = WorkspaceDataView(
            provider=EmptyWorkspaceDataProvider(),
            writer=self._workspace_data_writer,
        )
        self._undo_manager = undo_manager or UndoManager()
        self._sam_manager = sam_manager or SAMManager(
            self.app_state,
            parent=self.window,
            set_runtime_sam_state=self._set_runtime_sam_state,
        )
        self._runtime_jobs = RuntimeJobsService(self._runtime.jobs)
        from visverity.projects.project_controller import ProjectController

        self._project_controller = ProjectController(self)
        type(self)._initialized = True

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
    def ui_state(self) -> UIRuntimeState:
        return self._annotation_sync.state

    @property
    def annotation_sync(self) -> AnnotationSyncService:
        return self._annotation_sync

    @property
    def annotation_io(self) -> AnnotationIOController:
        return self._annotation_io

    @property
    def workspace_data_view(self) -> WorkspaceDataView:
        data_view = self._workspace_data_view
        if data_view is None:
            raise RuntimeError("Workspace data view is not initialized")
        return data_view

    @property
    def workspace_data_writer(self) -> WorkspaceDataWriter:
        data_writer = self._workspace_data_writer
        if data_writer is None:
            raise RuntimeError("Workspace data writer is not initialized")
        return data_writer

    def set_workspace_data_writer(self, writer: WorkspaceDataWriter) -> None:
        self._workspace_data_writer = writer
        data_view = self._workspace_data_view
        if data_view is not None:
            data_view.set_writer(writer)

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

    def cancel_tracked_runners(self) -> None:
        self._runtime_jobs.cancel_tracked_runners()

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

