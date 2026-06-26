from __future__ import annotations

from typing import Any, Callable

from PySide6.QtWidgets import QInputDialog, QMainWindow, QMessageBox, QPushButton, QTableView

from visverity.annotation.shared.category_colors import normalize_category_color
from visverity.annotation.shared.category_helpers import category_id_value
from visverity.state.app_state import AppState
from visverity.services.undo.undo_commands import AddCategoryCommand, RemoveCategoryCommand
from visverity.ui.main_window.view_controllers.category_tableview_controller import CategoryTableViewController

class CategoryController:
    """Owns category state/view interactions for the categories panel."""

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        *,
        categories_tableview_controller: CategoryTableViewController,
        add_button: QPushButton | None = None,
        remove_button: QPushButton | None = None,
        change_annotation_category_button: QPushButton | None = None,
        refresh_annotation_visibility: Callable[[], None] | None = None,
        refresh_category_hotkeys: Callable[[], None] | None = None,
        push_undo_command: Callable[[Any], None] | None = None,
    ) -> None:
        self._window = window
        self._app_state = app_state
        self._categories_tableview_controller = categories_tableview_controller
        self._categories_tableview_controller.categoryNameChanged.connect(self.on_category_name_changed)
        self._categories_tableview_controller.categoryColorChanged.connect(self.on_category_color_changed)
        self._categories_tableview_controller.categoryVisibilityChanged.connect(self.on_category_visibility_changed)
        self._add_button = add_button
        self._remove_button = remove_button
        self._change_annotation_category_button = change_annotation_category_button
        self._refresh_annotation_visibility = refresh_annotation_visibility
        self._refresh_category_hotkeys = refresh_category_hotkeys
        self._push_undo_command = push_undo_command

    def bind_buttons(
        self,
        *,
        add_button: QPushButton | None = None,
        remove_button: QPushButton | None = None,
        change_annotation_category_button: QPushButton | None = None,
    ) -> None:
        self._add_button = add_button
        self._remove_button = remove_button
        self._change_annotation_category_button = change_annotation_category_button

    def _refresh_annotation_visibility_if_available(self) -> None:
        callback = self._refresh_annotation_visibility
        if callback is not None:
            callback()

    def _refresh_category_hotkeys_if_available(self) -> None:
        callback = self._refresh_category_hotkeys
        if callback is not None:
            callback()

    def _push_undo_command_or_raise(self, command: Any) -> None:
        callback = self._push_undo_command
        if callback is None:
            raise RuntimeError("Undo manager callback is not available on CategoryController")
        callback(command)

    def set_categories_in_state(self, categories: list[dict[str, Any]]) -> None:
        existing_visibility = self._app_state.project.category_visibility or {}
        existing_colors = self._app_state.project.category_colors or {}

        normalized_categories: list[dict[str, Any]] = []
        visibility: dict[int, bool] = {}
        colors: dict[int, str] = {}
        for category in categories:
            if not isinstance(category, dict):
                continue

            category_id = category_id_value(category)
            if category_id is None:
                continue

            normalized = dict(category)
            normalized["id"] = category_id
            color_hex = normalize_category_color(
                normalized.get("color", existing_colors.get(category_id)),
                category_id,
            )
            normalized["color"] = color_hex
            normalized_categories.append(normalized)
            visibility[category_id] = existing_visibility.get(category_id, True)
            colors[category_id] = color_hex

        self._app_state.project.categories = normalized_categories
        self._app_state.project.category_visibility = visibility
        self._app_state.project.category_colors = colors

        project = self._app_state.project.current_project
        if project is not None:
            project.categories = [dict(category) for category in normalized_categories]
            project.save_metadata()

        self._categories_tableview_controller.set_categories(
            normalized_categories,
            visibility,
            colors,
        )
        self.update_remove_category_button_state()
        self._refresh_category_hotkeys_if_available()
        self._refresh_annotation_visibility_if_available()

    def on_category_visibility_changed(self, category_id: int, visible: bool) -> None:
        visibility = self._app_state.project.category_visibility or {}
        visibility[category_id] = visible
        self._app_state.project.category_visibility = visibility
        self._refresh_annotation_visibility_if_available()

    def on_category_color_changed(self, category_id: int, color_hex: str) -> None:
        color_map = self._app_state.project.category_colors or {}
        color_map[category_id] = color_hex
        self._app_state.project.category_colors = color_map

        categories = self._app_state.project.categories or []
        for category in categories:
            if category_id_value(category) == category_id:
                category["color"] = color_hex

        project = self._app_state.project.current_project
        if project is not None:
            for category in project.categories:
                if isinstance(category, dict) and category_id_value(category) == category_id:
                    category["id"] = category_id
                    category["color"] = color_hex
            project.save_metadata()
        self._refresh_annotation_visibility_if_available()

    def on_category_name_changed(self, category_id: int, name: str) -> None:
        categories = self._app_state.project.categories or []
        for category in categories:
            if category_id_value(category) == category_id:
                category["name"] = name

        project = self._app_state.project.current_project
        if project is not None:
            for category in project.categories:
                if isinstance(category, dict) and category_id_value(category) == category_id:
                    category["id"] = category_id
                    category["name"] = name
            project.save_metadata()
        self._refresh_annotation_visibility_if_available()

    def add_category(self) -> None:
        project = self._app_state.project.current_project
        if project is None:
            QMessageBox.information(self._window, "Categories", "Open or create a project first.")
            return

        name, ok = QInputDialog.getText(self._window, "Add Category", "Category name:")
        if not ok:
            return

        clean_name = name.strip()
        categories = [
            dict(category)
            for category in (self._app_state.project.categories or [])
            if isinstance(category, dict)
        ]
        new_id = _next_category_id(categories)
        new_category = {
            "id": new_id,
            "name": clean_name if clean_name else f"Category {new_id}",
        }

        command = AddCategoryCommand(
            self._app_state,
            new_category,
            self.set_categories_in_state,
        )
        self._push_undo_command_or_raise(command)

    def remove_selected_category(self) -> None:
        project = self._app_state.project.current_project
        if project is None:
            QMessageBox.information(self._window, "Categories", "Open or create a project first.")
            return

        selected_id = self._categories_tableview_controller.selected_category_id()
        if selected_id is None:
            QMessageBox.information(self._window, "Categories", "Select a category to remove.")
            return

        command = RemoveCategoryCommand(
            self._app_state,
            selected_id,
            self.set_categories_in_state,
        )
        self._push_undo_command_or_raise(command)

    def update_remove_category_button_state(self) -> None:
        if self._remove_button is None:
            return

        selected_id = self._categories_tableview_controller.selected_category_id()
        self._remove_button.setEnabled(selected_id is not None)

    def update_change_annotation_category_button_state(self) -> None:
        button = self._change_annotation_category_button
        if button is None:
            return
        button.setEnabled(isinstance(self._app_state.selection.selected_annotation_key, str))

    def wire_category_buttons(self) -> None:
        def _on_add_category_clicked() -> None:
            self.add_category()

        def _on_remove_category_clicked() -> None:
            self.remove_selected_category()

        def _on_category_selection_changed(_selected: Any, _deselected: Any) -> None:
            self.update_remove_category_button_state()

        if self._add_button is not None:
            self._add_button.clicked.connect(_on_add_category_clicked)

        if self._remove_button is not None:
            self._remove_button.clicked.connect(_on_remove_category_clicked)

        categories_table = self._window.findChild(QTableView, "categoriesTableView")
        if categories_table is not None:
            selection_model = categories_table.selectionModel()
            if selection_model is not None:
                selection_model.selectionChanged.connect(_on_category_selection_changed)

        self.update_remove_category_button_state()
        self.update_change_annotation_category_button_state()


def _next_category_id(categories: list[dict[str, Any]]) -> int:
    max_id = 0
    for category in categories:
        category_id = category_id_value(category)
        if category_id is None:
            continue
        max_id = max(max_id, category_id)
    return max_id + 1
