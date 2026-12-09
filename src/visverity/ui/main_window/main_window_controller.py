from __future__ import annotations
import logging
import sys

from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QAction, QActionGroup, QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QAbstractSpinBox,
    QDockWidget,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QTextEdit,
    QToolBar,
    QWidget,
)


from visverity.annotation.annotation_workflow_controller import (
    AnnotationWorkflowController,
)
from visverity.app_support import performance_trace as perf
from visverity.ui.main_window.classes_dock_controller import ClassesDockController
from visverity.annotation.shared.annotation_view_controller import (
    AnnotationViewController,
)
from visverity.exporters.export_wizard import run_export_wizard
from visverity.importers.import_wizard import ImportWizard
from visverity.projects.project import Project
from visverity.projects.format_versions import PROJECT_FORMAT_VERSION
from visverity.projects.index_archive_worker import ProjectIndexArchiveWorker
from visverity.services.runtime_jobs import BaseWorker
from visverity.state.app_state import AppState
from visverity.services.undo.undo_commands import DeleteProjectImageCommand
from visverity.ui.about_dialog import AboutDialog
from visverity.ui.main_window.ui_main_window import Ui_MainWindow
from visverity.ui.main_window.annotation_view.annotation_view_keyfilter import (
    AnnotationViewKeyFilter,
)
from visverity.ui.main_window.sam_dock_controller import SamDockController
from visverity.ui.main_window.sam_tableview_controller import SamTableViewController
from visverity.ui.main_window.toolbar_controller import ToolbarController
from visverity.ui.settings.settings_dialog import SettingsDialog
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import (
    AnnotationTableViewController,
)

if TYPE_CHECKING:
    from visverity.services.app_services import AppServices

_logger = logging.getLogger(__name__)


class _SamEscapeFilter(QObject):
    def __init__(self, window: MainWindowController) -> None:
        super().__init__(window)
        self._window = window

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            not isinstance(event, QKeyEvent)
            or event.type() != QEvent.Type.KeyPress
            or event.key() != Qt.Key.Key_Escape
            or event.modifiers() != Qt.KeyboardModifier.NoModifier
            or not isinstance(watched, QWidget)
            or self._window.annotation_view_controller.tool_mode != "sam"
            or QApplication.activeModalWidget() is not None
            or QApplication.activePopupWidget() is not None
        ):
            return False
        focus = QApplication.focusWidget()
        if focus is None:
            return False
        target_window = focus.window()
        if target_window is not self._window and not (
            isinstance(target_window, QDockWidget)
            and target_window.parent() is self._window
        ):
            return False

        prompt = self._window.sam_dock_controller.prompt_text_edit
        widget: QWidget | None = focus
        while widget is not None and widget is not self._window:
            if isinstance(
                widget, QLineEdit | QTextEdit | QPlainTextEdit | QAbstractSpinBox
            ):
                if widget is not prompt:
                    return False
                break
            widget = widget.parentWidget()

        if not event.isAutoRepeat():
            self._window.annotation_view_controller.dispatch_key_press(event)
            prompt.clear()
        event.accept()
        return True


class MainWindowController(QMainWindow):
    """High-level main-window lifecycle and wiring coordinator.

    This starts as a small scaffold so we can migrate wiring from app.py in
    controlled slices.
    """

    def __init__(
        self,
        app_state: AppState,
    ) -> None:
        super().__init__()
        self._app_state = app_state
        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)
        # ensure proper application display name
        self.setWindowTitle(self._app_state.display_name)
        self._wired = False
        self._services: AppServices | None = None
        self._import_wizard: ImportWizard | None = None
        self._annotation_workflow_controller: AnnotationWorkflowController | None = None
        self._annotation_view_key_filter: AnnotationViewKeyFilter | None = None
        self._project_operation_active = False
        self._operation_generation = 0
        self._locked_widgets: list[tuple[QWidget, bool]] = []
        self._locked_actions: list[tuple[QAction, bool]] = []

        self._annotation_view_controller = AnnotationViewController(
            self.ui.annotationView
        )
        self.ui.mediaDockWidget.media_list_view.deleteSelectedImage.connect(
            self.on_deleteSelectedImage
        )
        self.ui.mediaDockWidget.media_list_view.selectedImageChanged.connect(
            lambda path: setattr(self._app_state.selection, "selected_image_path", path)
        )

    @property
    def toolbar_controller(self) -> ToolbarController:
        return self.ui.toolBarController

    @property
    def sam_dock_controller(self) -> SamDockController:
        return self.ui.samDockController

    @property
    def annotation_view_controller(self) -> AnnotationViewController:
        return self._annotation_view_controller

    @property
    def classes_dock_controller(self) -> ClassesDockController:
        return self.ui.classesDockWidget

    @property
    def annotations_tableview_controller(self) -> AnnotationTableViewController:
        return self.ui.annotationsTableViewController

    @property
    def annotation_workflow_controller(self) -> AnnotationWorkflowController:
        controller = self._annotation_workflow_controller
        if controller is None:
            raise RuntimeError("Annotation workflow controller is not initialized")
        return controller

    @property
    def is_wired(self) -> bool:
        return self._wired

    @property
    def project_operation_active(self) -> bool:
        return self._project_operation_active

    def _wire_menu_actions(self) -> None:
        # File menu
        menu_file = self.ui.menuFile
        self.ui.actionNew.triggered.connect(
            self._require_services().project_controller.create_new_project
        )
        self.ui.actionOpen.triggered.connect(
            self._require_services().project_controller.open_project
        )
        open_recent_placeholder = self.ui.actionOpen_Recent
        menu_open_recent = QMenu("Open Recent", self)
        menu_file.insertMenu(open_recent_placeholder, menu_open_recent)
        menu_file.removeAction(open_recent_placeholder)
        menu_open_recent.aboutToShow.connect(
            lambda: (
                self._require_services().project_controller.populate_open_recent_menu(
                    menu_open_recent
                )
            )
        )
        self.ui.actionClose_project.triggered.connect(
            self._require_services().project_controller.close_active_project
        )
        self.ui.actionImport.triggered.connect(self.show_import_wizard_dialog)
        self.ui.actionSettings.triggered.connect(self.show_settings_dialog)
        self.ui.actionExport.triggered.connect(
            lambda: run_export_wizard(
                self,
                self._app_state,
                runtime_jobs=self._require_services().runtime_jobs,
            )
        )
        app = QApplication.instance()
        if app is not None:
            self.ui.actionQuit.triggered.connect(self.close)
        self.action_about = QAction("About", self)
        self.action_about.setObjectName("actionAboutVisVerity")
        self.action_about.setMenuRole(QAction.MenuRole.AboutRole)
        self.action_about.triggered.connect(self.show_about_dialog)
        if sys.platform == "darwin":
            self.ui.menubar.addAction(self.action_about)
        else:
            self.ui.menuHelp.addAction(self.action_about)
        # Edit menu
        undo_action = self.ui.actionUndo
        redo_action = self.ui.actionRedo
        self.ui.actionUndo.triggered.connect(lambda: self._run_history_action("undo"))
        self.ui.actionRedo.triggered.connect(lambda: self._run_history_action("redo"))

        def _safe_set_enabled(action: QAction | None, enabled: bool) -> None:
            if action is None:
                return
            try:
                action.setEnabled(enabled)
            except RuntimeError:
                # Action C++ object may already be destroyed during shutdown.
                return

        # Update enabled states based on undo stack
        undo_manager = self._require_services().undo_manager

        def _update_undo_actions(*_args: object) -> None:
            _safe_set_enabled(undo_action, undo_manager.can_undo())
            _safe_set_enabled(redo_action, undo_manager.can_redo())

        undo_manager.undo_stack.canUndoChanged.connect(_update_undo_actions)
        undo_manager.undo_stack.canRedoChanged.connect(_update_undo_actions)
        undo_manager.blockedChanged.connect(_update_undo_actions)
        _update_undo_actions()

        reload_annotations_action = QAction("Reload Annotations", self)
        reload_annotations_action.setObjectName("actionReloadAnnotations")
        reload_annotations_action.triggered.connect(self._reload_selected_annotations)
        self.ui.menuEdit.addAction(reload_annotations_action)

        # View menu
        # wired in .ui file

    def _reload_selected_annotations(self) -> None:
        reload_error: str | None = None
        try:
            if self._require_services().undo_manager.reload_failed_delete_annotations(
                self._app_state.project.current_project
            ):
                self.statusBar().showMessage("", 0)
        except Exception as exc:
            _logger.exception("Unable to reload annotations for image deletion")
            reload_error = f"Unable to reload annotations: {exc}"
        image_path = self._app_state.selection.selected_image_path
        if image_path is not None:
            self._handle_selected_image_path_changed(image_path)
        if reload_error is not None:
            self.statusBar().showMessage(reload_error, 0)

    def _run_history_action(self, action: str) -> None:
        try:
            manager = self._require_services().undo_manager
            if action == "undo":
                manager.undo()
            else:
                manager.redo()
        except Exception as exc:
            _logger.exception("Unable to %s", action)
            self.statusBar().showMessage(f"Unable to {action}: {exc}", 0)

    def show_about_dialog(self) -> None:
        dialog = AboutDialog(parent=self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def show_settings_dialog(self) -> None:
        dialog = SettingsDialog(
            tool_state=self._app_state.tool,
            viewport_state=self._app_state.viewport,
            settings_controller=self._require_services().settings_controller,
            runtime_jobs=self._require_services().runtime_jobs,
            can_map_classes=(
                self._app_state.project.current_project is not None
                and bool(self._app_state.project.classes)
            ),
            parent=self,
        )
        dialog.mapClassesToPaletteRequested.connect(
            self.classes_dock_controller.map_classes_to_palette
        )
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _wire_tool_mode_actions_and_hotkeys(self) -> None:
        self.ui.toolBarController.bind_and_wire(self._app_state.tool)

        action_group = QActionGroup(self)
        action_group.setExclusive(True)
        selected_action_name: str | None = None

        def _can_activate_mode(mode_name: str) -> bool:
            if mode_name != "sam":
                return True
            host_window = self.toolbar_controller.window()
            return self.sam_dock_controller.ensure_sam_tool_ready(
                host_window=host_window,
                sam_manager=self._require_services().sam_manager,
            )

        for action_name, mode_name in self.toolbar_controller.mode_actions:
            action = self.findChild(QAction, action_name)
            if action is None:
                continue

            shortcut = self.toolbar_controller.mode_shortcuts.get(action_name)
            if shortcut is not None:
                action.setShortcut(shortcut)
            action.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
            action.setCheckable(True)
            action_group.addAction(action)
            if selected_action_name is None and action.isChecked():
                selected_action_name = action_name
            action.triggered.connect(
                lambda checked, a=action, m=mode_name: (
                    self.toolbar_controller.on_mode_change_triggered(
                        action_group=action_group,
                        action=a,
                        mode_name=m,
                        checked=checked,
                        can_activate_mode=_can_activate_mode,
                    )
                )
            )

        if selected_action_name is None:
            default_action = self.findChild(QAction, "actionModePan")
            if default_action is not None:
                default_action.setChecked(True)
                selected_action_name = default_action.objectName()

        self.toolbar_controller.initialize_default_mode(
            selected_action_name=selected_action_name,
        )

    def _wire_sam_commit_shortcuts(
        self, workflow_controller: AnnotationWorkflowController
    ) -> None:
        space_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        space_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        space_shortcut.activated.connect(
            lambda: self._handle_space_shortcut(workflow_controller)
        )

    def _handle_space_shortcut(
        self, workflow_controller: AnnotationWorkflowController
    ) -> None:
        if self._app_state.tool.current_tool_mode == "select":
            toggled_visibility = self.annotations_tableview_controller.toggle_selected_annotations_visibility()
            if toggled_visibility:
                return
        workflow_controller.commit_sam_preview_annotations()

    def _wire_annotation_delete_shortcuts(
        self, workflow_controller: AnnotationWorkflowController
    ) -> None:
        annotation_shortcut_hosts = (
            self.ui.annotationView,
            self.ui.annotationsTableViewController,
        )

        for host in annotation_shortcut_hosts:
            delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), host)
            delete_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            delete_shortcut.activated.connect(
                workflow_controller.delete_selected_annotations
            )

            backspace_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Backspace), host)
            backspace_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            backspace_shortcut.activated.connect(
                workflow_controller.delete_selected_annotations
            )

    def _wire_annotation_view_controller(self) -> None:
        # Route tool/sam state updates through controller so it drives view presentation.
        self._app_state.tool.brushSizeChanged.connect(
            self._annotation_view_controller.set_brush_size
        )
        self._app_state.tool.eraserSizeChanged.connect(
            self._annotation_view_controller.set_eraser_size
        )
        self._app_state.viewport.bboxBorderWidthChanged.connect(
            self._annotation_view_controller.set_bbox_border_width
        )
        self._app_state.viewport.showMaskBordersChanged.connect(
            self._annotation_view_controller.set_show_mask_borders
        )
        self._app_state.viewport.maskBorderWidthChanged.connect(
            self._annotation_view_controller.set_mask_border_width
        )
        self._app_state.sam.inputModeChanged.connect(
            self._annotation_view_controller.set_sam_input_mode
        )
        self._app_state.sam.pointLabelChanged.connect(
            self._annotation_view_controller.set_sam_point_label
        )

        # Push current state into the view once after wiring so restored settings apply
        # even if state values were set before these signal connections were established.
        self._annotation_view_controller.set_brush_size(
            self._app_state.tool.brush_size_px
        )
        self._annotation_view_controller.set_eraser_size(
            self._app_state.tool.eraser_size_px
        )
        self._annotation_view_controller.set_bbox_border_width(
            self._app_state.viewport.bbox_border_width
        )
        self._annotation_view_controller.set_show_mask_borders(
            self._app_state.viewport.show_mask_borders
        )
        self._annotation_view_controller.set_mask_border_width(
            self._app_state.viewport.mask_border_width
        )
        self._annotation_view_controller.set_sam_input_mode(
            self._app_state.sam.sam_input_mode
        )
        self._annotation_view_controller.set_sam_point_label(
            self._app_state.sam.sam_point_label
        )

    def _wire_annotation_overlay_refresh_triggering_signals(self) -> None:
        # Refresh overlays when selected image or SAM preview/prompt state changes.
        # Annotation selection changes already trigger refresh through AnnotationSyncService.
        services = self._require_services()
        refresh_annotation_visibility = (
            services.annotation_sync.refresh_annotation_visibility
        )
        request_overlay_refresh = services.annotation_sync.request_overlay_refresh
        self._app_state.viewport.bboxBorderWidthChanged.connect(request_overlay_refresh)
        self._app_state.viewport.showMaskBordersChanged.connect(request_overlay_refresh)
        self._app_state.viewport.maskBorderWidthChanged.connect(request_overlay_refresh)
        self._app_state.selection.selectedImagePathChanged.connect(
            refresh_annotation_visibility
        )
        self._app_state.sam.pointPromptsChanged.connect(request_overlay_refresh)
        self._app_state.sam.boxPromptChanged.connect(request_overlay_refresh)
        self._app_state.sam.currentMasksChanged.connect(request_overlay_refresh)
        self._app_state.sam.currentScoresChanged.connect(request_overlay_refresh)
        self._app_state.sam.reviewSelectionChanged.connect(request_overlay_refresh)
        self._app_state.sam.reviewActiveMaskIndexChanged.connect(
            request_overlay_refresh
        )

    def _wire_connections_with_runtime_dependencies(self) -> None:
        """Mark the controller as wired.

        This method is intentionally idempotent so repeated composition-root
        calls are safe during staged refactors.
        """

        if self._wired:
            return

        # connect annotation visibility checkbox to annotation sync service
        self.ui.annotationsTableViewController.annotation_table_model.annotationVisibilityChanged.connect(
            self._require_services().annotation_sync.set_annotation_visibility
        )
        # connect annotation selection in annotation table view to annotation sync for highlithing
        self.ui.annotationsTableViewController.selectedAnnotationsChanged.connect(
            self._handle_selected_annotations_changed
        )
        self._app_state.selection.selectedImagePathChanged.connect(
            self._handle_selected_image_path_changed
        )

        self._require_services().project_controller.activeProjectChanged.connect(
            self._handle_active_project_changed
        )
        self._wire_menu_actions()
        self._wire_tool_mode_actions_and_hotkeys()
        self.ui.annotationsDockController.bind_and_wire(
            services=self._require_services(),
            app_state=self._app_state,
            annotation_workflow_controller=self.annotation_workflow_controller,
            annotation_tableview_controller=self.annotations_tableview_controller,
        )
        self._wire_annotation_view_controller()
        self._wire_annotation_overlay_refresh_triggering_signals()
        self._wire_application_shutdown()
        self._wired = True

    def bind_and_wire(self, services: AppServices) -> None:
        self._services = services
        from visverity.sam.sam_manager import SAMManager

        if isinstance(services.sam_manager, SAMManager):
            self.sam_dock_controller.set_model_manager(services.sam_manager)
        self.ui.mediaDockWidget.bind_and_wire(
            services=services, app_state=self._app_state
        )
        self.ui.mediaDockWidget.media_view_widget_controller.set_workspace_dataset_view(
            self._app_state.workspace_dataset_view
        )
        self.classes_dock_controller.bind_and_wire(
            app_state=self._app_state,
            services=services,
        )
        self._import_wizard = ImportWizard(
            window=self,
            runtime_jobs=services.runtime_jobs,
        )
        self._import_wizard.importCompleted.connect(self._handle_import_payload)
        self._import_wizard.importFailed.connect(self._handle_import_failure)
        self._import_wizard.cocoImportFailed.connect(self._handle_coco_import_failure)
        self._import_wizard.importPublishedFailure.connect(
            self._handle_published_import_failure
        )
        self._wire_working_tree_monitor(services)
        self.ui.mediaDockWidget.oxen_controller.changesDiscarded.connect(
            self._handle_changes_discarded
        )
        self.ui.mediaDockWidget.oxen_controller.annotationLoadFailed.connect(
            self._handle_discard_annotation_load_failure
        )
        self.ui.mediaDockWidget.oxen_controller.branchChanged.connect(
            self._handle_branch_changed
        )
        self.ui.mediaDockWidget.oxen_controller.checkoutRequested.connect(
            self._start_checkout
        )
        self.ui.mediaDockWidget.oxen_controller.commitRequested.connect(
            self._start_commit
        )
        self._annotation_workflow_controller = (
            self.create_annotation_workflow_controller(services)
        )
        self._wire_connections_with_runtime_dependencies()
        services.settings_controller.wire_display_settings_bindings(self._app_state)

    def _wire_working_tree_monitor(self, services: AppServices) -> None:
        monitor = services.working_tree_monitor
        # Undo, redo and every command push (annotation edits, image deletes) change project files.
        services.undo_manager.undo_stack.indexChanged.connect(
            lambda _index: monitor.notify()
        )
        self._app_state.workspace_dataset_view.writeCompleted.connect(monitor.notify)

        wizard = self._require_import_wizard()
        # An import writes thousands of files from a worker, so hold the signal and announce once at the end.
        wizard.importStarted.connect(monitor.hold)
        wizard.importCompleted.connect(lambda _payload: self._end_import_hold(monitor))
        wizard.importFailed.connect(lambda _message: self._end_import_hold(monitor))

    @staticmethod
    def _end_import_hold(monitor: Any) -> None:
        monitor.release()
        monitor.notify()

    def _confirm_close_with_unsaved_changes(self) -> bool:
        workflow = self._annotation_workflow_controller
        if workflow is None:
            return True
        try:
            self.annotation_view_controller.flush_brush_session()
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Unable to Save",
                f"Unable to finish the current brush edit:\n{exc}",
            )
            return False
        if not workflow.has_pending_annotation_saves:
            return True
        choice = QMessageBox.warning(
            self,
            "Unsaved Annotation Changes",
            "Some annotation changes have not been saved. Save them before closing?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if choice == QMessageBox.StandardButton.Cancel:
            return False
        if choice == QMessageBox.StandardButton.Discard:
            return True
        if choice != QMessageBox.StandardButton.Save:
            return False
        errors = workflow.save_pending_annotation_changes()
        if errors:
            QMessageBox.critical(
                self,
                "Unable to Save",
                "The application will remain open.\n\n" + "\n".join(errors),
            )
            return False
        return not workflow.has_pending_annotation_saves

    def _wire_application_shutdown(self) -> None:
        app = QApplication.instance()
        services = self._require_services()
        state = {"saved": False, "closing": False, "ready": False, "checking": False}

        def finish_close():
            state["ready"] = True
            drain.stop()
            self.close()

        def drain_shutdown():
            if (
                services.runtime_jobs.active_jobs()
                or services.oxen_manager.busy
                or services.inference_service.shutdown_pending
            ):
                return
            if not services.oxen_manager.worker_running:
                finish_close()
            else:
                services.oxen_manager.stop_worker()

        drain = QTimer(self)
        drain.setInterval(25)
        drain.timeout.connect(drain_shutdown)
        services.oxen_manager.workerStopped.connect(
            lambda: drain_shutdown() if state["closing"] else None
        )

        def _save_ui_settings() -> None:
            if state["saved"]:
                return
            services.settings_controller.save_window_settings(self)
            services.settings_controller.save_setting(
                "tools/brush_size",
                int(self._app_state.tool.brush_size_px),
            )
            services.settings_controller.save_setting(
                "tools/eraser_size",
                int(self._app_state.tool.eraser_size_px),
            )
            services.settings_controller.save_setting(
                "tools/sam_prompt",
                str(self._app_state.sam.sam_prompt),
            )
            state["saved"] = True

        class _WindowClosePersistenceFilter(QObject):
            def eventFilter(self, watched: QObject, event: QEvent) -> bool:
                if (
                    watched is app
                    and event.type() == QEvent.Type.Quit
                    and not state["ready"]
                ):
                    if not state["closing"] and not state["checking"]:
                        QTimer.singleShot(0, self_window.close)
                    return True
                if watched is self_window and event.type() == QEvent.Type.Close:
                    if not state["ready"]:
                        event.ignore()
                        if state["closing"] or state["checking"]:
                            return True
                        state["checking"] = True
                        try:
                            if not self_window._confirm_close_with_unsaved_changes():
                                return True
                            _save_ui_settings()
                        except Exception as exc:
                            QMessageBox.critical(
                                self_window,
                                "Unable to Close",
                                f"The application will remain open.\n{exc}",
                            )
                            return True
                        finally:
                            state["checking"] = False
                        state["closing"] = True
                        self_window.ui.mediaDockWidget.oxen_controller.prepare_shutdown()
                        self_window.setEnabled(False)
                        services.sam_manager.begin_shutdown()
                        services.inference_service.begin_shutdown()
                        services.runtime_jobs.cancel_all()
                        drain.start()
                        return True
                return False

        self_window = self
        close_filter = _WindowClosePersistenceFilter(self)
        install_event_filter = getattr(self, "installEventFilter", None)
        if callable(install_event_filter):
            install_event_filter(close_filter)
        set_property = getattr(self, "setProperty", None)
        if callable(set_property):
            set_property("_close_persistence_filter", close_filter)
        try:
            self._close_persistence_filter = close_filter
        except Exception:
            pass

        if app is not None:
            app.installEventFilter(close_filter)
            app.aboutToQuit.connect(_save_ui_settings)
            app.aboutToQuit.connect(
                services.annotation_sync.shutdown_annotation_cache_jobs
            )
            app.aboutToQuit.connect(services.shutdown_runtime_jobs)
            app.aboutToQuit.connect(services.sam_manager.shutdown)
            app.aboutToQuit.connect(services.inference_service.shutdown)

    def create_annotation_workflow_controller(
        self,
        services: AppServices,
    ) -> AnnotationWorkflowController:
        if self._annotation_workflow_controller is not None:
            raise RuntimeError("Annotation workflow controller is already initialized")

        controller = AnnotationWorkflowController(
            self,
            self._app_state,
            app_services=services,
            selected_class_id=self.classes_dock_controller.selected_class_id,
            annotations_tableview_controller=self.annotations_tableview_controller,
            annotation_view_controller=self.annotation_view_controller,
        )
        self._annotation_workflow_controller = controller
        self._wire_annotation_view_key_filter(controller)

        self._wire_sam_commit_shortcuts(controller)
        self._wire_annotation_delete_shortcuts(controller)
        self.ui.samDockController.bind_and_wire(self._app_state.sam)
        app = QApplication.instance()
        if app is None:
            raise RuntimeError("SAM shortcuts require an application instance")
        self._sam_escape_filter = _SamEscapeFilter(self)
        app.installEventFilter(self._sam_escape_filter)
        self._wire_sam_review_table(controller)
        self._require_services().extension_signal_hub.requestReplaceImageAnnotations.connect(
            controller.replace_annotations
        )
        return controller

    def _wire_annotation_view_key_filter(
        self,
        workflow_controller: AnnotationWorkflowController,
    ) -> None:
        if self._annotation_view_key_filter is not None:
            return
        key_filter = AnnotationViewKeyFilter(
            workflow_controller=workflow_controller,
            project_state=self._app_state.project,
            parent=self,
        )
        self.ui.annotationView.installEventFilter(key_filter)
        self._annotation_view_key_filter = key_filter

    def _wire_sam_review_table(
        self,
        workflow_controller: AnnotationWorkflowController,
    ) -> None:
        sam_table_controller = self.findChild(
            SamTableViewController, "samTableViewController"
        )
        if sam_table_controller is None:
            return
        sam_table_controller.wire_review_table(
            sam_state=self._app_state.sam,
            workflow_controller=workflow_controller,
            sam_dock_controller=self.sam_dock_controller,
        )

    def _require_services(self) -> AppServices:
        services = self._services
        if services is None:
            raise RuntimeError("MainWindowController services are not initialized")
        return services

    def _handle_active_project_changed(self, project: Project | None) -> None:
        self.classes_dock_controller.set_class_writes_blocked(False)
        if project is not None:
            self.classes_dock_controller.set_classes_in_state(
                project.classes, persist=False
            )
            self.annotations_tableview_controller.clear()
        else:
            self.classes_dock_controller.set_classes_in_state([], persist=False)
            self.annotations_tableview_controller.clear()
            self.ui.mediaDockWidget.media_view_widget_controller.clear()
        self.ui.mediaDockWidget.media_view_widget_controller.set_project(project)

    def on_overlay_annotation_clicked(
        self,
        annotation_key: str | None,
        modifiers: Qt.KeyboardModifier,
    ) -> None:
        _services = self._require_services()
        _logger.debug(
            f"_on_overlay_annotation_clicked key={annotation_key!s} modifiers={modifiers!s}"
        )
        self.annotations_tableview_controller.apply_click_selection(
            annotation_key, modifiers
        )
        _logger.debug("_on_overlay_annotation_clicked apply_click_selection done")

    def _handle_selected_annotations_changed(self, annotation_keys: list[str]) -> None:

        _logger.debug(
            "_on_annotation_selected start "
            f"previous={self._app_state.selection.selected_annotation_keys!s} incoming={annotation_keys!s}"
        )

        previous_keys = self._app_state.selection.selected_annotation_keys
        if previous_keys == annotation_keys:
            _logger.debug(
                "_handle_selected_annotations_changed no-op (selection unchanged)"
            )
            _logger.debug("_handle_selected_annotations_changed end")
            return

        if (
            self._app_state.tool.current_tool_mode == "brush"
            and self.annotation_view_controller.is_brush_drag_active()
        ):
            _logger.debug(
                "_on_annotation_selected skipping brush flush during active brush drag"
            )
        else:
            _logger.debug(
                "_on_annotation_selected flushing brush session due to selection change"
            )
            self.annotation_view_controller.flush_brush_session()

        self._app_state.selection.selected_annotation_keys = annotation_keys

        self._require_services().annotation_sync.refresh_annotation_visibility()
        _logger.debug(
            "_on_annotation_selected applied state "
            f"selected_annotation={self._app_state.selection.selected_annotation_keys!s}"
        )

        if (
            self.annotation_view_controller is not None
            and self._app_state.tool.current_tool_mode == "brush"
            and len(annotation_keys) <= 1
        ):
            annotation_key = annotation_keys[0] if annotation_keys else None
            _logger.debug("_on_annotation_selected preparing brush session")
            self.annotation_view_controller.prepare_brush_session(annotation_key)

        _logger.debug("_on_annotation_selected end")

    def _handle_changes_discarded(self, media_set_changed: bool) -> None:
        # Undo commands may reference media or annotation files that were just removed or replaced.
        self._require_services().undo_manager.clear()
        project = self._app_state.project.current_project
        if project is None:
            return
        if media_set_changed:
            self.ui.mediaDockWidget.media_view_widget_controller.set_project(project)
            return
        selected_image_path = self._app_state.selection.selected_image_path
        if selected_image_path is not None:
            # Reload from disk so stale in-memory annotations are never autosaved over the restored file.
            self._handle_selected_image_path_changed(selected_image_path)

    def _handle_branch_changed(self) -> None:
        self._start_checkout(None)

    def _set_project_operation_active(self, active: bool) -> None:
        if self._project_operation_active == active:
            return
        self._project_operation_active = active
        services = self._require_services()
        self._app_state.workspace_dataset_view.set_suspended(active)
        if active:
            services.working_tree_monitor.hold()
            self._locked_actions = [
                (action, action.isEnabled()) for action in self.findChildren(QAction)
            ]
            for action, enabled in self._locked_actions:
                action.setEnabled(False)
            widgets = [
                self.centralWidget(),
                self.menuBar(),
                *self.findChildren(QDockWidget),
                *self.findChildren(QToolBar),
            ]
            self._locked_widgets = [
                (widget, widget.isEnabled()) for widget in widgets if widget is not None
            ]
            for widget, enabled in self._locked_widgets:
                widget.setEnabled(False)
        else:
            for action, enabled in self._locked_actions:
                action.setEnabled(enabled)
            self._locked_actions = []
            for widget, enabled in self._locked_widgets:
                widget.setEnabled(enabled)
            self._locked_widgets = []
            services.working_tree_monitor.release()
        self.ui.mediaDockWidget.oxen_controller.set_project_operation_active(active)

    def _start_commit(self, message: str) -> None:
        message = message.strip()
        if self._project_operation_active or not message:
            return
        services = self._require_services()
        if not services.oxen_manager.repository_ready:
            QMessageBox.warning(
                self,
                "Repository Unavailable",
                "Reopen the project before committing. Inspect history before retrying an interrupted commit.",
            )
            return
        project = self._app_state.project.current_project
        if project is None:
            return
        if services.runtime_jobs.active_jobs():
            QMessageBox.information(
                self,
                "Commit",
                "Wait for the current background tasks to finish before committing.",
            )
            return
        self.annotation_view_controller.flush_brush_session()
        services.ui_state.image_update_generation += 1
        self._operation_generation += 1
        generation = self._operation_generation
        self.ui.mediaDockWidget.oxen_controller._set_commit_in_flight(True)
        self._set_project_operation_active(True)
        state = {
            "phase": "preflight",
            "staging_started": False,
            "commit_started": False,
            "terminal": False,
        }
        try:
            operation = services.runtime_jobs.begin_operation(
                window=self,
                category="oxen_commit",
                title="Commit",
                on_finished=lambda payload: self._commit_finished(
                    project, generation, payload
                ),
                on_failed=lambda error: self._commit_failed(
                    project, generation, state, error
                ),
            )
        except Exception as exc:
            self._commit_failed(project, generation, state, str(exc))
            return

        def fail(error):
            if not state["terminal"]:
                state["terminal"] = True
                operation.failed.emit(error)

        def complete(refresh_error=""):
            if not state["terminal"]:
                state["terminal"] = True
                operation.finished.emit(
                    {"message": message, "refresh_error": refresh_error}
                )

        def refreshed(payload):
            services.oxen_manager.oxenSnapshotChanged.emit(payload["snapshot"])
            complete()

        def committed(payload):
            state["phase"] = "refresh"
            operation.progress.emit(0, 0, "Refreshing repository...")
            services.oxen_manager.request(
                "refresh",
                {"include_history": True},
                on_finished=refreshed,
                on_failed=complete,
            )

        def staged(payload):
            state["phase"] = "commit"
            state["commit_started"] = True
            operation.progress.emit(0, 0, "Committing staged changes...")
            services.oxen_manager.request(
                "commit",
                {"message": message},
                on_finished=committed,
                on_failed=fail,
                on_output=lambda text: operation.output.emit("stderr", text),
            )

        def stage_metadata(_payload):
            services.oxen_manager.request(
                "add",
                {"path": str(project.metadata_dir)},
                on_finished=staged,
                on_failed=fail,
                on_output=lambda text: operation.output.emit("stderr", text),
            )

        def stage_ignore(_payload):
            services.oxen_manager.request(
                "add",
                {"path": str(project.oxenignore_path)},
                on_finished=stage_metadata,
                on_failed=fail,
            )

        def exported(payload):
            state["phase"] = "staging"
            state["staging_started"] = True
            operation.progress.emit(0, 0, "Staging project metadata...")
            services.oxen_manager.request(
                "add",
                {"path": str(project.project_descriptor_path)},
                on_finished=stage_ignore,
                on_failed=fail,
                on_output=lambda text: operation.output.emit("stderr", text),
            )

        def checked(payload):
            state["phase"] = "export"
            operation.progress.emit(0, 0, "Exporting project index...")
            operation.run_local(
                ProjectIndexArchiveWorker(project), on_finished=exported, on_failed=fail
            )

        operation.progress.emit(0, 0, "Checking repository...")
        services.oxen_manager.request(
            "ensure_no_merge",
            {"action": "committing"},
            on_finished=checked,
            on_failed=fail,
        )

    def _commit_finished(
        self, project: Project, generation: int, payload: dict[str, Any]
    ) -> None:
        if generation != self._operation_generation:
            return
        controller = self.ui.mediaDockWidget.oxen_controller
        if self._app_state.project.current_project is project:
            controller.ui.messageLineEdit.clear()
        controller._set_commit_in_flight(False)
        self._set_project_operation_active(False)
        if self._app_state.project.current_project is not project:
            return
        message = str(payload.get("message", ""))
        self.statusBar().showMessage(f"Committed: {message}", 7000)
        if payload.get("refresh_error"):
            QMessageBox.warning(
                self,
                "Commit Completed",
                f"The commit succeeded, but the repository view could not be refreshed. Do not repeat the commit; refresh the view instead.\n\n{payload['refresh_error']}",
            )

    def _commit_failed(
        self, project: Project, generation: int, state: dict, message: str
    ) -> None:
        if generation != self._operation_generation:
            return
        self.ui.mediaDockWidget.oxen_controller._set_commit_in_flight(False)
        self._set_project_operation_active(False)
        if self._app_state.project.current_project is not project:
            return
        if state["commit_started"]:
            prefix = "The commit did not report success. Verify repository history before retrying; exported metadata and staged changes were retained."
        elif state["staging_started"]:
            prefix = "Commit not performed. Staging metadata failed; some files may already be staged."
        elif state["phase"] == "export":
            prefix = "Commit not performed. Project index export failed."
        else:
            prefix = "Commit not performed. Repository checks failed."
        QMessageBox.warning(self, "Commit Failed", f"{prefix}\n\n{message}")

    def _start_checkout(self, target: str | None, detached: bool = False) -> None:
        if self._project_operation_active:
            return
        services = self._require_services()
        if not services.oxen_manager.repository_ready:
            QMessageBox.warning(
                self,
                "Repository Unavailable",
                "Reopen the project before switching revisions.",
            )
            return
        project = self._app_state.project.current_project
        if project is None:
            return
        if services.runtime_jobs.active_jobs():
            QMessageBox.information(
                self,
                "Switch Revision",
                "Wait for the current background tasks to finish before switching revisions.",
            )
            return
        self.annotation_view_controller.flush_brush_session()
        services.ui_state.image_update_generation += 1
        self._operation_generation += 1
        self._set_project_operation_active(True)
        self._submit_checkout(project, target, detached, self._operation_generation)

    def _submit_checkout(
        self, project: Project, target: str | None, detached: bool, generation: int
    ) -> None:
        services = self._require_services()
        started = perf_counter()
        checkout_started: float | None = None
        state = {
            "requires_recovery": target is None,
            "checkout_completed": target is None,
            "terminal": False,
        }
        try:
            operation = services.runtime_jobs.begin_operation(
                window=self,
                category="oxen_checkout",
                title="Switch Revision",
                on_finished=lambda payload: self._checkout_finished(
                    project, generation
                ),
                on_failed=lambda message: self._checkout_failed(
                    project, generation, state, message
                ),
            )
        except Exception as exc:
            self._checkout_failed(project, generation, state, str(exc))
            return

        def report(value: int, total: int, message: str) -> None:
            operation.progress.emit(value, total, message)
            operation.output.emit(
                "stdout", f"[{perf_counter() - started:.1f}s] {message}\n"
            )

        def fail(message):
            if not state["terminal"]:
                state["terminal"] = True
                operation.output.emit(
                    "stderr",
                    f"[{perf_counter() - started:.1f}s] Revision switch failed: {message}\n",
                )
                operation.failed.emit(message)

        def complete(payload):
            if not state["terminal"]:
                state["terminal"] = True
                operation.finished.emit(payload)

        def rebuild(payload):
            state["checkout_completed"] = True
            if checkout_started is not None:
                operation.output.emit(
                    "stdout",
                    f"Oxen revision file restoration completed in {perf_counter() - checkout_started:.1f}s.\n",
                )
            report(0, 0, "Rebuilding project index from metadata CSVs...")
            try:
                needs_upgrade = (
                    project.validate_project_descriptor() < PROJECT_FORMAT_VERSION
                    or project.upgrade_pending
                )
            except ValueError as exc:
                fail(str(exc))
                return
            if (
                needs_upgrade
                and QMessageBox.question(
                    self,
                    "Upgrade Historical Project",
                    "This revision needs a project upgrade before editing. Upgrade it now? "
                    "Older apps will no longer open it. Commit the upgrade changes afterward.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                != QMessageBox.StandardButton.Yes
            ):
                fail(
                    "Project upgrade declined. Close the project or retry to upgrade before editing."
                )
                return

            def rehydrate(progress):
                rebuild_started = perf_counter()
                project.rehydrate_project_index(progress=report)
                if needs_upgrade:
                    project.upgrade(progress=report)
                project.annotations_dir.mkdir(exist_ok=True)
                project.media_dir.mkdir(exist_ok=True)
                report(
                    0,
                    0,
                    f"Project index rebuilt in {perf_counter() - rebuild_started:.1f}s. Reloading project views...",
                )
                return {"upgraded": needs_upgrade}

            def rebuilt(result):
                if result.get("upgraded"):
                    QMessageBox.information(
                        self,
                        "Project Upgraded",
                        "Commit the project upgrade changes to Oxen before switching revisions.",
                    )
                complete(result)

            operation.run_local(
                BaseWorker(cancelable=False, task=rehydrate),
                on_finished=rebuilt,
                on_failed=fail,
            )

        def checked(payload):
            nonlocal checkout_started
            state["requires_recovery"] = True
            checkout_started = perf_counter()
            report(
                0,
                0,
                "Restoring revision files with Oxen (media, annotations and metadata)...",
            )
            action = "checkout_commit" if detached else "checkout_branch"
            data = {"commit_id": target} if detached else {"name": target}
            services.oxen_manager.request(
                action,
                data,
                on_finished=rebuild,
                on_failed=fail,
                on_output=lambda text: operation.output.emit("stderr", text),
            )

        if target is None:
            rebuild({})
        else:

            def exported_for_checkout(_payload):
                report(0, 0, "Checking working tree for uncommitted changes...")
                services.oxen_manager.request(
                    "ensure_clean",
                    {"action": "switching revisions"},
                    on_finished=checked,
                    on_failed=fail,
                )

            report(0, 0, "Archiving index-only changes before checkout...")
            operation.run_local(
                ProjectIndexArchiveWorker(project),
                on_finished=exported_for_checkout,
                on_failed=fail,
            )

    def _checkout_finished(self, project: Project, generation: int) -> None:
        if generation != self._operation_generation:
            return
        self._set_project_operation_active(False)
        if self._app_state.project.current_project is not project:
            return
        try:
            self._reload_after_branch_change()
            self.ui.mediaDockWidget.oxen_controller._request_refresh(
                include_history=True
            )
            self.statusBar().showMessage(
                "Revision switched and project index rebuilt.", 7000
            )
        except Exception as exc:
            self._set_project_operation_active(True)
            self._show_checkout_recovery(
                project,
                generation,
                f"The revision changed, but the views could not be reloaded:\n{exc}",
            )

    def _checkout_failed(
        self, project: Project, generation: int, state: dict, message: str
    ) -> None:
        if generation != self._operation_generation:
            return
        if self._app_state.project.current_project is not project:
            self._set_project_operation_active(False)
            return
        if not state["requires_recovery"]:
            self._set_project_operation_active(False)
            QMessageBox.warning(self, "Revision Switch Failed", message)
            return
        prefix = (
            "The revision switched, but its project index could not be rebuilt."
            if state["checkout_completed"]
            else "Checkout did not complete. The working tree may have changed."
        )
        self._show_checkout_recovery(project, generation, f"{prefix}\n\n{message}")

    def _show_checkout_recovery(
        self, project: Project, generation: int, message: str
    ) -> None:
        dialog = QMessageBox(
            QMessageBox.Icon.Warning, "Project Recovery Required", message, parent=self
        )
        retry = dialog.addButton("Retry Rebuild", QMessageBox.ButtonRole.AcceptRole)
        close = dialog.addButton(
            "Close Project", QMessageBox.ButtonRole.DestructiveRole
        )
        dialog.setEscapeButton(close)
        dialog.exec()
        if dialog.clickedButton() is retry:
            self._submit_checkout(project, None, False, generation)
        else:
            self._set_project_operation_active(False)
            self._require_services().project_controller.close_active_project()

    def _reload_after_branch_change(self) -> None:
        services = self._require_services()
        services.undo_manager.clear()
        services.annotation_sync.annotation_cache.clear()
        project = self._app_state.project.current_project
        if project is None:
            return
        selection = self._app_state.selection
        previous_image_path = selection.selected_image_path
        project.load_classes()
        self.classes_dock_controller.set_classes_in_state(project.classes)
        self.ui.mediaDockWidget.media_view_widget_controller.set_project(project)
        # The path setter emits only on change, so an unchanged selection would keep the old branch's annotations.
        if (
            previous_image_path is not None
            and selection.selected_image_path == previous_image_path
        ):
            if previous_image_path.exists():
                self._handle_selected_image_path_changed(previous_image_path)
            else:
                selection.selected_image_path = None

    def _handle_selected_image_path_changed(self, image_path: Path | None) -> None:
        if image_path is not None and getattr(self, "_project_operation_active", False):
            return
        services = self._require_services()
        _logger.debug(
            f"_update_selected_image requested image_path={image_path!s} "
            f"prev_selected={self._app_state.selection.selected_image_path!s}"
        )
        generation = services.ui_state.image_update_generation + 1
        services.ui_state.image_update_generation = generation
        _logger.debug(f"_update_selected_image queued generation={generation}")
        perf.event(
            "annotation_load.requested",
            annotation_load_id=generation,
            has_image=image_path is not None,
        )

        def _apply_selected_image_update(
            expected_generation: int = generation,
            selected_path: Path | None = image_path,
        ) -> None:
            current_generation = services.ui_state.image_update_generation
            if current_generation != expected_generation:
                perf.event(
                    "annotation_load.discarded",
                    annotation_load_id=expected_generation,
                )
                _logger.debug(
                    "_apply_selected_image_update skipped stale "
                    f"expected={expected_generation} current={current_generation}"
                )
                return

            with (
                perf.annotation_load_context(expected_generation),
                perf.span("annotation_load.image_update"),
            ):
                _logger.debug(
                    "_apply_selected_image_update start "
                    f"generation={expected_generation} selected_path={selected_path!s}"
                )
                _logger.debug("_apply_selected_image_update flushing brush session")
                self.annotation_view_controller.flush_brush_session()

                _logger.debug(
                    "_apply_selected_image_update calling workflow controller update_selected_image"
                )
                self.annotation_workflow_controller.update_selected_image(
                    selected_path,
                    refresh_annotation_visibility=services.annotation_sync.refresh_annotation_visibility,
                    queue_render_cache_rebuild=services.annotation_sync.queue_annotation_render_cache_rebuild,
                )
                _logger.debug(
                    "_apply_selected_image_update finished workflow controller update_selected_image"
                )

                _logger.debug("_apply_selected_image_update clearing SAM prompts")
                services.sam_manager.clear_prompts()
                _logger.debug("_apply_selected_image_update done")

        QTimer.singleShot(0, _apply_selected_image_update)

    def _require_import_wizard(self) -> ImportWizard:
        import_wizard = self._import_wizard
        if import_wizard is None:
            raise RuntimeError("Import wizard is not initialized")
        return import_wizard

    def show_import_wizard_dialog(self) -> None:
        self._require_import_wizard().run_import_wizard()

    def _handle_import_failure(self, message: str) -> None:
        QMessageBox.critical(self, "Import", message)

    def _handle_coco_import_failure(self, payload: dict[str, Any]) -> None:
        project = self._app_state.project.current_project
        if project is None or Path(payload["project_path"]) != project.path:
            return
        self.classes_dock_controller.set_class_writes_blocked(True)
        try:
            previous = self._app_state.project.classes or []
            classes = project.load_classes()
            self.classes_dock_controller.set_classes_in_state(classes, persist=False)
            self._require_services().undo_manager.preserve_imported_classes(
                previous, classes
            )
        except Exception as exc:
            self.statusBar().showMessage(
                f"Unable to refresh classes: {exc}. Reopen the project before editing classes.",
                0,
            )
        else:
            self.classes_dock_controller.set_class_writes_blocked(False)

    def _handle_published_import_failure(self, payload: dict[str, Any]) -> None:
        project = self._app_state.project.current_project
        if project is None or Path(payload["project_path"]) != project.path:
            return
        view = self._app_state.workspace_dataset_view
        snapshot = view.annotations_snapshot
        if snapshot is not None and snapshot.media_path.resolve() in {
            Path(path).resolve() for path in payload["media_paths"]
        }:
            view.invalidate_annotations_snapshot()
        self.annotation_workflow_controller.block_published_import(
            project.path, payload["media_paths"], payload["error"]
        )

    def _handle_discard_annotation_load_failure(self, payload: dict[str, Any]) -> None:
        project = self._app_state.project.current_project
        if project is None or Path(payload["project_path"]) != project.path:
            return
        media_path = Path(payload["media_path"])
        view = self._app_state.workspace_dataset_view
        snapshot = view.annotations_snapshot
        if (
            snapshot is not None
            and snapshot.media_path.resolve() == media_path.resolve()
        ):
            view.invalidate_annotations_snapshot()
        self.annotation_workflow_controller.block_published_import(
            project.path, [media_path], payload["error"]
        )

    def _handle_import_payload(self, payload: dict[str, Any]) -> None:
        project = self._app_state.project.current_project
        if project is None or (
            payload.get("project_path")
            and Path(payload["project_path"]) != project.path
        ):
            return
        import_type = payload.get("import_type")
        if import_type == "raw_images":
            self._handle_raw_import_payload(payload)
        elif import_type == "coco":
            self._handle_coco_import_payload(payload)

    def _handle_raw_import_payload(self, payload: dict[str, Any]) -> None:
        project = self._app_state.project.current_project
        if project is None:
            return

        counts = payload.get("counts", {})
        total_media = int(payload.get("total_media", 0))
        imported_count = int(payload.get("imported_count", 0))
        copied_count = int(payload.get("copied_count", 0))
        canceled = bool(payload.get("canceled", False))
        prefix = "Import canceled. " if canceled else "Import complete. "

        self.statusBar().showMessage(
            (
                f"{prefix}Processed {imported_count} images "
                f"({copied_count} copied). "
                f"Total media: {total_media}, Unstarted: {counts.get('unstarted', 0)}, "
                f"Done: {counts.get('done', 0)}"
            ),
            12000,
        )

        self.ui.mediaDockWidget.media_view_widget_controller.set_project(project)
        self._require_services().annotation_sync.refresh_annotation_visibility()

    def _handle_coco_import_payload(self, payload: dict[str, Any]) -> None:
        project = self._app_state.project.current_project
        if project is None:
            return

        class_refresh_error: str | None = None
        self.classes_dock_controller.set_class_writes_blocked(True)
        try:
            previous = self._app_state.project.classes or []
            classes = project.load_classes()
            self.classes_dock_controller.set_classes_in_state(classes, persist=False)
            self._require_services().undo_manager.preserve_imported_classes(
                previous, classes
            )
        except Exception as exc:
            class_refresh_error = (
                f"Unable to refresh classes: {exc}. Reopen the project before "
                "editing classes."
            )
        else:
            self.classes_dock_controller.set_class_writes_blocked(False)

        counts = payload.get("counts", {})
        total_media = int(payload.get("total_media", 0))
        imported_count = int(payload.get("imported_count", 0))
        copied_count = int(payload.get("copied_count", 0))
        missing_count = int(payload.get("missing_count", 0))
        canceled = bool(payload.get("canceled", False))
        prefix = "Import canceled. " if canceled else "Import complete. "

        self.statusBar().showMessage(
            class_refresh_error
            or (
                f"{prefix}Processed COCO images: {imported_count} "
                f"({copied_count} copied, {missing_count} missing). "
                f"Total media: {total_media}, Unstarted: {counts.get('unstarted', 0)}, "
                f"Done: {counts.get('done', 0)}"
            ),
            0 if class_refresh_error else 12000,
        )

        self.ui.mediaDockWidget.media_view_widget_controller.set_project(project)
        self._require_services().annotation_sync.refresh_annotation_visibility()

    def on_deleteSelectedImage(self, path: str) -> None:
        project = self._app_state.project.current_project
        if project is None:
            return

        deleted_path = Path(path)

        def _normalized(candidate: Path) -> Path:
            try:
                return candidate.resolve()
            except OSError:
                return candidate

        def _refresh_after_delete(phase: str) -> None:
            if phase == "redo":
                changed_selection = (
                    self.ui.mediaDockWidget.media_list_view.remove_image_path(path)
                )
                selected_image_path = self._app_state.selection.selected_image_path
                if (
                    not changed_selection
                    and selected_image_path is not None
                    and _normalized(selected_image_path) == _normalized(deleted_path)
                ):
                    self._app_state.selection.selected_image_path = None
                    changed_selection = True

                if changed_selection:
                    self._app_state.selection.selected_annotation_keys = []
                    self._app_state.project.selected_image_annotations = []
                return

            self.ui.mediaDockWidget.media_list_view.restore_image_path(path)

        try:
            command = DeleteProjectImageCommand(
                project=project,
                image_path=path,
                on_after_apply=_refresh_after_delete,
            )
            self._require_services().undo_manager.push_command(command)
        except Exception as exc:
            _logger.exception("Unable to delete image %s", deleted_path)
            self.statusBar().showMessage(
                f"Unable to delete image {deleted_path}: {exc}", 0
            )
