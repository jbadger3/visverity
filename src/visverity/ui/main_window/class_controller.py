from __future__ import annotations

import sqlite3
from typing import Any, TYPE_CHECKING

from PySide6.QtWidgets import QCheckBox, QInputDialog, QMessageBox, QPushButton, QWidget
from PySide6.QtCore import QObject

from visverity.annotation.shared.class_colors import normalize_class_color
from visverity.annotation.shared.class_helpers import class_id_value
from visverity.state.app_state import AppState
from visverity.services.undo.undo_commands import (
    AddClassCommand,
    ClassCommandError,
    SetClassArchivedCommand,
)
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

        self._wire()
        self.refresh_editability()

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
        show_archived = self._window.findChild(QCheckBox, "showArchivedClassesCheckBox")
        if show_archived is None:
            raise RuntimeError(
                "showArchivedClassesCheckBox not found in main window UI"
            )
        show_archived.toggled.connect(
            self._class_tableview_controller.set_show_archived
        )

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

    def _push_class_command(self, command: Any) -> None:
        undo_manager = self._require_services().undo_manager
        try:
            undo_manager.push_command(command)
        except ClassCommandError as exc:
            QMessageBox.warning(
                self._window,
                "Class Save Failed",
                f"{exc}\n\nUndo history was cleared because the change failed.",
            )

    def _refresh_annotation_visibility(self) -> None:
        self._require_services().annotation_sync.refresh_annotation_visibility()

    def set_classes_in_state(
        self, classes: list[dict[str, Any]], *, persist: bool = True
    ) -> None:
        normalized_classes: list[dict[str, Any]] = []
        for class_def in classes:
            if not isinstance(class_def, dict):
                continue

            class_id = class_id_value(class_def)
            if class_id is None:
                continue

            normalized = dict(class_def)
            normalized["id"] = class_id
            if normalized.get("color") is not None and not isinstance(
                normalized["color"], str
            ):
                normalized["color"] = normalize_class_color(
                    normalized["color"],
                    class_id,
                    self._app_state.viewport.color_palette,
                )
            normalized_classes.append(normalized)

        project = self._app_state.project.current_project
        if persist and project is not None:
            normalized_classes = project.save_classes(normalized_classes)

        self._sync_class_state(normalized_classes, preserve_colors=persist)

    def _sync_class_state(
        self, classes: list[dict[str, Any]], *, preserve_colors: bool
    ) -> None:
        existing_visibility = self._app_state.project.class_visibility or {}
        existing_colors = self._app_state.project.class_colors or {}
        visibility: dict[int, bool] = {}
        colors: dict[int, str] = {}
        for class_def in classes:
            class_id = class_def["id"]
            stored_color = class_def.get("color", existing_colors.get(class_id))
            if stored_color is None and preserve_colors:
                stored_color = existing_colors.get(class_id)
            visibility[class_id] = existing_visibility.get(class_id, True)
            colors[class_id] = normalize_class_color(
                stored_color, class_id, self._app_state.viewport.color_palette
            )

        self._app_state.project.classes = classes
        self._app_state.project.class_visibility = visibility
        self._app_state.project.class_colors = colors

        self._class_tableview_controller.set_classes(
            classes,
            visibility,
            colors,
        )
        self.update_remove_class_button_state()
        self._refresh_annotation_visibility()

    def map_classes_to_palette(self) -> None:
        project = self._app_state.project.current_project
        classes = self._app_state.project.classes or []
        if project is None or not classes:
            return
        project.require_editable()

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

    def _set_class_archived(self, class_id: int, archived: bool) -> None:
        project = self._app_state.project.current_project
        if project is None:
            raise ValueError("No project is open")
        classes = project.set_class_archived(class_id, archived)
        self._sync_class_state(classes, preserve_colors=True)

    def on_class_visibility_changed(self, class_id: int, visible: bool) -> None:
        visibility = self._app_state.project.class_visibility or {}
        visibility[class_id] = visible
        self._app_state.project.class_visibility = visibility
        self._refresh_annotation_visibility()

    def on_class_color_changed(self, class_id: int, color_hex: str) -> None:
        if self._save_class_field(class_id, "color", color_hex):
            colors = dict(self._app_state.project.class_colors)
            colors[class_id] = color_hex
            self._app_state.project.class_colors = colors
            self._refresh_annotation_visibility()

    def on_class_name_changed(self, class_id: int, name: str) -> None:
        if self._save_class_field(class_id, "name", name):
            self._refresh_annotation_visibility()

    def _save_class_field(self, class_id: int, field: str, value: str) -> bool:
        project = self._app_state.project.current_project
        updated_classes = [
            dict(class_def) for class_def in self._app_state.project.classes
        ]
        for class_def in updated_classes:
            if class_id_value(class_def) == class_id:
                class_def["id"] = class_id
                class_def[field] = value
        if project is not None:
            try:
                updated_classes = project.save_classes(updated_classes)
            except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
                if field == "name":
                    for class_def in self._app_state.project.classes:
                        if class_id_value(class_def) == class_id:
                            self._class_tableview_controller.update_class_name(
                                class_id,
                                str(class_def.get("name") or f"Class {class_id}"),
                            )
                            break
                else:
                    color = self._app_state.project.class_colors.get(class_id)
                    if color is not None:
                        self._class_tableview_controller.update_class_colors(
                            {class_id: color}
                        )
                QMessageBox.warning(self._window, "Class Save Failed", str(exc))
                return False

        self._app_state.project.classes = updated_classes
        return True

    def add_class(self) -> None:
        project = self._app_state.project.current_project
        if project is None:
            QMessageBox.information(
                self._window, "Classes", "Open or create a project first."
            )
            return
        project.require_editable()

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
        if any(class_def.get("name") == new_class["name"] for class_def in classes):
            QMessageBox.warning(
                self._window,
                "Class Name Already Used",
                "A class with this name already exists. If it is archived, "
                "restore it instead of creating a new class.",
            )
            return

        command = AddClassCommand(
            self._app_state,
            new_class,
            self.set_classes_in_state,
        )
        self._push_class_command(command)

    def remove_selected_class(self) -> None:
        project = self._app_state.project.current_project
        if project is None:
            QMessageBox.information(
                self._window, "Classes", "Open or create a project first."
            )
            return
        project.require_editable()

        selected_id = self._class_tableview_controller.selected_class_id()
        if selected_id is None:
            QMessageBox.information(
                self._window, "Classes", "Select a class to remove."
            )
            return

        selected_class = next(
            (
                class_def
                for class_def in self._app_state.project.classes
                if class_id_value(class_def) == selected_id
            ),
            None,
        )
        if selected_class is None:
            QMessageBox.warning(
                self._window, "Classes", "Selected class was not found."
            )
            return
        archived = bool(selected_class.get("is_archived", False))
        if not archived:
            choice = QMessageBox.question(
                self._window,
                "Archive Class",
                "Archive this class? Existing annotations will be preserved, but "
                "the class cannot be used for new annotations until restored.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if choice != QMessageBox.StandardButton.Yes:
                return

        command = SetClassArchivedCommand(
            self._app_state,
            selected_id,
            not archived,
            self._set_class_archived,
        )
        self._push_class_command(command)

    def refresh_editability(self) -> None:
        """Synchronize class editing controls with the active project."""
        project = self._app_state.project.current_project
        editable = project is None or project.write_block_reason is None
        if self._add_class_button is not None:
            self._add_class_button.setEnabled(editable)
        self._class_tableview_controller.set_classes_editable(editable)
        self.update_remove_class_button_state()

    def update_remove_class_button_state(self) -> None:
        if self._remove_class_button is None:
            return

        selected_id = self._class_tableview_controller.selected_class_id()
        selected_class = next(
            (
                class_def
                for class_def in self._app_state.project.classes
                if class_id_value(class_def) == selected_id
            ),
            None,
        )
        archived = bool(selected_class and selected_class.get("is_archived", False))
        self._remove_class_button.setText("Restore" if archived else "-")
        self._remove_class_button.setAccessibleName(
            "Restore class" if archived else "Archive class"
        )
        self._remove_class_button.setToolTip(
            "Restore the selected class" if archived else "Archive the selected class"
        )
        project = self._app_state.project.current_project
        editable = project is None or project.write_block_reason is None
        self._remove_class_button.setEnabled(selected_id is not None and editable)


def _next_class_id(classes: list[dict[str, Any]]) -> int:
    max_id = 0
    for class_def in classes:
        class_id = class_id_value(class_def)
        if class_id is None:
            continue
        max_id = max(max_id, class_id)
    return max_id + 1
