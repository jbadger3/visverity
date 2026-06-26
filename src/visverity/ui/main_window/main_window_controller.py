from __future__ import annotations
from typing import Any

from PySide6.QtWidgets import QMainWindow

from visverity.importers.import_wizard import ImportWizard
from visverity.services.app_services import AppServices
from visverity.state.app_state import AppState
from visverity.ui.main_window.main_window import Ui_MainWindow
from visverity.ui.main_window.view_controllers.media_listview_controller import MediaListViewController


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

        self.ui.actionImport.triggered.connect(self.show_import_wizard_dialog)
        self.ui.mediaListViewController.deleteSelectedImage.connect(self.on_deleteSelectedImage)


    @property
    def is_wired(self) -> bool:
        return self._wired

    def wire(self) -> None:
        """Mark the controller as wired.

        This method is intentionally idempotent so repeated composition-root
        calls are safe during staged refactors.
        """
        self._wired = True

    def show_import_wizard_dialog(self) -> None:
        import_wizard = ImportWizard(window=self)
        import_wizard.importCompleted.connect(self._handle_import_payload)
        import_wizard.run_import_wizard()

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
        AppServices().annotation_visibility.refresh_annotation_visibility()
    
    def _handle_coco_import_payload(self, payload: dict[str, Any]) -> None:
        project = self._app_state.project.current_project
        if project is None:
            return

        project.load_metadata()

        imported_categories = payload.get("categories", [])
        if isinstance(imported_categories, list):
            project.categories = [item for item in imported_categories if isinstance(item, dict)]
            AppServices().categories.set_categories_in_state(project.categories)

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
        AppServices().annotation_visibility.refresh_annotation_visibility()

    def on_deleteSelectedImage(self, path: str) -> None:
        """Handle the deletion of a selected image."""
        # Here you would implement the logic to delete the image from the project
        # For example, you might call a method on the project to remove the image
        print(f"Deleting image: {path}")
        # Example: self._app_state.project.remove_image(path)