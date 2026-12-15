from __future__ import annotations

from PySide6.QtWidgets import QDockWidget, QWidget

from visverity.services.app_services import AppServices
from visverity.state.app_state import AppState
from visverity.ui.main_window.class_controller import ClassController
from visverity.ui.main_window.view_controllers.classes_tableview_controller import (
    ClassesTableViewController,
)


class ClassesDockController(QDockWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._class_controller: ClassController | None = None
        self._classes_tableview_controller: ClassesTableViewController | None = None

    def bind_and_wire(self, app_state: AppState, services: AppServices) -> None:
        if self._class_controller is not None:
            self._class_controller.set_services(services)
            return

        classes_tableview_controller = self.findChild(
            ClassesTableViewController,
            "classesTableViewController",
        )
        if classes_tableview_controller is None:
            raise RuntimeError("Could not find 'classesTableViewController' in the UI.")

        self._classes_tableview_controller = classes_tableview_controller
        self._class_controller = ClassController(
            window=self,
            app_state=app_state,
            app_services=services,
            class_tableview_controller=classes_tableview_controller,
        )

    def selected_class_id(self) -> int | None:
        tableview_controller = self._classes_tableview_controller
        if tableview_controller is None:
            raise RuntimeError("Classes dock controller has not been wired")
        return tableview_controller.selected_assignable_class_id()

    def set_classes_in_state(
        self, classes: list[dict[str, object]], *, persist: bool = True
    ) -> None:
        class_controller = self._class_controller
        if class_controller is None:
            raise RuntimeError("Classes dock controller has not been wired")
        class_controller.set_classes_in_state(classes, persist=persist)

    def map_classes_to_palette(self) -> None:
        class_controller = self._class_controller
        if class_controller is None:
            raise RuntimeError("Classes dock controller has not been wired")
        class_controller.map_classes_to_palette()

    def refresh_editability(self) -> None:
        """Update class controls for the active project's access mode.

        Called by the main window's access UI refresh after wiring, project
        changes, and project operation state changes. The main window must
        also refresh its access UI after an in-place access mode change.
        """
        class_controller = self._class_controller
        if class_controller is None:
            raise RuntimeError("Classes dock controller has not been wired")
        class_controller.refresh_editability()
