from __future__ import annotations

from typing import Any, Callable

from PySide6.QtWidgets import QInputDialog, QMainWindow, QMessageBox, QPushButton, QTableView

from visverity.annotation.annotation import _category_id_value, _normalize_category_color
from visverity.app_state import AppState
from visverity.undo_commands import AddCategoryCommand, RemoveCategoryCommand


def _apply_categories_and_refresh(
    window: QMainWindow,
    app_state: AppState,
    categories: list[dict[str, Any]],
    *,
    set_categories_in_state: Callable[[QMainWindow, AppState, list[dict[str, Any]]], None],
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    set_categories_in_state(window, app_state, categories)
    refresh_annotation_visibility(window, app_state)


def _set_categories_in_state(
    window: QMainWindow,
    app_state: AppState,
    categories: list[dict[str, Any]],
    *,
    categories_list_controller: Callable[[QMainWindow, AppState], Any],
    update_remove_category_button_state: Callable[[QMainWindow, AppState], None],
) -> None:
    existing_visibility = app_state.project.category_visibility or {}
    existing_colors = app_state.project.category_colors or {}

    normalized_categories: list[dict[str, Any]] = []
    visibility: dict[int, bool] = {}
    colors: dict[int, str] = {}
    for category in categories:
        if not isinstance(category, dict):
            continue

        category_id = _category_id_value(category)
        if category_id is None:
            continue

        normalized = dict(category)
        normalized["id"] = category_id
        color_hex = _normalize_category_color(
            normalized.get("color", existing_colors.get(category_id)),
            category_id,
        )
        normalized["color"] = color_hex
        normalized_categories.append(normalized)
        visibility[category_id] = existing_visibility.get(category_id, True)
        colors[category_id] = color_hex

    app_state.project.categories = normalized_categories
    app_state.project.category_visibility = visibility
    app_state.project.category_colors = colors

    project = app_state.project.current_project
    if project is not None:
        project.categories = [dict(category) for category in normalized_categories]
        project.save_metadata()

    categories_list_controller(window, app_state).set_categories(
        normalized_categories,
        visibility,
        colors,
    )
    update_remove_category_button_state(window, app_state)


def _next_category_id(categories: list[dict[str, Any]]) -> int:
    max_id = 0
    for category in categories:
        category_id = _category_id_value(category)
        if category_id is None:
            continue
        max_id = max(max_id, category_id)
    return max_id + 1


def _on_category_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    visible: bool,
) -> None:
    del window
    visibility = app_state.project.category_visibility or {}
    visibility[category_id] = visible
    app_state.project.category_visibility = visibility


def _on_category_color_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    color_hex: str,
) -> None:
    del window
    color_map = app_state.project.category_colors or {}
    color_map[category_id] = color_hex
    app_state.project.category_colors = color_map

    categories = app_state.project.categories or []
    for category in categories:
        if _category_id_value(category) == category_id:
            category["color"] = color_hex

    project = app_state.project.current_project
    if project is not None:
        for category in project.categories:
            if isinstance(category, dict) and _category_id_value(category) == category_id:
                category["id"] = category_id
                category["color"] = color_hex
        project.save_metadata()

def _on_category_name_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    name: str,
) -> None:
    del window
    categories = app_state.project.categories or []
    for category in categories:
        if _category_id_value(category) == category_id:
            category["name"] = name

    project = app_state.project.current_project
    if project is not None:
        for category in project.categories:
            if isinstance(category, dict) and _category_id_value(category) == category_id:
                category["id"] = category_id
                category["name"] = name
        project.save_metadata()

def _add_category(
    window: QMainWindow,
    app_state: AppState,
    *,
    apply_categories_and_refresh: Callable[[QMainWindow, AppState, list[dict[str, Any]]], None],
) -> None:
    project = app_state.project.current_project
    if project is None:
        QMessageBox.information(window, "Categories", "Open or create a project first.")
        return

    name, ok = QInputDialog.getText(window, "Add Category", "Category name:")
    if not ok:
        return

    clean_name = name.strip()
    categories = [
        dict(category)
        for category in (app_state.project.categories or [])
        if isinstance(category, dict)
    ]
    new_id = _next_category_id(categories)
    new_category = {
        "id": new_id,
        "name": clean_name if clean_name else f"Category {new_id}",
    }

    from visverity.app_services import require_app_services  # local import to avoid circular dep
    command = AddCategoryCommand(
        window,
        app_state,
        new_category,
        apply_categories_and_refresh,
    )
    require_app_services(window).undo_manager.push_command(command)


def _remove_selected_category(
    window: QMainWindow,
    app_state: AppState,
    *,
    categories_list_controller: Callable[[QMainWindow, AppState], Any],
    apply_categories_and_refresh: Callable[[QMainWindow, AppState, list[dict[str, Any]]], None],
) -> None:
    project = app_state.project.current_project
    if project is None:
        QMessageBox.information(window, "Categories", "Open or create a project first.")
        return

    selected_id = categories_list_controller(window, app_state).selected_category_id()
    if selected_id is None:
        QMessageBox.information(window, "Categories", "Select a category to remove.")
        return

    from visverity.app_services import require_app_services  # local import to avoid circular dep
    command = RemoveCategoryCommand(
        window,
        app_state,
        selected_id,
        apply_categories_and_refresh,
    )
    require_app_services(window).undo_manager.push_command(command)


def _update_remove_category_button_state(
    window: QMainWindow,
    app_state: AppState,
    *,
    categories_list_controller: Callable[[QMainWindow, AppState], Any],
) -> None:
    remove_button = window.findChild(QPushButton, "removeCategoryButton")
    if remove_button is None:
        return

    selected_id = categories_list_controller(window, app_state).selected_category_id()
    remove_button.setEnabled(selected_id is not None)


def _wire_category_buttons(
    window: QMainWindow,
    app_state: AppState,
    *,
    add_category: Callable[[QMainWindow, AppState], None],
    remove_selected_category: Callable[[QMainWindow, AppState], None],
    update_remove_category_button_state: Callable[[QMainWindow, AppState], None],
) -> None:
    add_button = window.findChild(QPushButton, "addCategoryButton")
    if add_button is not None:
        add_button.clicked.connect(lambda: add_category(window, app_state))

    remove_button = window.findChild(QPushButton, "removeCategoryButton")
    if remove_button is not None:
        remove_button.clicked.connect(lambda: remove_selected_category(window, app_state))

    categories_table = window.findChild(QTableView, "categoriesTableView")
    if categories_table is not None:
        selection_model = categories_table.selectionModel()
        if selection_model is not None:
            selection_model.selectionChanged.connect(
                lambda selected, deselected: update_remove_category_button_state(
                    window, app_state
                )
            )

    update_remove_category_button_state(window, app_state)
