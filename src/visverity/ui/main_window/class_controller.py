from __future__ import annotations

from typing import Any, TYPE_CHECKING

from PySide6.QtWidgets import QInputDialog, QMessageBox, QPushButton, QWidget
from PySide6.QtCore import QObject

from visverity.annotation.shared.class_colors import normalize_class_color
from visverity.annotation.shared.class_helpers import class_id_value
from visverity.state.app_state import AppState
from visverity.services.undo.undo_commands import AddClassCommand, RemoveClassCommand
from visverity.ui.main_window.view_controllers.classes_tableview_controller import (
    ClassesTableViewController,
)

if TYPE_CHECKING:
    from visverity.services.app_services import AppServices


class ClassController(QObject):
    """Owns class state/view interactions for the classes panel."""

    def __init__(
        self,
        window: QWidget,
        app_state: AppState,
        app_services: AppServices | None = None,
        *,
        class_tableview_controller: ClassesTableViewController,
        add_class_button: QPushButton | None = None,
        remove_class_button: QPushButton | None = None,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._app_state = app_state
        self._app_services = app_services
        self._class_tableview_controller = class_tableview_controller
        self._add_class_button = add_class_button
        self._remove_class_button = remove_class_button
        self._class_writes_blocked = False

        self._wire()

    def _wire(self) -> None:
        self._wire_class_buttons()
        self._class_tableview_controller.classNameChanged.connect(
            self.on_class_name_changed
        )
        self._class_tableview_controller.classColorChanged.connect(
            self.on_class_color_changed
        )
        self._class_tableview_controller.classVisibilityChanged.connect(
            self.on_class_visibility_changed
        )
        self._class_tableview_controller.set_color_palette(
            self._app_state.viewport.color_palette
        )
        self._app_state.viewport.colorPaletteChanged.connect(
            self._class_tableview_controller.set_color_palette
        )

    def _wire_class_buttons(self) -> None:
        add_class_button = self._window.findChild(QPushButton, "addClassButton")
        if add_class_button is None:
            raise RuntimeError("addClassButton not found in main window UI")
        self._add_class_button = add_class_button
        remove_class_button = self._window.findChild(QPushButton, "removeClassButton")
        if remove_class_button is None:
            raise RuntimeError("removeClassButton not found in main window UI")
        self._remove_class_button = remove_class_button

        def _on_class_selection_changed(_selected: Any, _deselected: Any) -> None:
            self.update_remove_class_button_state()

        self._add_class_button.clicked.connect(self.add_class)

        self._remove_class_button.clicked.connect(self.remove_selected_class)

        classes_table = self._class_tableview_controller
        classes_table.selectionModel().selectionChanged.connect(
            _on_class_selection_changed
        )

        self.update_remove_class_button_state()

    def set_services(self, app_services: AppServices) -> None:
        self._app_services = app_services

    def _require_services(self) -> AppServices:
        app_services = self._app_services
        if app_services is None:
            raise RuntimeError("App services are not bound on ClassController")
        return app_services

    def _push_undo_command_or_raise(self, command: Any) -> None:
        self._require_services().undo_manager.push_command(command)

    def _refresh_annotation_visibility(self) -> None:
        self._require_services().annotation_sync.refresh_annotation_visibility()

    def set_class_writes_blocked(self, blocked: bool) -> None:
        self._class_writes_blocked = blocked
        self._require_services().undo_manager.set_class_blocked(blocked)

    def set_classes_in_state(
        self, classes: list[dict[str, Any]], *, persist: bool = True
    ) -> None:
        if persist and self._class_writes_blocked:
            return
        existing_visibility = self._app_state.project.class_visibility or {}
        existing_colors = self._app_state.project.class_colors or {}

        normalized_classes: list[dict[str, Any]] = []
        visibility: dict[int, bool] = {}
        colors: dict[int, str] = {}
        for class_def in classes:
            if not isinstance(class_def, dict):
                continue

            class_id = class_id_value(class_def)
            if class_id is None:
                continue

            normalized = dict(class_def)
            normalized["id"] = class_id
            color_hex = normalize_class_color(
                normalized.get("color", existing_colors.get(class_id)),
                class_id,
                self._app_state.viewport.color_palette,
            )
            normalized["color"] = color_hex
            normalized_classes.append(normalized)
            visibility[class_id] = existing_visibility.get(class_id, True)
            colors[class_id] = color_hex

        self._app_state.project.classes = normalized_classes
        self._app_state.project.class_visibility = visibility
        self._app_state.project.class_colors = colors

        project = self._app_state.project.current_project
        if persist and project is not None:
            project.save_classes(normalized_classes)

        self._class_tableview_controller.set_classes(
            normalized_classes,
            visibility,
            colors,
        )
        self.update_remove_class_button_state()
        self._refresh_annotation_visibility()

    def map_classes_to_palette(self) -> None:
        if self._class_writes_blocked:
            return
        project = self._app_state.project.current_project
        classes = self._app_state.project.classes or []
        if project is None or not classes:
            return

        palette_name = self._app_state.viewport.color_palette
        remapped_classes: list[dict[str, Any]] = []
        colors: dict[int, str] = {}
        for class_def in classes:
            if not isinstance(class_def, dict):
                continue
            class_id = class_id_value(class_def)
            if class_id is None:
                continue
            remapped = dict(class_def)
            remapped["color"] = normalize_class_color(None, class_id, palette_name)
            colors[class_id] = remapped["color"]
            remapped_classes.append(remapped)

        if (
            remapped_classes == classes
            and colors == self._app_state.project.class_colors
        ):
            return

        project.save_class_colors(colors)
        self._app_state.project.classes = remapped_classes
        self._app_state.project.class_colors = colors
        self._class_tableview_controller.update_class_colors(colors)
        self._require_services().annotation_sync.request_overlay_refresh()

    def on_class_visibility_changed(self, class_id: int, visible: bool) -> None:
        visibility = self._app_state.project.class_visibility or {}
        visibility[class_id] = visible
        self._app_state.project.class_visibility = visibility
        self._refresh_annotation_visibility()

    def on_class_color_changed(self, class_id: int, color_hex: str) -> None:
        if self._class_writes_blocked:
            self.set_classes_in_state(
                self._app_state.project.classes or [], persist=False
            )
            return
        color_map = self._app_state.project.class_colors or {}
        color_map[class_id] = color_hex
        self._app_state.project.class_colors = color_map

        classes = self._app_state.project.classes or []
        for class_def in classes:
            if class_id_value(class_def) == class_id:
                class_def["color"] = color_hex

        project = self._app_state.project.current_project
        if project is not None:
            for class_def in project.classes:
                if (
                    isinstance(class_def, dict)
                    and class_id_value(class_def) == class_id
                ):
                    class_def["id"] = class_id
                    class_def["color"] = color_hex
            project.save_classes(project.classes)
        self._refresh_annotation_visibility()

    def on_class_name_changed(self, class_id: int, name: str) -> None:
        if self._class_writes_blocked:
            self.set_classes_in_state(
                self._app_state.project.classes or [], persist=False
            )
            return
        classes = self._app_state.project.classes or []
        for class_def in classes:
            if class_id_value(class_def) == class_id:
                class_def["name"] = name

        project = self._app_state.project.current_project
        if project is not None:
            for class_def in project.classes:
                if (
                    isinstance(class_def, dict)
                    and class_id_value(class_def) == class_id
                ):
                    class_def["id"] = class_id
                    class_def["name"] = name
            project.save_classes(project.classes)
        self._refresh_annotation_visibility()

    def add_class(self) -> None:
        if self._class_writes_blocked:
            return
        project = self._app_state.project.current_project
        if project is None:
            QMessageBox.information(
                self._window, "Classes", "Open or create a project first."
            )
            return

        name, ok = QInputDialog.getText(self._window, "Add Class", "Class name:")
        if not ok:
            return

        clean_name = name.strip()
        classes = [
            dict(class_def)
            for class_def in (self._app_state.project.classes or [])
            if isinstance(class_def, dict)
        ]
        new_id = _next_class_id(classes)
        new_class = {
            "id": new_id,
            "name": clean_name if clean_name else f"Class {new_id}",
            "color": normalize_class_color(
                None, new_id, self._app_state.viewport.color_palette
            ),
        }

        command = AddClassCommand(
            self._app_state,
            new_class,
            self.set_classes_in_state,
        )
        self._push_undo_command_or_raise(command)

    def remove_selected_class(self) -> None:
        if self._class_writes_blocked:
            return
        project = self._app_state.project.current_project
        if project is None:
            QMessageBox.information(
                self._window, "Classes", "Open or create a project first."
            )
            return

        selected_id = self._class_tableview_controller.selected_class_id()
        if selected_id is None:
            QMessageBox.information(
                self._window, "Classes", "Select a class to remove."
            )
            return

        command = RemoveClassCommand(
            self._app_state,
            selected_id,
            self.set_classes_in_state,
        )
        self._push_undo_command_or_raise(command)

    def update_remove_class_button_state(self) -> None:
        if self._remove_class_button is None:
            return

        selected_id = self._class_tableview_controller.selected_class_id()
        self._remove_class_button.setEnabled(selected_id is not None)


def _next_class_id(classes: list[dict[str, Any]]) -> int:
    max_id = 0
    for class_def in classes:
        class_id = class_id_value(class_def)
        if class_id is None:
            continue
        max_id = max(max_id, class_id)
    return max_id + 1
