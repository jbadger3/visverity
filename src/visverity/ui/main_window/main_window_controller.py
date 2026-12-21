from __future__ import annotations
import logging
import sqlite3

from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QEvent, QObject, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QAction, QActionGroup, QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QAbstractSpinBox,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QToolBar,
    QToolButton,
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
from visverity.ui.main_window.view_controllers.media_listview_controller import (
    IMAGE_PATH_ROLE,
    MEDIA_ID_ROLE,
)
from visverity.projects.media_paths import (
    is_namespaced_import,
    linked_source_relative_path,
    media_import_uuid,
)
from visverity.projects.media_roots import (
    MediaRootMappingChanged,
    MediaRootMappingUncertain,
    MediaRoots,
)
from visverity.projects.project import Project, ProjectAccessMode
from visverity.state.app_state import AppState
from visverity.services.undo.undo_commands import (
    ClassCommandError,
    DeleteProjectImageCommand,
    RestoreProjectImageCommand,
)
from visverity.services.undo.undo_manager import AnnotationImageMismatchError
from visverity.services.undo.tag_commands import TagCommandError
from visverity.ui.about_dialog import AboutDialog
from visverity.ui.busy_indicator import BusyIndicator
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
    from visverity.projects.project_controller import ProjectSaveRequest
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

    operationPreparationCompleted = Signal(object, int, bool)
    retryCheckoutRebuildRequested = Signal(object, int)

    def __init__(
        self,
        app_state: AppState,
    ) -> None:
        super().__init__()
        self._app_state = app_state
        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)
        status_area = QWidget(self.statusBar())
        status_layout = QHBoxLayout(status_area)
        status_layout.setContentsMargins(0, 0, 0, 0)
        self._inference_spinner = BusyIndicator(status_area)
        self._inference_spinner.setAccessibleName("Background work in progress")
        self._inference_spinner.setToolTip("Inference work in progress")
        self._inference_activity = QLabel(status_area)
        self._inference_activity.setTextFormat(Qt.TextFormat.PlainText)
        self._inference_activity.setMinimumWidth(0)
        self._inference_activity.hide()
        self._media_activity = QLabel(status_area)
        self._media_activity.setTextFormat(Qt.TextFormat.PlainText)
        self._media_activity.hide()
        self._media_loading = False
        self._status_message = QLabel(status_area)
        self._status_message.setTextFormat(Qt.TextFormat.PlainText)
        self._status_message.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        status_layout.addWidget(self._inference_spinner)
        status_layout.addWidget(self._inference_activity)
        status_layout.addWidget(self._media_activity)
        status_layout.addWidget(self._status_message, 1)
        self.statusBar().insertPermanentWidget(0, status_area, 1)
        self.statusBar().messageChanged.connect(self._status_message.setText)
        # ensure proper application display name
        self.setWindowTitle(self._app_state.display_name)
        self._wired = False
        self._services: AppServices | None = None
        self._import_wizard: ImportWizard | None = None
        self._annotation_workflow_controller: AnnotationWorkflowController | None = None
        self._annotation_view_key_filter: AnnotationViewKeyFilter | None = None
        self._operation_generation = 0
        self._revision_operation_project: Project | None = None
        self._revision_operation_locked = False
        self._annotation_save_failure_project: Project | None = None
        self._annotation_save_failure_owns_lock = False
        self._annotation_save_close_pending = False
        self._locked_widgets: list[tuple[QWidget, bool]] = []
        self._locked_actions: list[tuple[QAction, bool]] = []
        self._annotation_delete_shortcuts: list[QShortcut] = []
        self._read_only_indicator = QFrame(self.ui.centralwidget)
        self._read_only_indicator.setObjectName("projectReadOnlyIndicator")
        self._read_only_indicator.setStyleSheet(
            "QFrame#projectReadOnlyIndicator { background-color: #ffe08a; "
            "border-radius: 4px; } "
            "QLabel { color: #332600; } "
            "QPushButton#upgradeProjectButton { background-color: #332600; "
            "color: #ffe08a; border: none; border-radius: 4px; "
            "padding: 6px 14px; font-weight: bold; } "
            "QPushButton#upgradeProjectButton:hover { background-color: #4d3a00; } "
            "QPushButton#upgradeProjectButton:pressed { background-color: #1f1700; } "
            "QPushButton#upgradeProjectButton:disabled { background-color: #8c7a4d; "
            "color: #f2e2b3; }"
        )
        banner_layout = QHBoxLayout(self._read_only_indicator)
        banner_layout.setContentsMargins(12, 10, 12, 10)
        self._read_only_label = QLabel(self._read_only_indicator)
        self._read_only_label.setTextFormat(Qt.TextFormat.PlainText)
        self._read_only_label.setWordWrap(True)
        banner_font = self._read_only_label.font()
        banner_font.setBold(True)
        banner_font.setPointSizeF(banner_font.pointSizeF() + 2)
        self._read_only_label.setFont(banner_font)
        banner_layout.addWidget(self._read_only_label, 1)
        self._upgrade_project_button = QPushButton(
            "Update Project…", self._read_only_indicator
        )
        self._upgrade_project_button.setObjectName("upgradeProjectButton")
        self._upgrade_project_button.clicked.connect(self._on_upgrade_project_clicked)
        self._upgrade_project_button.hide()
        banner_layout.addWidget(self._upgrade_project_button)
        self._read_only_indicator.hide()
        self.ui.verticalLayout.insertWidget(0, self._read_only_indicator)

        self._annotation_view_controller = AnnotationViewController(
            self.ui.annotationView
        )
        self.ui.mediaDockWidget.media_list_view.deleteSelectedMedia.connect(
            self._on_delete_selected_media
        )
        self.ui.mediaDockWidget.media_list_view.selectedImageChanged.connect(
            self._on_media_list_selection_changed
        )
        self.ui.mediaDockWidget.media_list_view.unmappedMediaSelected.connect(
            self._handle_unmapped_media_selected
        )
        self.ui.mediaDockWidget.media_list_view.relinkSourceRequested.connect(
            self._relink_media_source
        )
        self.ui.mediaDockWidget.media_list_view.restoreDeletedMedia.connect(
            self._restore_deleted_media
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
        return self._app_state.project.operation_active

    @property
    def _project_operation_active(self) -> bool:
        return self._app_state.project.operation_active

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
        open_button = self.toolbar_controller.widgetForAction(self.ui.actionOpen)
        if not isinstance(open_button, QToolButton):
            raise RuntimeError("The Open toolbar action must have a tool button")
        open_button.setMenu(menu_open_recent)
        open_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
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
        self.ui.menuHelp.addAction(self.action_about)
        # Edit menu
        self.ui.actionUndo.triggered.connect(self._undo)
        self.ui.actionRedo.triggered.connect(self._redo)

        # Update enabled states based on undo stack and project access.
        self._require_services().undo_manager.undo_stack.canUndoChanged.connect(
            self._update_undo_action
        )
        self._require_services().undo_manager.undo_stack.canRedoChanged.connect(
            self._update_redo_action
        )

        # View menu
        # wired in .ui file

    @Slot()
    def _undo(self) -> None:
        self._run_undo_redo(redo=False)

    @Slot()
    def _redo(self) -> None:
        self._run_undo_redo(redo=True)

    @Slot(bool)
    def _update_undo_action(self, can_undo: bool) -> None:
        self.ui.actionUndo.setEnabled(can_undo and self._annotation_edits_allowed())

    @Slot(bool)
    def _update_redo_action(self, can_redo: bool) -> None:
        self.ui.actionRedo.setEnabled(can_redo and self._annotation_edits_allowed())

    def _run_undo_redo(self, *, redo: bool) -> None:
        if not self._annotation_edits_allowed():
            return
        manager = self._require_services().undo_manager
        media_id = self._app_state.selected_annotation_media_id()
        image_path = self._app_state.selection.selected_image_path
        try:
            if redo:
                manager.redo(selected_media_id=media_id, selected_image_path=image_path)
            else:
                manager.undo(selected_media_id=media_id, selected_image_path=image_path)
        except AnnotationImageMismatchError as exc:
            QMessageBox.information(self, "Select Image", str(exc))
        except ClassCommandError as exc:
            QMessageBox.warning(
                self,
                "Class Save Failed",
                f"{exc}\n\nUndo history was cleared because the change failed.",
            )
        except TagCommandError as exc:
            QMessageBox.warning(
                self,
                "Tag Save Failed",
                f"{exc}\n\nUndo history was cleared because the change failed.",
            )

    def _map_classes_to_palette(self) -> None:
        try:
            self.classes_dock_controller.map_classes_to_palette()
        except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Class Save Failed", str(exc))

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
                and self._app_state.project.current_project.write_block_reason is None
                and bool(self._app_state.project.classes)
            ),
            parent=self,
        )
        dialog.mapClassesToPaletteRequested.connect(self._map_classes_to_palette)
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
        if self._annotation_edits_allowed():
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
            self._annotation_delete_shortcuts.extend(
                (delete_shortcut, backspace_shortcut)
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
        self._require_services().project_controller.projectSaveRequested.connect(
            self._prepare_project_save
        )
        oxen = self.ui.mediaDockWidget.oxen_controller
        oxen.branchChanged.connect(lambda: oxen._start_checkout(None))
        oxen.checkoutRequested.connect(oxen._start_checkout)
        oxen.createBranchRequested.connect(oxen._start_branch_creation)
        oxen.commitRequested.connect(oxen._start_commit)
        oxen.operationPreparationRequested.connect(self._prepare_oxen_operation)
        self.operationPreparationCompleted.connect(oxen._operation_prepared)
        oxen.operationActiveRequested.connect(self._set_oxen_operation_active)
        oxen.checkoutCompleted.connect(self._checkout_finished)
        oxen.statusMessageRequested.connect(self.statusBar().showMessage)
        self.retryCheckoutRebuildRequested.connect(oxen._retry_checkout_rebuild)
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
        self._app_state.project.operationActiveChanged.connect(
            self._apply_project_operation_state
        )
        self._wired = True
        if self._app_state.project.operation_active:
            self._apply_project_operation_state(True)
        self._refresh_project_access_ui()

    def bind_and_wire(self, services: AppServices) -> None:
        self._services = services
        from visverity.sam.sam_manager import SAMManager

        if isinstance(services.sam_manager, SAMManager):
            self.sam_dock_controller.set_model_manager(services.sam_manager)
            services.sam_manager.loadingChanged.connect(self._update_inference_activity)
        services.inference_service.activityChanged.connect(
            self._update_inference_activity
        )
        services.inference_service.activityDescriptionChanged.connect(
            self._update_inference_activity
        )
        self._update_inference_activity()
        self.ui.mediaDockWidget.bind_and_wire(
            services=services, app_state=self._app_state
        )
        media_list = self.ui.mediaDockWidget.media_list_view
        media_list.set_runtime_jobs(services.runtime_jobs)
        media_list.loadingChanged.connect(self._set_media_loading)
        media_list.loadFailed.connect(self._media_load_failed)
        media_filters = self.ui.mediaDockWidget.media_view_widget_controller
        media_filters.set_workspace_dataset_view(self._app_state.workspace_dataset_view)
        media_filters.set_project_state(self._app_state.project)
        media_filters.set_color_palette(self._app_state.viewport.color_palette)
        media_filters.set_undo_manager(services.undo_manager)
        self._app_state.viewport.colorPaletteChanged.connect(
            media_filters.set_color_palette
        )
        media_filters.filterNotice.connect(
            lambda message: self.statusBar().showMessage(message, 10000)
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
        self._wire_working_tree_monitor(services)
        self._annotation_workflow_controller = (
            self.create_annotation_workflow_controller(services)
        )
        self._wire_connections_with_runtime_dependencies()
        services.settings_controller.wire_display_settings_bindings(self._app_state)

    def _update_inference_activity(self, *_args: object) -> None:
        services = self._require_services()
        self._inference_spinner.set_busy(
            services.inference_service.active_work
            or services.sam_manager.is_loading()
            or self._media_loading
        )
        description = services.inference_service.activity_description
        if (
            services.sam_manager.is_loading()
            and not services.inference_service.running_inference
        ):
            description = ""
        self._inference_activity.setText(description)
        self._inference_activity.setVisible(bool(description))
        descriptions = [
            text for text in (description, self._media_activity.text()) if text
        ]
        self._inference_spinner.setToolTip(
            "; ".join(descriptions) or "Inference work in progress"
        )

    def _set_media_loading(self, loading: bool, message: str) -> None:
        self._media_loading = loading
        self._media_activity.setText(message if loading else "")
        self._media_activity.setVisible(loading)
        self._update_inference_activity()

    def _media_load_failed(self, message: str) -> None:
        self.statusBar().showMessage(f"Unable to load media: {message}", 10000)

    def _wire_working_tree_monitor(self, services: AppServices) -> None:
        monitor = services.working_tree_monitor
        # Undo, redo and every command push (annotation edits, image deletes) change project files.
        services.undo_manager.undo_stack.indexChanged.connect(
            lambda _index: monitor.notify()
        )
        self._app_state.workspace_dataset_view.writeCompleted.connect(monitor.notify)
        self._app_state.project.classesChanged.connect(
            lambda _classes: monitor.notify()
        )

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
        return not self._annotation_save_close_pending

    @Slot(object)
    def _prepare_project_save(self, request: ProjectSaveRequest) -> None:
        request.approved = (
            self._app_state.project.current_project is request.project
            and self._confirm_close_with_unsaved_changes()
            and self._app_state.project.current_project is request.project
            and not self._app_state.project.operation_active
        )

    @Slot(object, str)
    def _annotation_load_failed(self, project: Project, error: str) -> None:
        if self._app_state.project.current_project is not project:
            return
        self._refresh_project_access_ui()

        def clear_history() -> None:
            if self._app_state.project.current_project is project:
                self._require_services().undo_manager.clear()

        QMessageBox.critical(
            self,
            "Unable to Load Annotations",
            f"{error}\n\nEditing is disabled. Repair or restore the annotation file, "
            "then reopen the project.",
        )
        QTimer.singleShot(0, clear_history)

    @Slot(object)
    def _annotation_save_failure_started(self, project: Project | None) -> None:
        if project is None or self._app_state.project.current_project is not project:
            return
        self._annotation_save_failure_project = project
        self._annotation_save_failure_owns_lock = not self._project_operation_active
        if self._annotation_save_failure_owns_lock:
            self._app_state.project.operation_active = True

    @Slot(object)
    def _annotation_save_failure_resolved(self, project: Project | None) -> None:
        if project is not self._annotation_save_failure_project:
            return
        self._annotation_save_failure_project = None
        if self._annotation_save_failure_owns_lock:
            self._annotation_save_failure_owns_lock = False
            self._app_state.project.operation_active = False

    @Slot(object)
    def _annotation_save_close_requested(self, project: Project | None) -> None:
        if project is None or self._app_state.project.current_project is not project:
            self._annotation_save_failure_resolved(project)
            return
        project.set_access_mode(
            ProjectAccessMode.BLOCKED,
            reason="The project is closing after an annotation save failure.",
        )
        self._annotation_save_close_pending = True
        QTimer.singleShot(0, self._close_after_annotation_save_failure)

    def _close_after_annotation_save_failure(self) -> None:
        project = self._annotation_save_failure_project
        self._annotation_save_close_pending = False
        self._annotation_save_failure_resolved(project)
        if project is None or self._app_state.project.current_project is not project:
            return
        try:
            self._require_services().project_controller.close_active_project()
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Unable to Close Project",
                f"The project remains read-only because it could not be closed:\n{exc}",
            )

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
        controller.saveFailureStarted.connect(self._annotation_save_failure_started)
        controller.saveFailureResolved.connect(self._annotation_save_failure_resolved)
        controller.saveFailureCloseRequested.connect(
            self._annotation_save_close_requested
        )
        controller.annotationLoadFailed.connect(self._annotation_load_failed)
        controller.imageLoadFinished.connect(
            self.ui.mediaDockWidget.media_list_view.record_image_load_result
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
        if self._wired:
            self.ui.annotationsDockController.reset_archived_annotations()
        if project is not None:
            self.classes_dock_controller.set_classes_in_state(
                project.load_classes(), persist=False
            )
            self.annotations_tableview_controller.clear()
        else:
            self.classes_dock_controller.set_classes_in_state([], persist=False)
            self.annotations_tableview_controller.clear()
            self.ui.mediaDockWidget.media_view_widget_controller.clear()
        self.ui.mediaDockWidget.media_view_widget_controller.set_project(project)
        self._refresh_project_access_ui()

    def _on_upgrade_project_clicked(self) -> None:
        try:
            self._require_services().project_controller.upgrade_active_project()
        except RuntimeError as exc:
            QMessageBox.information(self, "Update Project", str(exc))

    def _annotation_edits_allowed(self) -> bool:
        project = self._app_state.project.current_project
        return not self._project_operation_active and (
            project is None or project.write_block_reason is None
        )

    def _refresh_project_access_ui(self) -> None:
        """Sync the read-only indicator and editing controls with project access.

        Called after wiring, when the active project changes, and when a project
        operation starts or ends. Call explicitly after changing the active
        project's access mode in place.
        """
        project = self._app_state.project.current_project
        reason = project.write_block_reason if project is not None else None
        editable = self._annotation_edits_allowed()
        if project is not None and reason is not None:
            title = (
                "Editing blocked"
                if project.access_mode is ProjectAccessMode.BLOCKED
                else "Read-only"
            )
            self._read_only_label.setText(f"🔒 {title}: {reason}")
            self._read_only_indicator.setAccessibleName(title)
            self._read_only_indicator.setAccessibleDescription(reason)
        self._read_only_indicator.setVisible(reason is not None)
        self._read_only_indicator.setToolTip(reason or "")
        upgrade_available = (
            project is not None
            and project.access_mode is ProjectAccessMode.UPGRADE_REQUIRED
        )
        self._upgrade_project_button.setVisible(upgrade_available)
        self._upgrade_project_button.setEnabled(
            upgrade_available and not self._app_state.project.operation_active
        )

        if reason is not None and self._app_state.tool.current_tool_mode not in {
            "pan_zoom",
            "select",
        }:
            self.ui.actionModePan.setChecked(True)
            self.toolbar_controller.select_tool("pan_zoom")
            self._app_state.tool.current_tool_mode = "pan_zoom"

        self.ui.actionModeSelect.setEnabled(True)
        for action in (
            self.ui.actionModeBBox,
            self.ui.actionModeKeyPoint,
            self.ui.actionModePolygon,
            self.ui.actionModeBrush,
            self.ui.actionModeEraser,
            self.ui.actionModeSAM,
        ):
            action.setEnabled(editable)
        self.ui.actionImport.setEnabled(editable)
        for shortcut in self._annotation_delete_shortcuts:
            shortcut.setEnabled(editable)
        accept = self.sam_dock_controller.accept_push_button
        if accept is not None:
            accept.setEnabled(editable)
        self.ui.annotationsDockController.refresh_editability()
        self.classes_dock_controller.refresh_editability()
        self.ui.mediaDockWidget.media_view_widget_controller.tags_controller.refresh_editability()

        services = self._require_services()
        view_controller = self.annotation_view_controller
        if view_controller.geometry_editable != editable:
            view_controller.set_geometry_editable(editable)
            services.annotation_sync.refresh_annotation_visibility()

        stack = services.undo_manager.undo_stack
        self.ui.actionUndo.setEnabled(editable and stack.canUndo())
        self.ui.actionRedo.setEnabled(editable and stack.canRedo())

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

        if self._annotation_save_close_pending:
            return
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

    @Slot(bool)
    def _apply_project_operation_state(self, active: bool) -> None:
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
        if self._wired:
            self._refresh_project_access_ui()

    @Slot(object, int, str)
    def _prepare_oxen_operation(
        self, project: Project, generation: int, title: str
    ) -> None:
        if (
            self._project_operation_active
            or self._app_state.project.current_project is not project
        ):
            self.operationPreparationCompleted.emit(project, generation, False)
            return
        try:
            self.annotation_view_controller.flush_brush_session()
        except Exception as exc:
            QMessageBox.warning(self, title, f"Unable to finish editing:\n{exc}")
            self.operationPreparationCompleted.emit(project, generation, False)
            return
        if (
            self._project_operation_active
            or self._annotation_save_close_pending
            or self._app_state.project.current_project is not project
        ):
            self.operationPreparationCompleted.emit(project, generation, False)
            return
        self._require_services().ui_state.image_update_generation += 1
        self._operation_generation = generation
        self._revision_operation_project = project
        self._revision_operation_locked = True
        self._app_state.project.operation_active = True
        self.operationPreparationCompleted.emit(project, generation, True)

    @Slot(object, int, bool)
    def _set_oxen_operation_active(
        self, project: Project, generation: int, active: bool
    ) -> None:
        if (
            generation != self._operation_generation
            or project is not self._revision_operation_project
            or active == self._revision_operation_locked
        ):
            return
        if active and self._project_operation_active:
            return
        self._revision_operation_locked = active
        self._app_state.project.operation_active = active

    @Slot(object, int)
    def _checkout_finished(self, project: Project, generation: int) -> None:
        if (
            generation != self._operation_generation
            or project is not self._revision_operation_project
            or not self._revision_operation_locked
        ):
            return
        self._set_oxen_operation_active(project, generation, False)
        if self._app_state.project.current_project is not project:
            return
        try:
            self._reload_after_branch_change()
            self.statusBar().showMessage(
                "Project index rebuilt and views refreshed.", 7000
            )
        except Exception as exc:
            project.set_access_mode(
                ProjectAccessMode.BLOCKED,
                reason="The revision or project views need recovery.",
            )
            self._set_oxen_operation_active(project, generation, True)
            self._show_view_reload_recovery(
                project,
                generation,
                f"The revision changed, but the views could not be reloaded:\n{exc}",
            )

    def _show_view_reload_recovery(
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
            self.retryCheckoutRebuildRequested.emit(project, generation)
        else:
            self._set_oxen_operation_active(project, generation, False)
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
        self.classes_dock_controller.set_classes_in_state(
            project.load_classes(), persist=False
        )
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

    def _on_media_list_selection_changed(self, path: Path | None) -> None:
        selection = self._app_state.selection
        current = self.ui.mediaDockWidget.media_list_view.currentIndex()
        media_id = current.data(MEDIA_ID_ROLE) if current.isValid() else None
        self._media_selection_id = media_id if isinstance(media_id, int) else None
        if path is not None and path == selection.selected_image_path:
            self._handle_selected_image_path_changed(
                path, media_id=self._media_selection_id
            )
            self._media_selection_id = None
            return
        if path is None and selection.selected_image_path is None:
            try:
                if self._annotation_workflow_controller is not None:
                    self._handle_selected_image_path_changed(None)
            finally:
                self._media_selection_id = None
        else:
            try:
                selection.selected_image_path = path
            finally:
                self._media_selection_id = None

    def _handle_unmapped_media_selected(self, media_id: int) -> None:
        if self._annotation_workflow_controller is None:
            return
        self._handle_selected_image_path_changed(None, unmapped_media_id=media_id)

    def _handle_selected_image_path_changed(
        self,
        image_path: Path | None,
        *,
        unmapped_media_id: int | None = None,
        media_id: int | None = None,
    ) -> None:
        if image_path is not None and getattr(self, "_project_operation_active", False):
            return
        services = self._require_services()
        if media_id is None and image_path is not None:
            media_id = getattr(self, "_media_selection_id", None)
        selected_project = (
            self._app_state.project.current_project
            if unmapped_media_id is not None
            else None
        )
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
            if unmapped_media_id is not None and (
                self._app_state.project.current_project is not selected_project
                or not self.ui.mediaDockWidget.media_list_view.is_unmapped_media_selected(
                    unmapped_media_id
                )
            ):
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
                if self._annotation_save_close_pending:
                    return

                _logger.debug(
                    "_apply_selected_image_update calling workflow controller update_selected_image"
                )
                self.annotation_workflow_controller.update_selected_image(
                    selected_path,
                    media_id=media_id,
                    refresh_annotation_visibility=services.annotation_sync.refresh_annotation_visibility,
                    queue_render_cache_rebuild=services.annotation_sync.queue_annotation_render_cache_rebuild,
                )
                if unmapped_media_id is not None:
                    self.annotation_view_controller.show_unavailable_image(
                        "Image source is not mapped on this machine.\n"
                        "Right-click the image in the media browser to relink."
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
        project = self._app_state.project.current_project
        if project is not None and project.write_block_reason is not None:
            self.statusBar().showMessage(
                f"Cannot import: {project.write_block_reason}", 5000
            )
            return
        self._require_import_wizard().run_import_wizard()

    def _handle_import_failure(self, message: str) -> None:
        QMessageBox.critical(self, "Import", message)

    def _handle_import_payload(self, payload: dict[str, Any]) -> None:
        project = self._app_state.project.current_project
        if project is None or (
            payload.get("project_path")
            and Path(payload["project_path"]) != project.path
        ):
            return
        import_type = payload.get("import_type")
        if import_type not in {"raw_images", "coco"}:
            return
        if payload.get("canceled"):
            self.statusBar().showMessage("Import canceled.", 12000)
            return

        if import_type == "coco":
            imported_classes = payload.get("classes", [])
            if isinstance(imported_classes, list):
                self.classes_dock_controller.set_classes_in_state(
                    [item for item in imported_classes if isinstance(item, dict)]
                )

        counts = payload.get("counts", {})
        total_media = int(payload.get("total_media", 0))
        imported_count = int(payload.get("imported_count", 0))
        copied_count = int(payload.get("copied_count", 0))

        if import_type == "coco":
            processed = (
                f"Processed COCO images: {imported_count} "
                f"({imported_count - copied_count} linked, {copied_count} copied, "
                f"{int(payload.get('missing_count', 0))} missing)."
            )
        else:
            processed = (
                f"Processed {imported_count} images "
                f"({imported_count - copied_count} linked, {copied_count} copied)."
            )
        self.statusBar().showMessage(
            (
                f"Import complete. {processed} "
                f"Total media: {total_media}, Unstarted: {counts.get('unstarted', 0)}, "
                f"Done: {counts.get('done', 0)}"
            ),
            12000,
        )

        self.ui.mediaDockWidget.media_view_widget_controller.set_project(project)
        self._require_services().annotation_sync.refresh_annotation_visibility()

    @Slot(int)
    def _relink_media_source(self, media_id: int) -> None:
        project = self._app_state.project.current_project
        if project is None or self._project_operation_active:
            return
        try:
            index = project.get_index()
            try:
                record = index.get_media(media_id)
            finally:
                index.close()
            if record is None or not record.is_linked:
                raise ValueError("The selected image is not active linked media.")
            import_id = media_import_uuid(record)
            relative = linked_source_relative_path(record)
            roots = MediaRoots(project.uuid).load()
            old_root = roots.get(import_id)
            source_name = (
                relative.parts[0]
                if not is_namespaced_import(record) and len(relative.parts) > 1
                else None
            )
            old_folder = (
                old_root / source_name
                if old_root is not None
                and source_name is not None
                and import_id not in roots.prefixes
                else old_root
            )
            initial = (
                old_folder
                if old_folder is not None and old_folder.is_dir()
                else Path.home()
            )
            selected = QFileDialog.getExistingDirectory(
                self,
                "Select Images Folder",
                str(initial),
                QFileDialog.Option.ShowDirsOnly,
            )
            if not selected:
                return
            folder = Path(selected)
            root = folder
            candidate = root / (
                Path(*relative.parts[1:]) if source_name is not None else relative
            )
            if (
                not folder.is_absolute()
                or not folder.is_dir()
                or not candidate.is_file()
            ):
                raise ValueError(
                    "Select the original image source folder. "
                    f"The expected image was not found:\n{candidate}"
                )
            if (
                QMessageBox.question(
                    self,
                    "Relink Image Source",
                    "Relink images from this import?\n\n"
                    f"Relink all images from original import to:\n\n{folder}",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
            if (
                self._app_state.project.current_project is not project
                or self._project_operation_active
                or not self._confirm_close_with_unsaved_changes()
            ):
                return
            if (
                self._app_state.project.current_project is not project
                or self._project_operation_active
            ):
                return
            relinked_id, changed = project.relink_media_source(
                media_id, root, expected_root=old_root, expected_roots=roots
            )
        except (MediaRootMappingChanged, MediaRootMappingUncertain) as exc:
            _logger.exception("Media source mapping changed or is uncertain")
            self._block_after_relink_failure(
                project, "The media source mapping changed or could not be verified."
            )
            QMessageBox.warning(
                self, "Relink Image Source", f"{exc}\n\nReopen the project."
            )
            return
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            _logger.exception("Could not relink image source")
            QMessageBox.warning(self, "Relink Image Source", str(exc))
            return

        if changed:
            self._require_services().undo_manager.clear()
        try:
            self.ui.mediaDockWidget.media_list_view.refresh_linked_source(relinked_id)
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            _logger.exception("Could not refresh relinked media")
            self._block_after_relink_failure(
                project, "The relinked media list could not be refreshed."
            )
            QMessageBox.warning(
                self,
                "Relink Image Source",
                f"The source was relinked, but the media list could not be refreshed. "
                f"Reopen the project to refresh it.\n\n{exc}",
            )
            return
        self.statusBar().showMessage("Image source relinked on this machine.", 8000)

    def _block_after_relink_failure(self, project: Project, reason: str) -> None:
        self._require_services().undo_manager.clear()
        self._app_state.selection.selected_image_path = None
        project.set_access_mode(
            ProjectAccessMode.BLOCKED, reason=f"{reason} Reopen the project."
        )
        self._refresh_project_access_ui()

    def _on_delete_selected_media(self, media_id: int) -> None:
        index = self.ui.mediaDockWidget.media_list_view.currentIndex()
        path = index.data(IMAGE_PATH_ROLE)
        if isinstance(path, str) or path is None:
            self.on_deleteSelectedImage(path, media_id=media_id)

    def on_deleteSelectedImage(
        self, path: str | None, *, media_id: int | None = None
    ) -> None:
        project = self._app_state.project.current_project
        if project is None:
            return
        if project.write_block_reason is not None:
            self.statusBar().showMessage(
                f"Cannot delete media: {project.write_block_reason}", 5000
            )
            return

        if path is None and media_id is None:
            raise ValueError("A media ID or image path is required.")
        deleted_path = Path(path) if path is not None else None

        def _normalized(candidate: Path) -> Path:
            try:
                return candidate.resolve()
            except OSError:
                return candidate

        def _refresh_after_delete(phase: str, recreated_annotations: bool) -> None:
            if recreated_annotations:
                self._warn_missing_restored_annotations()
            view = self.ui.mediaDockWidget.media_list_view
            if view.show_deleted:
                view.refresh()
                return
            if phase == "redo":
                if media_id is not None:
                    changed_selection = view.remove_media_id(media_id)
                else:
                    assert path is not None
                    changed_selection = view.remove_image_path(path)
                selected_image_path = self._app_state.selection.selected_image_path
                if (
                    not changed_selection
                    and media_id is None
                    and deleted_path is not None
                    and selected_image_path is not None
                    and _normalized(selected_image_path) == _normalized(deleted_path)
                ):
                    self._app_state.selection.selected_image_path = None
                    changed_selection = True

                if changed_selection:
                    self._app_state.selection.selected_annotation_keys = []
                    self._app_state.project.selected_image_annotations = []
                return

            if media_id is not None:
                view.restore_media_id(media_id)
            else:
                assert path is not None
                view.restore_image_path(path)

        command = DeleteProjectImageCommand(
            project=project,
            image_path=path,
            media_id=media_id,
            on_after_apply=_refresh_after_delete,
        )
        self._require_services().undo_manager.push_command(command)

    def _restore_deleted_media(self, media_id: int) -> None:
        project = self._app_state.project.current_project
        if project is None:
            return
        if project.write_block_reason is not None:
            self.statusBar().showMessage(
                f"Cannot restore media: {project.write_block_reason}", 5000
            )
            return

        def _refresh_after_restore(recreated_annotations: bool) -> None:
            self.ui.mediaDockWidget.media_list_view.refresh()
            if recreated_annotations:
                self._warn_missing_restored_annotations()

        command = RestoreProjectImageCommand(
            project=project,
            media_id=media_id,
            on_after_apply=_refresh_after_restore,
        )
        try:
            self._require_services().undo_manager.push_command(command)
        except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
            QMessageBox.critical(self, "Restore image", str(exc))
            return

    def _warn_missing_restored_annotations(self) -> None:
        QMessageBox.warning(
            self,
            "Restore image",
            "The annotation file was missing. An empty file was created; "
            "any previous annotations could not be recovered.",
        )
