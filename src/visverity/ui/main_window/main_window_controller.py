from __future__ import annotations
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QMainWindow, QMessageBox

from visverity.annotation.category_controller import CategoryController
from visverity.annotation.shared.annotation_view_controller import AnnotationViewController
from visverity.importers.import_wizard import ImportWizard
from visverity.projects.project import Project
from visverity.state.app_state import AppState
from visverity.ui.main_window.category_hotkeys.category_hotkeys_wiring import (
    refresh_category_hotkeys as refresh_category_hotkeys_for_window,
)
from visverity.ui.main_window.main_window import Ui_MainWindow
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import AnnotationTableViewController
from visverity.ui.main_window.view_controllers.category_tableview_controller import CategoryTableViewController

if TYPE_CHECKING:
    from visverity.services.app_services import AppServices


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
        self._wired = False
        self._services: AppServices | None = None
        self._import_wizard: ImportWizard | None = None

        self._category_controller = CategoryController(
            window=self,
            app_state=app_state,
            app_services=self._services,  # type: ignore
            category_tableview_controller=self.ui.categoriesTableViewController,
        )
        self._category_controller.bind_buttons(
            add_button=self.ui.addCategoryButton,
            remove_button=self.ui.removeCategoryButton,
            change_annotation_category_button=self.ui.changeAnnotationCategoryButton
        )
        
        self._annotation_view_controller = AnnotationViewController(self.ui.annotationView)

        self.ui.actionImport.triggered.connect(self.show_import_wizard_dialog)
        
        
        self.ui.mediaListViewController.deleteSelectedImage.connect(self.on_deleteSelectedImage)

    @property
    def annotation_view_controller(self) -> AnnotationViewController:
        return self._annotation_view_controller

    @property
    def category_controller(self) -> CategoryController:
        return self._category_controller

    @property
    def categories_tableview_controller(self) -> CategoryTableViewController:
        return self.ui.categoriesTableViewController

    @property
    def annotations_tableview_controller(self) -> AnnotationTableViewController:
        return self.ui.annotationsTableViewController


    @property
    def is_wired(self) -> bool:
        return self._wired

    def _wire_connections_with_runtime_dependencies(self) -> None:
        """Mark the controller as wired.

        This method is intentionally idempotent so repeated composition-root
        calls are safe during staged refactors.
        """
        # set up wiring for async services runtime
        # AnnotationSyncService line 60


        # connect annotation visibility checkbox to annotation sync service
        self.ui.annotationsTableViewController.annotation_table_model.annotationVisibilityChanged.connect(
            self._require_services().annotation_sync.set_annotation_visibility
        )
        # connect annotation selection in annotation table view to annotation sync for highlithing
        self.ui.annotationsTableViewController.selectedAnnotationChanged.connect(
            self._handle_selected_annotation_changed
        )
        self._app_state.selection.selectedImagePathChanged.connect(
            self._handle_selected_image_path_changed
        )
        
        self._require_services().project_controller.activeProjectChanged.connect(
            self._handle_active_project_changed
        )
        self._wired = True

    def inject_runtime_dependencies(self, services: AppServices) -> None:
        self._services = services
        self._category_controller.set_services(services)
        self._import_wizard = ImportWizard(
            window=self,
            job_registry=services.job_registry,
        )
        self._import_wizard.importCompleted.connect(self._handle_import_payload)
        self._import_wizard.importFailed.connect(self._handle_import_failure)
        self._wire_connections_with_runtime_dependencies()

    def _require_services(self) -> AppServices:
        services = self._services
        if services is None:
            raise RuntimeError("MainWindowController services are not initialized")
        return services

    def _debug_trace(self, message: str) -> None:
        services = self._services
        if services is not None:
            services.debug_trace(message)

    def refresh_category_hotkeys(self) -> None:
        refresh_category_hotkeys_for_window(self)
    
    def _handle_active_project_changed(self, project: Project | None) -> None:
        if project is not None:
            self.category_controller.set_categories_in_state(project.categories)
            self.annotations_tableview_controller.clear()
        else:
            self.category_controller.set_categories_in_state([])
            self.annotations_tableview_controller.clear()
            self.ui.mediaListViewController.clear()
        self.ui.mediaListViewController.set_project(project)
        self.refresh_category_hotkeys()

    def on_overlay_annotation_clicked(
        self,
        annotation_key: str | None,
        modifiers: Qt.KeyboardModifier,
    ) -> None:
        services = self._require_services()
        services.debug_trace(
            f"_on_overlay_annotation_clicked key={annotation_key!s} modifiers={modifiers!s}"
        )
        self.annotations_tableview_controller.apply_click_selection(annotation_key, modifiers)
        services.debug_trace("_on_overlay_annotation_clicked apply_click_selection done")

    def _handle_selected_annotation_changed(self, annotation_key: str | None) -> None:
        self._debug_trace(
            "_on_annotation_selected start "
            f"previous={self._app_state.selection.selected_annotation_key!s} incoming={annotation_key!s}"
        )
        previous_key = self._app_state.selection.selected_annotation_key
        if previous_key == annotation_key:
            self._debug_trace("_on_annotation_selected no-op (selection unchanged)")
            self._debug_trace("_on_annotation_selected end")
            return

        
        if (
            self._app_state.tool.current_tool_mode == "brush"
            and self.annotation_view_controller.is_brush_drag_active()
        ):
            self._debug_trace("_on_annotation_selected skipping brush flush during active brush drag")
        else:
            self._debug_trace("_on_annotation_selected flushing brush session due to selection change")
            self.annotation_view_controller.flush_brush_session()

        self._app_state.selection.selected_annotation_key = annotation_key
        self._services.annotation_sync.refresh_annotation_visibility()
        self._debug_trace(
            "_on_annotation_selected applied state "
            f"selected_annotation={self._app_state.selection.selected_annotation_key!s}"
        )

        if (
            self.annotation_view_controller is not None
            and self._app_state.tool.current_tool_mode == "brush"
        ):
            self._debug_trace("_on_annotation_selected preparing brush session")
            self.annotation_view_controller.prepare_brush_session(annotation_key)

        self._debug_trace("_on_annotation_selected end")

    def _handle_selected_image_path_changed(self, image_path: Path | None) -> None:
        services = self._require_services()
        services.debug_trace(
            f"_update_selected_image requested image_path={image_path!s} "
            f"prev_selected={self._app_state.selection.selected_image_path!s}"
        )
        generation = services.ui_state.image_update_generation + 1
        services.ui_state.image_update_generation = generation
        services.debug_trace(f"_update_selected_image queued generation={generation}")

        def _apply_selected_image_update(
            expected_generation: int = generation,
            selected_path: Path | None = image_path,
        ) -> None:
            current_generation = services.ui_state.image_update_generation
            if current_generation != expected_generation:
                services.debug_trace(
                    "_apply_selected_image_update skipped stale "
                    f"expected={expected_generation} current={current_generation}"
                )
                return

            services.debug_trace(
                "_apply_selected_image_update start "
                f"generation={expected_generation} selected_path={selected_path!s}"
            )
            services.debug_trace("_apply_selected_image_update flushing brush session")
            self.annotation_view_controller.flush_brush_session()

            services.debug_trace(
                "_apply_selected_image_update calling workflow controller update_selected_image"
            )
            services.annotation_workflow_controller.update_selected_image(
                selected_path,
                refresh_annotation_visibility=services.annotation_sync.refresh_annotation_visibility,
                queue_render_cache_rebuild=services.annotation_sync.queue_annotation_render_cache_rebuild,
            )
            services.debug_trace(
                "_apply_selected_image_update finished workflow controller update_selected_image"
            )

            services.debug_trace("_apply_selected_image_update clearing SAM prompts")
            services.sam_manager.clear_prompts()
            services.debug_trace("_apply_selected_image_update done")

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

    def _handle_import_payload(self, payload: dict[str, Any]) -> None:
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
        total_assets = int(payload.get("total_assets", 0))
        imported_count = int(payload.get("imported_count", 0))
        copied_count = int(payload.get("copied_count", 0))
        referenced_count = int(payload.get("referenced_count", 0))
        canceled = bool(payload.get("canceled", False))
        prefix = "Import canceled. " if canceled else "Import complete. "

        self.statusBar().showMessage(
            (
                f"{prefix}Processed {imported_count} images "
                f"({referenced_count} referenced, {copied_count} copied). "
                f"Total assets: {total_assets}, Unstarted: {counts.get('unstarted', 0)}, "
                f"Done: {counts.get('done', 0)}"
            ),
            12000,
        )

        self.ui.mediaListViewController.set_project(project)
        self._require_services().refresh_annotation_visibility()
    
    def _handle_coco_import_payload(self, payload: dict[str, Any]) -> None:
        project = self._app_state.project.current_project
        if project is None:
            return

        project.load_metadata()

        imported_categories = payload.get("categories", [])
        if isinstance(imported_categories, list):
            project.categories = [item for item in imported_categories if isinstance(item, dict)]
            self.category_controller.set_categories_in_state(project.categories)

        counts = payload.get("counts", {})
        total_assets = int(payload.get("total_assets", 0))
        imported_count = int(payload.get("imported_count", 0))
        copied_count = int(payload.get("copied_count", 0))
        referenced_count = int(payload.get("referenced_count", 0))
        missing_count = int(payload.get("missing_count", 0))
        canceled = bool(payload.get("canceled", False))
        prefix = "Import canceled. " if canceled else "Import complete. "

        self.statusBar().showMessage(
            (
                f"{prefix}Processed COCO images: {imported_count} "
                f"({referenced_count} referenced, {copied_count} copied, {missing_count} missing). "
                f"Total assets: {total_assets}, Unstarted: {counts.get('unstarted', 0)}, "
                f"Done: {counts.get('done', 0)}"
            ),
            12000,
        )

        self.ui.mediaListViewController.set_project(project)
        self._require_services().refresh_annotation_visibility()

    def on_deleteSelectedImage(self, path: str) -> None:
        """Handle the deletion of a selected image."""
        # Here you would implement the logic to delete the image from the project
        # For example, you might call a method on the project to remove the image
        print(f"Deleting image: {path}")
        # Example: self._app_state.project.remove_image(path)